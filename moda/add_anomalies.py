#!/usr/bin/env python3
"""
add_anomalies.py - Add climatology and anomaly layers to the daily L3 files.

Every L3 file (daily, 8-day, monthly) carries, for each product <b> in
CLIM_BANDS (chlor_a, Kd_490, Rrs_667, nflh, par, ABI):
  <b>_clim    the matching climatological mean (copied from the clim file)
  <b>_anom    <b> - <b>_clim                 (same units as <b>)
and for chlor_a also
  chlor_a_anom_log   log10(chlor_a / chlor_a_clim)   (+0.3 = 2x, -0.3 = 1/2)

Daily files use the 8-day climatology bin that contains the date (fixed DOY
bins 1-8, 9-16, ..., 361-366). Anomalies are computed wherever the daily
value and the climatology both exist, including straylight cells: use
STRAYLIGHT_MASK to screen them (as for the product bands).

The daily file is rewritten (.part -> read-back check -> rename): every
existing variable and attribute is copied unchanged (packed values as
stored), old *_clim / *_anom layers are dropped, and the new layers are
added. A file already carrying layers from the same climatology file
(name + date_created) is skipped unless --force. make_daily_l3.py writes
dailies without these layers, so this step must run after it (the nightly
driver does both).

Updated files go to the SSD working copy, the bay4 master and (best
effort) /srv/pgs, like the dailies themselves.

Usage:
  /usr/bin/python3 moda/add_anomalies.py --start 2002-07-04 --end 2026-12-12 --workers 12
  /usr/bin/python3 moda/add_anomalies.py --dates 2015-06-01 --out DIR --clim-dir DIR   # test
"""
import argparse
import concurrent.futures as cf
import datetime as dt
import fcntl
import logging
import os
import sys
import time

import numpy as np
from netCDF4 import Dataset

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C  # noqa: E402
from make_daily_l3 import copy_atomic, publish  # noqa: E402
import make_daily_l3  # noqa: E402
import make_daily_sst4  # noqa: E402

log = logging.getLogger("anomalies")
PUBLISH = publish        # set per sensor in main() (OC or SST daily module)
FILL = np.float32(-32767.0)
DROP_SUFFIXES = ("_clim", "_anom", "_anom_log")


