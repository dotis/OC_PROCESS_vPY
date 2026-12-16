#!/usr/bin/env python3
"""
make_climatology.py - 8-day and monthly climatologies from the daily L3 files.

Method (README 3.5 and 6b; settings in config.py):
  * Base period CLIM_BASE (2003-2022), bands CLIM_BANDS.
  * Two sets: 8-day bins of day-of-year (1-8, 9-16, ..., 361-366; the last
    bin has 5-6 days) and calendar months.
  * Per pixel, per year: the mean of that year's daily values in the bin
    (geometric mean - log10 space - for chlor_a and Kd_490; arithmetic for
    the rest). Then the climatology is the mean of those yearly means, so
    every year counts equally regardless of how many clear days it had.
  * Daily values in straylight level 2 cells (STRAYLIGHT_MASK == 2,
    straylight only) are not used. Level 1 (mixed) is used.
  * Where fewer than CLIM_MIN_YEARS years have data the mean is _FillValue
    (the year count is still stored).

Each output file holds, for every band <b>:
  <b>          climatological mean (geometric for chlor_a, Kd_490)
  <b>_sd       interannual standard deviation of the yearly means
               (log10 units for chlor_a and Kd_490)
  <b>_nyears   number of base years with data in the bin
  <b>_ndays    number of daily values used (all years)

Files (one per bin):
  GOM_MODA_OC_CLIM_8D_D<doy0>-<doy1>_2003-2022.nc   (46)
  GOM_MODA_OC_CLIM_MO_M<mm>_2003-2022.nc             (12)
  (--sensor vsnpp: GOM_VSNPP_OC_CLIM_..._2013-2025.nc; base and bands in
  config.CLIM_SENSORS)
written to the SSD working copy (FAST_CLIM_DIR), copied to the local master
(MASTER_CLIM_DIR, bay4) and, when reachable, to /srv/pgs (PGS_CLIM_DIR).
An existing file is replaced only with --force (climatologies are meant to
stay fixed; a method change also bumps CLIM_VERSION).

Usage:
  /usr/bin/python3 moda/make_climatology.py --workers 8              # all 58
  /usr/bin/python3 moda/make_climatology.py --sets MO --bins 6 --out /mnt/bay2/scratch_moda_v2/clim_test
"""
import argparse
import concurrent.futures as cf
import datetime as dt
import logging
import os
import shutil
import sys
import time

import numpy as np
from netCDF4 import Dataset

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C  # noqa: E402

log = logging.getLogger("clim")


def bin_days(kind, idx, year):
    """Dates of one bin in one year."""
    if kind == "8D":
        d0 = 8 * idx + 1
        d1 = min(d0 + 7, 366)
        start = dt.date(year, 1, 1)
        return [start + dt.timedelta(d - 1) for d in range(d0, d1 + 1)
                if (start + dt.timedelta(d - 1)).year == year]
    m = idx + 1
    d = dt.date(year, m, 1)
    out = []
    while d.month == m:
        out.append(d)
        d += dt.timedelta(1)
    return out


def read_day(path):
    with Dataset(path) as ds:
        if "pipeline_version" not in ds.ncattrs():
            raise RuntimeError(f"not a moda_v2 daily file: {path}")
        if C.HAS_STRAY:
            stray = ds["STRAYLIGHT_MASK"][:].filled(C.STRAY_NODATA)
        else:                                # SST: no mask, keep all
            stray = np.zeros(ds[C.CLIM_BANDS[0]].shape, "i1")
        bands = {b: ds[b][:].astype("f8").filled(np.nan) for b in C.CLIM_BANDS}
        grid = (np.asarray(ds["lat"][:]), np.asarray(ds["lon"][:]),
                {k: ds["lat"].getncattr(k) for k in ds["lat"].ncattrs()},
                {k: ds["lon"].getncattr(k) for k in ds["lon"].ncattrs()},
                {b: {k: ds[b].getncattr(k) for k in ("long_name", "units")
                     if k in ds[b].ncattrs()} for b in C.CLIM_BANDS})
    return stray, bands, grid


