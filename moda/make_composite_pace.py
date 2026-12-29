#!/usr/bin/env python3
"""
make_composite_pace.py - PACE OCI 8-day and monthly composites, florida
(DRAFT for review, user 2026-12-29).

Same method as the MODIS composites (make_composite.py, README 3.5):
  * Windows: 8D = fixed day-of-year periods 1-8, 9-16, ..., 361-366 (NASA
    8-day periods); MO = calendar months. Windows overlapping PACE_START
    (2024-03-05) are partial (n_daily_files tells how many days exist).
  * Per pixel: mean of the window's daily values, each day counted once.
    Geometric mean (log10 space) for chlor_a (config.GEOMETRIC_BANDS, as
    MODIS); arithmetic for all other bands.
  * Straylight: daily values in the daily file's own STRAYLIGHT_MASK level 2
    (straylight only) are not used; level 1 (mixed) is used (config
    CLIM_EXCLUDE_STRAY, as MODIS). ABI = mean of daily ABI (as MODIS).
  * Layers: <b> (composite mean) and <b>_ndays (days used). Rrs keeps its
    wavelength axis; every Rrs band is valid in the same cells (one l2bin
    pass), so Rrs_ndays is 2-D (lat, lon). Bands keep the daily files'
    storage (packed shorts with the same scale/offset, or float).
  * No climatology / anomaly layers: the PACE record (from 2024-03) is too
    short for a climatology. Add them when there are enough years.

Inputs: daily files P<yyyymmdd>_FLORIDA_OC_<S>_1D.nc in
  /mnt/bay4/florida/L3_1D_pace_v2/OC_<S> (make_daily_pace.py).
Output: P<start>_<end>_FLORIDA_OC_<S>_<8D|MO>.nc in
  /mnt/bay4/florida/L3_<8D|MO>_pace_v2/OC_<S> (master), copied to
  /srv/pgs/rois2/florida/L3_<8D|MO>_pace_v2/OC_<S> (best effort).
A composite is rebuilt when its set of daily files changes or one of them is
newer than the composite; otherwise skipped unless --force.

Usage:
  /usr/bin/python3 moda/make_composite_pace.py --product aop --period 8D --start 2025-10-01 --end 2025-10-31 --out DIR
  /usr/bin/python3 moda/make_composite_pace.py --product bgc --period MO --start 2024-03-05 --workers 6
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
from make_composite import windows, is_current, add_period_vars  # noqa: E402
from make_daily_l3 import copy_atomic  # noqa: E402

log = logging.getLogger("composite_pace")

PRODUCTS = {"aop": ("AOP", ["Rrs", "avw", "nflh", "ABI"]),
            "bgc": ("BGC", ["chlor_a", "carbon_phyto"]),
            "iop": ("IOP", ["aph_442", "adg_442", "bbp_442", "bbp_s"])}
COPY_ATTS = ("long_name", "units", "standard_name", "reference", "comment",
             "valid_min", "valid_max", "display_scale", "display_min", "display_max")


def dirs(suite, period):
    return (f"{C.PACE_MASTER}/OC_{suite}",
            f"{C.PACE_MASTER.replace('/L3_1D_', f'/L3_{period}_')}/OC_{suite}",
            f"{C.PACE_PGS.replace('/L3_1D_', f'/L3_{period}_')}/OC_{suite}")


def build(suite, bands, w0, w1, period, daily_dir, outdir, force):
    t0 = time.time()
    name = f"P{w0:%Y%m%d}_{w1:%Y%m%d}_FLORIDA_OC_{suite}_{period}.nc"
    out = f"{outdir}/{name}"
    days = [w0 + dt.timedelta(k) for k in range((w1 - w0).days + 1)]
    inputs = [p for p in (f"{daily_dir}/P{d:%Y%m%d}_FLORIDA_OC_{suite}_1D.nc" for d in days)
              if os.path.exists(p)]
    r = dict(name=name, n_days=len(inputs))
    if not inputs:
        r["status"] = "no-data"
        return r
    if not force and is_current(out, inputs):
        r["status"] = "skip"
        return r

    s = n = None
    partial_rrs = 0
    for p in inputs:
        with Dataset(p) as ds:
            if s is None:
                lat, lon = np.asarray(ds["lat"][:]), np.asarray(ds["lon"][:])
                coord = {c: (np.asarray(ds[c][:]),
                             {k: ds[c].getncattr(k) for k in ds[c].ncattrs() if k != "_FillValue"})
                         for c in ("lat", "lon", "wavelength") if c in ds.variables}
                enc = {}
                for b in bands:
                    v = ds[b]
                    enc[b] = dict(dtype=v.dtype, dims=v.dimensions,
                                  fill=v.getncattr("_FillValue"),
                                  scale=getattr(v, "scale_factor", None),
                                  offset=getattr(v, "add_offset", None),
                                  atts={k: v.getncattr(k) for k in COPY_ATTS if k in v.ncattrs()})
                s = {b: np.zeros(ds[b].shape) for b in bands}
                n = {b: np.zeros((len(lat), len(lon)), "i2") for b in bands}
            keep = ~np.isin(ds["STRAYLIGHT_MASK"][:].filled(C.STRAY_NODATA), C.CLIM_EXCLUDE_STRAY)
            for b in bands:
                v = ds[b][:].astype("f8").filled(np.nan)
                if v.ndim == 3:                            # Rrs (wavelength, lat, lon)
                    fin = np.isfinite(v)
                    ok2 = fin.all(0)
                    partial_rrs += int((fin.any(0) & ~ok2).sum())
                    ok2 &= keep
                    s[b][:, ok2] += v[:, ok2]
                    n[b][ok2] += 1
                    continue
                ok = keep & np.isfinite(v)
                if b in C.GEOMETRIC_BANDS:
                    ok &= v > 0
                    with np.errstate(divide="ignore", invalid="ignore"):
                        v = np.log10(v)
                s[b][ok] += v[ok]
                n[b][ok] += 1

    vals = {}
    for b in bands:
        with np.errstate(divide="ignore", invalid="ignore"):
            m = np.where(n[b] > 0, s[b] / n[b], np.nan)
        vals[b] = 10.0 ** m if b in C.GEOMETRIC_BANDS else m
    del s

    os.makedirs(outdir, exist_ok=True)
    tmp = out + ".part"
    if os.path.exists(tmp):
        os.remove(tmp)
    kw = dict(zlib=True, complevel=4, shuffle=True)
    with Dataset(tmp, "w", format="NETCDF4") as ds:
        for c, (val, att) in coord.items():
            ds.createDimension(c, len(val))
            v = ds.createVariable(c, "f4", (c,))
            v.setncatts(att)
            v[:] = val
        for b in bands:
            e = enc[b]
            ch = (1, len(lat), len(lon)) if len(e["dims"]) == 3 else None
            v = ds.createVariable(b, e["dtype"], e["dims"], fill_value=e["fill"],
                                  chunksizes=ch, **kw)
            if e["scale"] is not None:
                v.scale_factor = e["scale"]
                v.add_offset = e["offset"]
            v.setncatts(e["atts"])
            v.long_name = f"{e['atts'].get('long_name', b)}, {period} composite mean"
            v.method = ("geometric mean (mean of log10 daily values, back-transformed)"
                        if b in C.GEOMETRIC_BANDS else "arithmetic mean of daily values")
            v[:] = np.ma.masked_invalid(vals[b])           # netCDF4 packs on write
            v = ds.createVariable(f"{b}_ndays", "i1", ("lat", "lon"), **kw)
            v.long_name = f"{b}: number of daily values used"
            if len(e["dims"]) == 3:
                v.comment = "Same for every wavelength (all bands valid in the same cells)."
            v[:] = n[b].astype("i1")
        add_period_vars(ds, w0, w1)
        now = dt.datetime.now(dt.timezone.utc)
        ds.setncatts(dict(
            title=f"PACE OCI florida OC_{suite}, "
                  f"{'8-day' if period == '8D' else 'monthly'} composite "
                  f"{w0:%Y-%m-%d} to {w1:%Y-%m-%d}",
            platform="PACE", instrument="OCI",
            composite_period=period,
            time_coverage_start=f"{w0:%Y-%m-%d}T00:00:00Z",
            time_coverage_end=f"{w1:%Y-%m-%d}T23:59:59Z",
            n_days_in_window=np.int32(len(days)),
            n_daily_files=np.int32(len(inputs)),
            input_files=" ".join(os.path.basename(p) for p in inputs),
            method=("Per pixel: mean of the window's daily values, each day counted "
                    "once. Geometric mean (log10 space) for "
                    f"{', '.join(b for b in C.GEOMETRIC_BANDS if b in bands) or 'none'}; "
                    "arithmetic for the others. ABI is the mean of daily ABI."),
            straylight=("Daily values in STRAYLIGHT_MASK level 2 (straylight only) "
                        "cells excluded; level 1 (mixed) included."),
            windows=("8-day: fixed day-of-year periods 1-8, 9-16, ..., 361-366 "
                     "(NASA 8-day periods)" if period == "8D" else "calendar month"),
            anomalies="none (PACE record too short for a climatology)",
            grid="MODIS GOM 1/96 deg grid cut to 89-79.5W, 24-31N (same cell centres)",
            source=f"daily files {daily_dir}",
            pipeline_version=C.PIPELINE_VERSION,
            date_created=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            institution="USF IMaRS",
        ))
    with Dataset(tmp) as ds:                       # read-back check
        for b in bands:
            ds[b][(0,) * ds[b].ndim]
    os.replace(tmp, out)
    if partial_rrs:
        log.warning("%s: %d cell-days with Rrs valid in only some bands (not used)",
                    name, partial_rrs)
    r.update(status="ok", seconds=round(time.time() - t0, 1))
    return r


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--product", required=True, choices=sorted(PRODUCTS))
    ap.add_argument("--period", default="8D", choices=["8D", "MO"])
    ap.add_argument("--start", default=C.PACE_START,
                    help="first date (windows overlapping it are built)")
    ap.add_argument("--end", help="last date (default: today)")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--out", help="test output dir (no copies to bay4/pgs)")
    a = ap.parse_args()
    C.check_mounts()
    os.makedirs(C.LOG_DIR, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(), logging.FileHandler(
                            f"{C.LOG_DIR}/composite_pace_{a.product}_{dt.date.today():%Y%m%d}.log")])
    os.makedirs(C.LOCK_DIR, exist_ok=True)
    lock = open(f"{C.LOCK_DIR}/composite_pace_{a.product}_{a.period}.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log.error("another run (%s %s) holds the lock - exiting", a.product, a.period)
        return 1

    suite, bands = PRODUCTS[a.product]
    daily, master, pgs = dirs(suite, a.period)
    outdir = a.out or master
    start = max(dt.date.fromisoformat(a.start), dt.date.fromisoformat(C.PACE_START))
    end = dt.date.fromisoformat(a.end) if a.end else dt.date.today()
    jobs = windows(a.period, start, end)
    pgs_up = not a.out and C.pgs_ok()
    os.makedirs(outdir, exist_ok=True)
    if pgs_up:
        os.makedirs(pgs, exist_ok=True)
    log.info("pace %s %s: %d windows -> %s", a.product, a.period, len(jobs), outdir)
    counts = {}
    with cf.ProcessPoolExecutor(a.workers) as ex:
        futs = {ex.submit(build, suite, bands, w0, w1, a.period, daily, outdir, a.force): w0
                for w0, w1, _, _ in jobs}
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
            if pgs_up:
                try:
                    copy_atomic(f"{outdir}/{r['name']}", f"{pgs}/{r['name']}")
                except OSError as e:
                    log.warning("pgs copy failed for %s: %s", r["name"], e)
    log.info("done: %s", counts)
    return 1 if counts.get("failed") else 0


if __name__ == "__main__":
    sys.exit(main())
