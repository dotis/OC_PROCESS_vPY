#!/usr/bin/env python3
"""
make_composite.py - 8-day and monthly composites from the daily L3 files.

Method (README 3.5; user 2026-12-17):
  * Windows: 8D = the fixed day-of-year periods 1-8, 9-16, ..., 361-366 (the
    standard NASA 8-day periods and our 8-day climatology bins; the last one
    has 5-6 days); MO = calendar months.
  * Per pixel: the mean of the window's daily values. Geometric mean (log10
    space) for chlor_a and Kd_490 (config.GEOMETRIC_BANDS), arithmetic for
    the others. Each day counts once, however many granules it had.
  * Straylight: daily values in STRAYLIGHT_MASK level 2 cells (straylight
    only) are not used (config.CLIM_EXCLUDE_STRAY, the rule for all derived
    products); level 1 (mixed) is used. par is not screened
    (config.STRAY_EXEMPT_BANDS). SST has no mask.
  * Layers per band <b>: <b> (the composite mean), <b>_ndays (number of
    daily values used), <b>_clim / <b>_anom (and chlor_a_anom_log) from the
    matching climatology: 8-day bin for 8D, month for MO.

Files: <L><yyyymmdd start>_<yyyymmdd end>_GOM_<TAG>_<8D|MO>.nc, e.g.
  A20240603_20240610_GOM_OC_8D.nc, in L3_8D_<sensor>_v2/<TAG> or
  L3_MO_<sensor>_v2/<TAG> next to the L3_1D_ dailies: SSD working copy,
  bay4 master, /srv/pgs (best effort).

A window is built from the daily files that exist (n_daily_files vs
n_days_in_window; the newest window fills in night by night). A composite is rebuilt when
its set of daily files changes or any of them is newer than the composite
(new day, rebuilt day, new anomaly layers); otherwise skipped unless --force.

Usage:
  /usr/bin/python3 moda/make_composite.py --period 8D --start 2024-06-01 --end 2024-06-30
  /usr/bin/python3 moda/make_composite.py --sensor vsnpp --period MO --start 2012-01-01 --end 2026-11-30 --workers 8
  /usr/bin/python3 moda/make_composite.py --window 2024-06-04 2024-06-10 --out DIR   # any window (tests)
"""
import argparse
import concurrent.futures as cf
import datetime as dt
import logging
import os
import sys
import time

import numpy as np
from netCDF4 import Dataset

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C  # noqa: E402
from add_anomalies import add_clim_anom_vars, read_clim  # noqa: E402
from make_daily_l3 import copy_atomic  # noqa: E402

log = logging.getLogger("composite")
FILL = np.float32(-32767.0)