def build_bin(kind, idx, outdir, force):
    t0 = time.time()
    name = C.clim_name(kind, idx)
    out = f"{outdir}/{name}"
    if os.path.exists(out) and not force:
        return dict(name=name, status="exists")
    y0, y1 = C.CLIM_BASE
    acc = None                      # per band: sum, sum2 of yearly means; nyears; ndays
    grid = None
    nfiles = 0
    years_used = []
    for year in range(y0, y1 + 1):
        ys = yn = None
        for d in bin_days(kind, idx, year):
            path = f"{C.FAST_DAILY_DIR}/{C.DAILY_LETTER}{d:%Y%m%d}_GOM_{C.DAILY_TAG}_1D.nc"
            if not os.path.exists(path):
                continue
            stray, bands, g = read_day(path)
            if grid is None:
                grid = g
                shape = stray.shape
                acc = {b: [np.zeros(shape), np.zeros(shape),
                           np.zeros(shape, "i2"), np.zeros(shape, "i4")]
                       for b in C.CLIM_BANDS}
            if ys is None:
                ys = {b: np.zeros(shape) for b in C.CLIM_BANDS}
                yn = {b: np.zeros(shape, "i2") for b in C.CLIM_BANDS}
            keep = ~np.isin(stray, C.CLIM_EXCLUDE_STRAY)
            for b, v in bands.items():
                ok = keep & np.isfinite(v)
                if b in C.GEOMETRIC_BANDS:
                    ok &= v > 0
                    with np.errstate(divide="ignore", invalid="ignore"):
                        v = np.log10(v)
                ys[b][ok] += v[ok]
                yn[b][ok] += 1
            nfiles += 1
        if ys is None:
            continue
        years_used.append(year)
        for b in C.CLIM_BANDS:
            has = yn[b] > 0
            m = np.zeros(shape)
            m[has] = ys[b][has] / yn[b][has]       # this year's mean (log10 if geometric)
            acc[b][0][has] += m[has]
            acc[b][1][has] += m[has] ** 2
            acc[b][2][has] += 1
            acc[b][3] += yn[b]
    if grid is None:
        return dict(name=name, status="no-data")

    lat, lon, latatt, lonatt, batt = grid
    tmp = out + ".part"
    os.makedirs(outdir, exist_ok=True)
    if os.path.exists(tmp):
        os.remove(tmp)
    fill = np.float32(-32767.0)
    with Dataset(tmp, "w", format="NETCDF4") as ds:
        ds.createDimension("lat", len(lat))
        ds.createDimension("lon", len(lon))
        for vname, vals, att in (("lat", lat, latatt), ("lon", lon, lonatt)):
            v = ds.createVariable(vname, "f4", (vname,))
            v.setncatts({k: a for k, a in att.items() if k != "_FillValue"})
            v[:] = vals
        for b in C.CLIM_BANDS:
            s, s2, ny, nd = acc[b]
            with np.errstate(divide="ignore", invalid="ignore"):
                mean = np.where(ny > 0, s / ny, np.nan)
                sd = np.sqrt(np.maximum(np.where(ny > 0, s2 / ny, np.nan) - mean ** 2, 0))
            mean[ny < C.CLIM_MIN_YEARS] = np.nan
            sd[ny < C.CLIM_MIN_YEARS] = np.nan
            geo = b in C.GEOMETRIC_BANDS
            if geo:
                mean = 10.0 ** mean
            units = batt[b].get("units", "")
            kw = dict(zlib=True, complevel=4, shuffle=True)
            v = ds.createVariable(b, "f4", ("lat", "lon"), fill_value=fill, **kw)
            v.long_name = f"{batt[b].get('long_name', b)}, climatological mean"
            v.units = units
            v.method = (("geometric mean (mean of log10 values, back-transformed) "
                         if geo else "arithmetic mean ") +
                        "of per-year means; each year's mean is taken over that "
                        "year's daily values in the bin")
            v[:] = np.where(np.isfinite(mean), mean, fill).astype("f4")
            v = ds.createVariable(f"{b}_sd", "f4", ("lat", "lon"), fill_value=fill, **kw)
            v.long_name = f"{b}: interannual standard deviation of the yearly means"
            v.units = "log10 units" if geo else units
            v.comment = ("population SD across base years with data"
                         + (" of log10 yearly means" if geo else ""))
            v[:] = np.where(np.isfinite(sd), sd, fill).astype("f4")
            v = ds.createVariable(f"{b}_nyears", "i2", ("lat", "lon"), **kw)
            v.long_name = f"{b}: number of base years with data in the bin"
            v[:] = ny
            v = ds.createVariable(f"{b}_ndays", "i4", ("lat", "lon"), **kw)
            v.long_name = f"{b}: number of daily values used (all base years)"
            v[:] = nd
        if kind == "8D":
            d0 = 8 * idx + 1
            span = f"day of year {d0}-{min(d0 + 7, 366)}"
        else:
            span = f"month {idx + 1:02d}"
        now = dt.datetime.now(dt.timezone.utc)
        ds.setncatts(dict(
            title=f"{C.SENSOR_NAME} {C.REGION} {C.PRODUCT_DESC} climatology, "
                  f"{'8-day' if kind == '8D' else 'monthly'}, {span}",
            climatology_version=C.CLIM_VERSION,
            climatology_type="8-day" if kind == "8D" else "monthly",
            climatology_bin=span,
            base_period=f"{C.CLIM_BASE[0]}-{C.CLIM_BASE[1]}",
            years_with_data=" ".join(map(str, years_used)),
            n_daily_files=np.int32(nfiles),
            method=("Per pixel: the mean of each year's daily values in the bin, "
                    "then the mean of those yearly means (every year weighted "
                    "equally). Geometric means (log10 space) for "
                    f"{', '.join(C.GEOMETRIC_BANDS)}; arithmetic for the others. "
                    f"Mean set to _FillValue where fewer than {C.CLIM_MIN_YEARS} "
                    "years had data."),
            straylight=("Daily values in STRAYLIGHT_MASK level 2 (straylight only) "
                        "cells excluded; level 1 (mixed) included." if C.HAS_STRAY
                        else "not applicable (no straylight mask for SST)"),
            eight_day_bins=("fixed day-of-year bins 1-8, 9-16, ..., 361-366 (the "
                            "standard NASA 8-day periods; the last has 5-6 days)"),
            source=f"daily files {C.FAST_DAILY_DIR}/{C.DAILY_LETTER}<yyyymmdd>_GOM_{C.DAILY_TAG}_1D.nc "
                   f"(pipeline_version {C.PIPELINE_VERSION})",
            pipeline_version=C.PIPELINE_VERSION,
            date_created=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            institution="USF IMaRS",
        ))
    with Dataset(tmp) as ds:                       # read-back check
        for b in C.CLIM_BANDS:
            ds[b][0, 0]
    os.replace(tmp, out)
    return dict(name=name, status="ok", years=len(years_used), files=nfiles,
                seconds=round(time.time() - t0, 1))