def eight_day_index(d):
    return min((d.timetuple().tm_yday - 1) // 8, 45)


def read_clim(path):
    with Dataset(path) as ds:
        clim = {b: ds[b][:].astype("f8").filled(np.nan) for b in C.CLIM_BANDS}
        meta = dict(name=os.path.basename(path), created=ds.date_created,
                    bin=ds.climatology_bin, kind=ds.climatology_type,
                    base=ds.base_period, version=ds.climatology_version,
                    units={b: ds[b].units for b in C.CLIM_BANDS},
                    lat=np.asarray(ds["lat"][:]), lon=np.asarray(ds["lon"][:]))
    return clim, meta


def has_current(path, meta):
    with Dataset(path) as ds:
        return (getattr(ds, "anomaly_climatology", None) == meta["name"] and
                getattr(ds, "anomaly_climatology_created", None) == meta["created"])


def anom_comment_daily(b):
    if not C.HAS_STRAY:
        return "Computed wherever both values exist."
    if b in C.STRAY_EXEMPT_BANDS:
        return ("Computed wherever both values exist; no straylight screening "
                "needed (par is not affected by straylight).")
    return ("Computed wherever both values exist, including straylight cells; "
            "screen with STRAYLIGHT_MASK.")


def add_clim_anom_vars(out, vals, clim, meta, anom_comment=anom_comment_daily):
    """Create <b>_clim, <b>_anom (and chlor_a_anom_log) in an open output
    Dataset. vals: band -> float64 array (NaN = missing). anom_comment:
    band -> comment text. Shared by the dailies (write_layers) and the
    composites (make_composite.py)."""
    # 3 significant digits (rounding <= 0.05%): without it the dense
    # clim layers make each daily file ~8x larger (46 vs 5 MB).
    kw = dict(zlib=True, complevel=4, shuffle=True, fill_value=FILL,
              significant_digits=C.ANOM_SIGNIFICANT_DIGITS)
    src_note = f"{meta['name']} ({meta['kind']} climatology, {meta['bin']}, base {meta['base']})"
    for b in C.CLIM_BANDS:
        c = clim[b]
        o = out.createVariable(f"{b}_clim", "f4", ("lat", "lon"), **kw)
        o.long_name = f"{b} climatological mean ({meta['kind']})"
        o.units = meta["units"][b]
        o.source = src_note
        o.comment = ("geometric mean" if b in C.GEOMETRIC_BANDS else "arithmetic mean") + \
            " of per-year means over the base period; see the climatology file"
        o[:] = np.where(np.isfinite(c), c, FILL).astype("f4")
        with np.errstate(invalid="ignore"):
            a = vals[b] - c
        o = out.createVariable(f"{b}_anom", "f4", ("lat", "lon"), **kw)
        o.long_name = f"{b} anomaly: {b} - {b}_clim"
        o.units = meta["units"][b]
        o.source = src_note
        o.comment = anom_comment(b)
        o[:] = np.where(np.isfinite(a), a, FILL).astype("f4")
        if b == "chlor_a":
            with np.errstate(invalid="ignore", divide="ignore"):
                al = np.log10(vals[b] / c)
            al[~np.isfinite(al)] = np.nan
            o = out.createVariable("chlor_a_anom_log", "f4", ("lat", "lon"), **kw)
            o.long_name = "chlor_a log anomaly: log10(chlor_a / chlor_a_clim)"
            o.units = "1"
            o.source = src_note
            o.comment = "+0.3 = twice the climatology, -0.3 = half. " + anom_comment(b)
            o[:] = np.where(np.isfinite(al), al, FILL).astype("f4")


def write_layers(src_path, out_path, clim, meta):
    """Copy src -> out_path(.part) with new clim/anom layers; read-back; rename."""
    tmp = out_path + ".part"
    if os.path.exists(tmp):
        os.remove(tmp)
    with Dataset(src_path) as src, Dataset(tmp, "w", format="NETCDF4") as out:
        for name, dim in src.dimensions.items():
            out.createDimension(name, len(dim))
        if not (np.allclose(src["lat"][:], meta["lat"]) and
                np.allclose(src["lon"][:], meta["lon"])):
            raise RuntimeError("grid of daily file and climatology differ")
        for name, v in src.variables.items():
            if name.endswith(DROP_SUFFIXES):
                continue
            att = {k: v.getncattr(k) for k in v.ncattrs()}
            fill = att.pop("_FillValue", None)
            o = out.createVariable(name, v.dtype, v.dimensions, zlib=True,
                                   complevel=4, shuffle=True, fill_value=fill)
            o.setncatts(att)
            v.set_auto_maskandscale(False)
            o.set_auto_maskandscale(False)
            o[:] = v[:]
        out.setncatts({k: src.getncattr(k) for k in src.ncattrs()
                       if not k.startswith("anomaly_")})
        for v in src.variables.values():           # restore default for reads
            v.set_auto_maskandscale(True)
        vals = {b: np.ma.filled(src[b][:].astype("f8"), np.nan) for b in C.CLIM_BANDS}

        add_clim_anom_vars(out, vals, clim, meta)
        now = dt.datetime.now(dt.timezone.utc)
        out.setncatts(dict(
            anomaly_climatology=meta["name"],
            anomaly_climatology_created=meta["created"],
            anomaly_climatology_type=meta["kind"],
            anomaly_climatology_bin=meta["bin"],
            anomaly_base_period=meta["base"],
            anomaly_climatology_version=meta["version"],
            anomaly_bands=", ".join(f"{b}_clim, {b}_anom" for b in C.CLIM_BANDS)
                          + (", chlor_a_anom_log" if "chlor_a" in C.CLIM_BANDS else ""),
            anomaly_method=("<b>_anom = <b> - <b>_clim; chlor_a_anom_log = "
                            "log10(chlor_a / chlor_a_clim). The climatology excludes "
                            "straylight level 2; the anomalies are given for all "
                            "cells, so screen with STRAYLIGHT_MASK." if C.HAS_STRAY else
                            "<b>_anom = <b> - <b>_clim (8-day climatology of the "
                            "date; arithmetic mean of per-year means)."),
            anomaly_date_added=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        ))
    with Dataset(tmp) as ds:                       # read-back check
        for b in C.CLIM_BANDS:
            ds[b][0, 0]
            ds[f"{b}_anom"][0, 0]
    os.replace(tmp, out_path)


def do_bin(idx, days, force, outdir, climdir=None):
    """All requested days in one 8-day bin (the clim file is read once)."""
    clim_path = f"{climdir or C.FAST_CLIM_DIR}/{C.clim_name('8D', idx)}"
    if not os.path.exists(clim_path):
        return [dict(date=f"{d:%Y%m%d}", status="failed",
                     error=f"missing climatology {clim_path}") for d in days]
    clim, meta = read_clim(clim_path)
    res = []
    for d in days:
        t0 = time.time()
        name = f"{C.DAILY_LETTER}{d:%Y%m%d}_GOM_{C.DAILY_TAG}_1D.nc"
        src = f"{C.FAST_DAILY_DIR}/{name}"
        r = dict(date=f"{d:%Y%m%d}")
        try:
            if not os.path.exists(src):
                r["status"] = "no-daily"
            elif not outdir and not force and has_current(src, meta):
                r["status"] = "skip"
            elif outdir:
                write_layers(src, f"{outdir}/{name}", clim, meta)
                r["status"] = "ok"
            else:
                write_layers(src, src, clim, meta)
                copy_atomic(src, f"{C.MASTER_DAILY_DIR}/{name}")
                r["published"] = PUBLISH(src, name)
                r["status"] = "ok"
        except Exception as e:  # noqa: BLE001 - recorded, retried next run
            r.update(status="failed", error=str(e)[-500:])
            part = f"{outdir or C.FAST_DAILY_DIR}/{name}.part"
            if os.path.exists(part):
                os.remove(part)
        r["seconds"] = round(time.time() - t0, 1)
        res.append(r)
    return res


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dates", nargs="+", help="YYYY-MM-DD ...")
    ap.add_argument("--start")
    ap.add_argument("--end")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--out", help="test output dir (daily files left unchanged)")
    ap.add_argument("--clim-dir", help="for tests (default: the sensor's clim dir)")
    ap.add_argument("--sensor", default="moda", choices=sorted(C.CLIM_SENSORS))
    args = ap.parse_args()
    C.use_clim_sensor(args.sensor)
    global PUBLISH                        # publish() -> this sensor's pgs dir
    if args.sensor in C.OC_DAILY:
        make_daily_l3.configure(args.sensor)
        PUBLISH = make_daily_l3.publish
    else:
        make_daily_sst4.configure(args.sensor)
        PUBLISH = make_daily_sst4.publish
    C.check_mounts()
    os.makedirs(C.LOG_DIR, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(), logging.FileHandler(
                            f"{C.LOG_DIR}/anomalies_{'' if args.sensor == 'moda' else args.sensor + '_'}{dt.date.today():%Y%m%d}.log")])
    if args.dates:
        days = [dt.date.fromisoformat(d) for d in args.dates]
    elif args.start and args.end:
        a, b = dt.date.fromisoformat(args.start), dt.date.fromisoformat(args.end)
        days = [a + dt.timedelta(i) for i in range((b - a).days + 1)]
    else:
        ap.error("give --dates or --start/--end")
    if args.out:
        os.makedirs(args.out, exist_ok=True)
    else:   # same lock as make_daily_l3: never rewrite a day while it is built
        lock = open(f"{C.LOCK_DIR}/{C.DAILY_LOCK}", "w")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("make_daily_l3 or add_anomalies is running - exiting")
    groups = {}
    for d in days:
        groups.setdefault(eight_day_index(d), []).append(d)
    log.info("%d days in %d 8-day bins", len(days), len(groups))
    count = {}
    with cf.ProcessPoolExecutor(args.workers) as ex:
        futs = [ex.submit(do_bin, i, ds, args.force, args.out, args.clim_dir) for i, ds in groups.items()]
        for fu in cf.as_completed(futs):
            for r in fu.result():
                count[r["status"]] = count.get(r["status"], 0) + 1
                if r["status"] in ("ok", "failed"):
                    log.info("%s %s", r["date"], r)
    log.info("done: %s", count)
    return 1 if count.get("failed") else 0


if __name__ == "__main__":
    sys.exit(main())