# ---------------------------------------------------------------- windows
def windows(period, start, end):
    """(start, end, clim kind, clim idx) of every window overlapping
    [start, end]."""
    out = []
    if period == "8D":
        for y in range(start.year, end.year + 1):
            for i in range(46):
                w0 = dt.date(y, 1, 1) + dt.timedelta(8 * i)
                w1 = min(w0 + dt.timedelta(7), dt.date(y, 12, 31))
                if w1 >= start and w0 <= end:
                    out.append((w0, w1, "8D", i))
    else:
        d = dt.date(start.year, start.month, 1)
        while d <= end:
            nxt = dt.date(d.year + d.month // 12, d.month % 12 + 1, 1)
            out.append((d, nxt - dt.timedelta(1), "MO", d.month - 1))
            d = nxt
    return out


def comp_dir(root_daily_dir, period):
    return root_daily_dir.replace("/L3_1D_", f"/L3_{period}_")


def comp_name(w0, w1, period):
    return f"{C.DAILY_LETTER}{w0:%Y%m%d}_{w1:%Y%m%d}_GOM_{C.DAILY_TAG}_{period}.nc"


def daily_path(d):
    return f"{C.FAST_DAILY_DIR}/{C.DAILY_LETTER}{d:%Y%m%d}_GOM_{C.DAILY_TAG}_1D.nc"


def window_inputs(w0, w1):
    days = [w0 + dt.timedelta(k) for k in range((w1 - w0).days + 1)]
    return days, [p for p in map(daily_path, days) if os.path.exists(p)]


def is_current(out, inputs):
    if not os.path.exists(out):
        return False
    try:
        with Dataset(out) as ds:
            names = ds.getncattr("input_files").split()
    except (OSError, AttributeError):
        return False
    if names != [os.path.basename(p) for p in inputs]:
        return False
    t = os.path.getmtime(out)
    return all(os.path.getmtime(p) <= t for p in inputs)


def anom_comment_comp(b):
    if not C.HAS_STRAY:
        return "Computed wherever both values exist."
    if b in C.STRAY_EXEMPT_BANDS:
        return ("Computed wherever both values exist (par is not affected by "
                "straylight; no straylight screening).")
    return ("Computed wherever both values exist (straylight level 2 already "
            "excluded from the composite).")


def add_period_vars(ds, w0, w1):
    """composite_start / composite_end: the composite's first and last moment
    as (lat, lon) fields of one value (user 2026-12-29). ERDDAP derives
    time_coverage_* from the time axis (= start date only), so these carry
    each composite's exact dates into every ERDDAP download. Constant fields
    compress to a few kB."""
    epoch = dt.datetime(1970, 1, 1)
    for name, t, txt in (
            ("composite_start", dt.datetime(w0.year, w0.month, w0.day), "first"),
            ("composite_end", dt.datetime(w1.year, w1.month, w1.day, 23, 59, 59), "last")):
        v = ds.createVariable(name, "f8", ("lat", "lon"), zlib=True, complevel=4,
                              shuffle=True)
        v.long_name = f"Composite period {'start' if txt == 'first' else 'end'} (UTC)"
        v.units = "seconds since 1970-01-01T00:00:00Z"
        v.standard_name = "time"
        v.comment = (f"The {txt} moment covered by this composite; the same value in "
                     "every cell. Same as the file's time_coverage_"
                     f"{'start' if txt == 'first' else 'end'}.")
        v[:] = np.full((len(ds.dimensions["lat"]), len(ds.dimensions["lon"])),
                       (t - epoch).total_seconds())


# ---------------------------------------------------------------- build
def build(w0, w1, kind, idx, period, outdir, force, clim_dir=None):
    t0 = time.time()
    name = comp_name(w0, w1, period)
    out = f"{outdir}/{name}"
    days, inputs = window_inputs(w0, w1)
    r = dict(name=name, n_days=len(inputs))
    if not inputs:
        r["status"] = "no-data"
        return r
    if not force and is_current(out, inputs):
        r["status"] = "skip"
        return r

    s = n = None
    att = {}
    for p in inputs:
        with Dataset(p) as ds:
            if s is None:
                lat, lon = np.asarray(ds["lat"][:]), np.asarray(ds["lon"][:])
                latatt = {k: ds["lat"].getncattr(k) for k in ds["lat"].ncattrs()}
                lonatt = {k: ds["lon"].getncattr(k) for k in ds["lon"].ncattrs()}
                shape = (len(lat), len(lon))
                s = {b: np.zeros(shape) for b in C.CLIM_BANDS}
                n = {b: np.zeros(shape, "i2") for b in C.CLIM_BANDS}
                att = {b: {k: ds[b].getncattr(k) for k in ("long_name", "units")
                           if k in ds[b].ncattrs()} for b in C.CLIM_BANDS}
            keep = (~np.isin(ds["STRAYLIGHT_MASK"][:].filled(C.STRAY_NODATA),
                             C.CLIM_EXCLUDE_STRAY) if C.HAS_STRAY
                    else np.ones(shape, bool))
            for b in C.CLIM_BANDS:
                v = ds[b][:].astype("f8").filled(np.nan)
                ok = (True if b in C.STRAY_EXEMPT_BANDS else keep) & np.isfinite(v)
                if b in C.GEOMETRIC_BANDS:
                    ok &= v > 0
                    with np.errstate(divide="ignore", invalid="ignore"):
                        v = np.log10(v)
                s[b][ok] += v[ok]
                n[b][ok] += 1
    vals = {}
    for b in C.CLIM_BANDS:
        with np.errstate(divide="ignore", invalid="ignore"):
            m = np.where(n[b] > 0, s[b] / n[b], np.nan)
        vals[b] = 10.0 ** m if b in C.GEOMETRIC_BANDS else m

    clim_path = f"{clim_dir or C.FAST_CLIM_DIR}/{C.clim_name(kind, idx)}"
    if not os.path.exists(clim_path):
        raise RuntimeError(f"missing climatology {clim_path}")
    clim, meta = read_clim(clim_path)
    if not (np.allclose(lat, meta["lat"]) and np.allclose(lon, meta["lon"])):
        raise RuntimeError("grid of daily files and climatology differ")

    os.makedirs(outdir, exist_ok=True)
    tmp = out + ".part"
    if os.path.exists(tmp):
        os.remove(tmp)
    kw = dict(zlib=True, complevel=4, shuffle=True)
    with Dataset(tmp, "w", format="NETCDF4") as ds:
        ds.createDimension("lat", len(lat))
        ds.createDimension("lon", len(lon))
        for vname, v_, a_ in (("lat", lat, latatt), ("lon", lon, lonatt)):
            v = ds.createVariable(vname, "f4", (vname,))
            v.setncatts({k: a for k, a in a_.items() if k != "_FillValue"})
            v[:] = v_
        for b in C.CLIM_BANDS:
            geo = b in C.GEOMETRIC_BANDS
            v = ds.createVariable(b, "f4", ("lat", "lon"), fill_value=FILL,
                                  significant_digits=C.ANOM_SIGNIFICANT_DIGITS, **kw)
            v.long_name = f"{att[b].get('long_name', b)}, {period} composite mean"
            if "units" in att[b]:
                v.units = att[b]["units"]
            v.method = ("geometric mean (mean of log10 daily values, back-transformed)"
                        if geo else "arithmetic mean of daily values")
            v[:] = np.where(np.isfinite(vals[b]), vals[b], FILL).astype("f4")
            v = ds.createVariable(f"{b}_ndays", "i1", ("lat", "lon"), **kw)
            v.long_name = f"{b}: number of daily values used"
            v[:] = n[b].astype("i1")
        add_clim_anom_vars(ds, vals, clim, meta, anom_comment=anom_comment_comp)
        add_period_vars(ds, w0, w1)
        now = dt.datetime.now(dt.timezone.utc)
        ds.setncatts(dict(
            title=f"{C.SENSOR_NAME} {C.REGION} {C.PRODUCT_DESC}, "
                  f"{'8-day' if period == '8D' else 'monthly'} composite "
                  f"{w0:%Y-%m-%d} to {w1:%Y-%m-%d}",
            composite_period=period,
            time_coverage_start=f"{w0:%Y-%m-%d}T00:00:00Z",
            time_coverage_end=f"{w1:%Y-%m-%d}T23:59:59Z",
            n_days_in_window=np.int32(len(days)),
            n_daily_files=np.int32(len(inputs)),
            input_files=" ".join(os.path.basename(p) for p in inputs),
            method=("Per pixel: mean of the window's daily values, each day "
                    "counted once. Geometric means (log10 space) for "
                    f"{', '.join(b for b in C.GEOMETRIC_BANDS if b in C.CLIM_BANDS) or 'none'}; "
                    "arithmetic for the others."),
            straylight=(C.STRAY_RULE if C.HAS_STRAY
                        else "not applicable (no straylight mask for SST)"),
            windows=("8-day: fixed day-of-year periods 1-8, 9-16, ..., 361-366 "
                     "(NASA 8-day periods)" if period == "8D" else "calendar month"),
            anomaly_climatology=meta["name"],
            anomaly_climatology_created=meta["created"],
            anomaly_climatology_type=meta["kind"],
            anomaly_climatology_bin=meta["bin"],
            anomaly_base_period=meta["base"],
            source=f"daily files {C.FAST_DAILY_DIR}",
            pipeline_version=C.PIPELINE_VERSION,
            date_created=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            institution="USF IMaRS",
        ))
    with Dataset(tmp) as ds:                       # read-back check
        for b in C.CLIM_BANDS:
            ds[b][0, 0]
            ds[f"{b}_anom"][0, 0]
    os.replace(tmp, out)
    r.update(status="ok", seconds=round(time.time() - t0, 1))
    return r


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sensor", default="moda", choices=sorted(C.CLIM_SENSORS))
    ap.add_argument("--period", default="8D", choices=["8D", "MO"])
    ap.add_argument("--start", help="first date (windows overlapping it are built)")
    ap.add_argument("--end", help="last date (default: today)")
    ap.add_argument("--window", nargs=2, metavar=("START", "END"),
                    help="one arbitrary window (tests, legacy comparisons); needs --out")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--out", help="test output dir (no copies to bay4/pgs)")
    args = ap.parse_args()
    C.use_clim_sensor(args.sensor)
    C.check_mounts()
    os.makedirs(C.LOG_DIR, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(), logging.FileHandler(
                            f"{C.LOG_DIR}/composite_{args.sensor}_{dt.date.today():%Y%m%d}.log")])
    if args.window:
        if not args.out:
            ap.error("--window needs --out")
        w0, w1 = (dt.date.fromisoformat(x) for x in args.window)
        idx = min((w0.timetuple().tm_yday - 1) // 8, 45)   # clim bin of the start
        jobs = [(w0, w1, "8D", idx)]
    else:
        if not args.start:
            ap.error("--start (or --window) required")
        end = dt.date.fromisoformat(args.end) if args.end else dt.date.today()
        jobs = windows(args.period, dt.date.fromisoformat(args.start), end)
    fast = args.out or comp_dir(C.FAST_DAILY_DIR, args.period)
    master = comp_dir(C.MASTER_DAILY_DIR, args.period)
    pgs = comp_dir(C.DAILY_DIR, args.period)
    pgs_up = not args.out and C.pgs_ok()
    for d in ([fast] if args.out else [fast, master] + ([pgs] if pgs_up else [])):
        os.makedirs(d, exist_ok=True)
    log.info("%s %s: %d windows -> %s", args.sensor, args.period, len(jobs), fast)
    counts = {}
    with cf.ProcessPoolExecutor(args.workers) as ex:
        futs = {ex.submit(build, w0, w1, k, i, args.period, fast, args.force): w0
                for w0, w1, k, i in jobs}
        for fu in cf.as_completed(futs):
            try:
                r = fu.result()
            except Exception as e:  # noqa: BLE001
                log.error("%s failed: %s", futs[fu], e)
                counts["failed"] = counts.get("failed", 0) + 1
                continue
            counts[r["status"]] = counts.get(r["status"], 0) + 1
            if r["status"] != "ok":
                continue
            log.info("%s", r)
            if args.out:
                continue
            copy_atomic(f"{fast}/{r['name']}", f"{master}/{r['name']}")
            if pgs_up:
                try:
                    copy_atomic(f"{fast}/{r['name']}", f"{pgs}/{r['name']}")
                except OSError as e:
                    log.warning("pgs copy failed for %s: %s", r["name"], e)
    log.info("done: %s", counts)
    return 1 if counts.get("failed") else 0


if __name__ == "__main__":
    sys.exit(main())