def copy_atomic(src, dst):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copyfile(src, dst + ".part")
    if os.path.getsize(dst + ".part") != os.path.getsize(src):
        os.remove(dst + ".part")
        raise RuntimeError(f"size mismatch copying {dst}")
    os.replace(dst + ".part", dst)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sensor", default="moda", choices=sorted(C.CLIM_SENSORS))
    ap.add_argument("--sets", nargs="+", default=["8D", "MO"], choices=["8D", "MO"])
    ap.add_argument("--bins", nargs="+", type=int, help="bin numbers (1-based)")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--force", action="store_true", help="replace existing files")
    ap.add_argument("--out", help="test output dir (no copies to bay4/pgs)")
    args = ap.parse_args()
    C.use_clim_sensor(args.sensor)
    C.check_mounts()
    os.makedirs(C.LOG_DIR, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(), logging.FileHandler(
                            f"{C.LOG_DIR}/climatology_{'' if args.sensor == 'moda' else args.sensor + '_'}{dt.date.today():%Y%m%d}.log")])
    outdir = args.out or C.FAST_CLIM_DIR
    jobs = [(k, i) for k in args.sets for i in range(46 if k == "8D" else 12)
            if not args.bins or i + 1 in args.bins]
    log.info("%d climatology files -> %s", len(jobs), outdir)
    with cf.ProcessPoolExecutor(args.workers) as ex:
        futs = {ex.submit(build_bin, k, i, outdir, args.force): (k, i) for k, i in jobs}
        for fu in cf.as_completed(futs):
            try:
                r = fu.result()
            except Exception as e:  # noqa: BLE001
                log.error("%s failed: %s", futs[fu], e)
                continue
            log.info("%s", r)
            if args.out or r["status"] != "ok":
                continue
            copy_atomic(f"{outdir}/{r['name']}", f"{C.MASTER_CLIM_DIR}/{r['name']}")
            if C.pgs_ok():
                try:
                    copy_atomic(f"{outdir}/{r['name']}", f"{C.PGS_CLIM_DIR}/{r['name']}")
                except OSError as e:
                    log.warning("pgs copy failed for %s: %s", r["name"], e)
    return 0


if __name__ == "__main__":
    sys.exit(main())
