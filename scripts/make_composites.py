#!/usr/bin/env python3
"""
make_composites.py - 8-day and monthly COMPOSITES with packaged
climatology + anomaly layers (value-added; replaces the legacy MEAN_7D
MATLAB files, switching 7D -> 8D to align with the OBPG 8-day periods).

Per 8-day window (46/year, DOY 1-8 ...) or calendar month, the daily L3m
files inside the window are averaged per pixel (MEAN, replacing the
legacy per-pixel median) and packaged with the matching climatology
slice and the anomaly (mean - climatology):

  <var>_mean  composite mean of valid pixels
  <var>_clim  climatological value for the same window (from
              make_climatology.py, base period stamped in the file)
  <var>_anom  mean - climatology (fill where either is fill)

Outputs: /srv/pgs/rois2/<region>/MEAN_8D_<key>/<sfx>/
         MODA_20210226_20210305_8D_GOM_OC.nc
         /srv/pgs/rois2/<region>/MEAN_MO_<key>/<sfx>/
         MODA_202108_MO_GOM_OC.nc
Global metadata mirrors the legacy USF IMaRS files.

Usage:
  python3 scripts/make_composites.py --region gom --sensor moda --product oc \
      --start 2021-01-01 --end 2021-12-31
  python3 scripts/make_composites.py --region gom --sensor moda --product oc \
      --period 8d --start 2021-02-26 --end 2021-03-05        # one window
"""
import argparse
import glob
import logging
import os
import re
import sys
import time
from datetime import date, datetime, timedelta

import numpy as np

log = logging.getLogger("comp")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from make_l3_1d import DATA_ROOT, PRODUCTS, REGIONS, SENSOR_PREFIX
from make_climatology import (DAY_RE, data_var_names, n_bins_8d,
                              scan_dailies, stream_dirs, FILL,
                              SENSOR_CLIM_PERIOD, GEO_MEAN_VARS,
                              read_unpacked, accumulate_one, finalize_mean)

REGION_NAMES = {
    "gom": "Gulf of Mexico (GOM)",
    "nwgom": "Northwest Gulf of Mexico (NWGOM)",
    "florida": "West Florida Shelf (FL)",
    "sfl": "South Florida (SFL)",
    "seus": "Southeast US Continental Shelf (SEUS)",
    "safr": "South Africa (SAFR)",
}
SENSOR_KEYS = {"moda": "MODA", "snpp": "VSNPP", "japs1": "JAPS1",
               "pace": "PACE_OCI", "s3a": "OLCIS3A", "s3b": "OLCIS3B"}
SENSOR_NAMES = {"moda": "MODIS-Aqua", "snpp": "VIIRS-SNPP",
                "japs1": "VIIRS-NOAA20", "pace": "PACE-OCI",
                "s3a": "OLCI Sentinel-3A", "s3b": "OLCI Sentinel-3B"}
SENSOR_L2VER = {"moda": "r2022.0", "snpp": "r2022.0", "japs1": "r2022.0",
                "pace": "V3.2", "s3a": "r2022.0", "s3b": "r2022.0"}


def window_dates_8d(year, k):
    """(start, end) dates of 8-day bin k in a given year."""
    doy0, doy1 = (k - 1) * 8 + 1, k * 8
    jan1 = date(year, 1, 1)
    d0 = jan1 + timedelta(days=doy0 - 1)
    d1 = jan1 + timedelta(days=min(doy1, (366 if _leap(year) else 365)) - 1)
    return d0, d1


def _leap(y):
    return y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)


def unpack(ds, n):
    v = ds[n]
    v.set_auto_maskandscale(False)
    a = np.asarray(v[:], dtype="f4")
    if "_FillValue" in v.ncattrs():
        a[a == np.float32(v.getncattr("_FillValue"))] = np.nan
    if "scale_factor" in v.ncattrs() and "add_offset" in v.ncattrs():
        a = a * np.float32(v.getncattr("scale_factor")) + \
            np.float32(v.getncattr("add_offset"))
    return a


def composite(files, varnames, shape):
    """Per-pixel mean of valid observations in one window (mask-aware,
    geometric mean for chlor_a)."""
    from netCDF4 import Dataset
    s = {n: np.zeros(shape, "f8") for n in varnames}
    c = {n: np.zeros(shape, "i4") for n in varnames}
    for fp in files:
        with Dataset(fp) as ds:
            stray = None
            if "STRAYLIGHT_MASK" in ds.variables:
                stray = np.asarray(ds["STRAYLIGHT_MASK"][:]) == 1
            for n in varnames:
                acc, ok = accumulate_one(read_unpacked(ds, n), n, stray)
                s[n] += acc
                c[n] += ok.astype("i4")
    return {n: (finalize_mean(n, s[n], c[n]) if c[n].any()
                else np.full(shape, np.nan)) for n in varnames}, c


def find_climdir(region, sensor, product, clim_start, clim_end):
    parent = stream_dirs(region, sensor, product)[1]
    if clim_start and clim_end:
        d = os.path.join(parent, f"clim_{clim_start}_{clim_end}")
        if not os.path.isdir(d):
            raise SystemExit(f"no climatology set at {d}")
        return d
    if sensor in SENSOR_CLIM_PERIOD:
        y0, y1 = SENSOR_CLIM_PERIOD[sensor]
        d = os.path.join(parent, f"clim_{y0}_{y1}")
        if os.path.isdir(d):
            return d
    subs = sorted(glob.glob(os.path.join(parent, "clim_*")))
    if len(subs) == 1:
        return subs[0]
    raise SystemExit(f"multiple/no climatology sets in {parent}; "
                     "give --clim-start/--clim-end")


def load_clim(path, varnames, shape):
    from netCDF4 import Dataset
    clim = {n: np.full(shape, np.nan, "f4") for n in varnames}
    if not os.path.exists(path):
        return None, None
    with Dataset(path) as ds:
        for n in varnames:
            if n in ds.variables:
                clim[n] = unpack(ds, n)
        period = (str(ds.getncattr("base_period_start")),
                  str(ds.getncattr("base_period_end")))
    return clim, period


def write_package(out_path, sample_path, varnames, mean, clim, attrs):
    """Composite + clim + anom layers, legacy-style metadata."""
    from netCDF4 import Dataset
    units_cache = {}
    with Dataset(sample_path) as sds:
        for n in varnames:
            sv = sds[n]
            units_cache[n] = sv.getncattr("units") \
                if "units" in sv.ncattrs() else ""
        lat = np.asarray(sds["lat"][:])
        lon = np.asarray(sds["lon"][:])
        glob_src = {a: sds.getncattr(a) for a in sds.ncattrs()}
    if os.path.exists(out_path):
        os.remove(out_path)
    tmp = out_path + ".part"
    with Dataset(tmp, "w") as out:
        out.createDimension("lat", len(lat))
        out.createDimension("lon", len(lon))
        cv = out.createVariable("lat", "f4", ("lat",))
        cv.units, cv.standard_name = "degrees_north", "latitude"
        cv[:] = lat
        cv = out.createVariable("lon", "f4", ("lon",))
        cv.units, cv.standard_name = "degrees_east", "longitude"
        cv[:] = lon
        clim_period = attrs.pop("clim_period")
        for n in varnames:
            u = units_cache[n]
            for tag, data, prodname in (
                    ("mean", mean[n], n),
                    ("clim", clim[n], f"{n}_climatology"),
                    ("anom", mean[n] - clim[n], f"{n}_anomaly")):
                v = out.createVariable(f"{n}_{tag}", "f4", ("lat", "lon"),
                                       zlib=True, complevel=4, fill_value=FILL)
                v.Product = prodname
                v.Units = u
                v.long_name = f"{n} {tag}"
                if tag == "clim":
                    v.setncattr("Climatology period", clim_period)
                if tag != "clim" and n in GEO_MEAN_VARS:
                    v.Averaging = "geometric mean (log10 space)"
                v[:] = np.where(np.isfinite(data), data, FILL).astype("f4")
        base = os.path.basename(out_path)
        out.title = base
        out.product_name = base
        out.id = "L3COMP//" + base
        out.history = "(OC_PROCESS_vPY) composite via make_composites.py"
        defaults = dict(Region=REGION_NAMES.get(attrs["_region"], attrs["_region"]),
                        Sensor=SENSOR_NAMES.get(attrs["_sensor"],
                                                attrs["_sensor"]),
                        **{"Level2 file version":
                           SENSOR_L2VER.get(attrs["_sensor"], ""),
                           "Original Image Source":
                           "NASA Ocean Biology Processing Group",
                           "Original Image Format": "Level-2(NetCDF)",
                           "Ocean color masks based on L2_flags":
                           "LAND,CLDICE,HIGLINT",
                           "Projection": "Equidistant Cylindrical",
                           "Image size": f"{len(lat)} pixels(N-S) x "
                                         f"{len(lon)} pixels(E-W)",
                           "LatLon Limits":
                           f"{lat.min():.4f}N to {lat.max():.4f}N "
                           f"{lon.min():.4f}W to {lon.max():.4f}W",
                           "Processing and binning": "USF IMaRS",
                           "Contact": "Dan Otis - dotis@usf.edu",
                           "CreationDate": datetime.now().strftime(
                               "%m/%d/%Y %H:%M:%S"),
                           "Climatology base period": clim_period,
                           "Straylight handling":
                           "pixels flagged by the daily STRAYLIGHT_MASK "
                           "are excluded from composite means and "
                           "climatologies"})
        for k, v in defaults.items():
            out.setncattr(k, v)
        for k, v in attrs.items():
            if not k.startswith("_"):
                out.setncattr(k, v)
    os.rename(tmp, out_path)
    return out_path


def build_8d(files, sample_path, varnames, shape, climdir, outdir,
             clim_prefix, file_prefix, roi, prod, region, sensor,
             years, d0_req, d1_req):
    """8-day windows for the requested years (only windows that overlap
    the requested date range)."""
    for y in years:
        for k in range(1, 47):
            d0, d1 = window_dates_8d(y, k)
            if d1 < d0_req or d0 > d1_req:
                continue
            sel = [fp for d, fp in files if d0 <= d <= d1]
            clim_path = os.path.join(
                climdir, f"{clim_prefix}_{roi}_{prod}_8D_CLIM_{k:03d}.nc")
            clim, cperiod = load_clim(clim_path, varnames, shape)
            if not sel or clim is None:
                log.info("8D %s..%s: %s - skipped",
                         d0, d1, "no daily data" if not sel
                         else f"no climatology ({clim_path})")
                continue
            t0 = time.time()
            mean, _ = composite(sel, varnames, shape)
            name = f"{file_prefix}_{d0:%Y%m%d}_{d1:%Y%m%d}_8D_{roi}_{prod}.nc"
            out = write_package(
                os.path.join(outdir, name), sample_path, varnames, mean,
                clim, dict(_region=region, _sensor=sensor,
                           clim_period=f"{cperiod[0][:4]}-{cperiod[1][:4]}",
                           **{"Time interval": "8-Day Composite (mean)",
                              "Composite start date": d0.strftime("%d-%b-%Y"),
                              "Composite end date": d1.strftime("%d-%b-%Y"),
                              "8-day bin": k}))
            log.info("8D %s (%d days) -> %s (%.1fs)", name, len(sel),
                     os.path.basename(out), time.time() - t0)


def build_monthly(files, sample_path, varnames, shape, climdir, outdir,
                  clim_prefix, file_prefix, roi, prod, region, sensor,
                  years, d0_req, d1_req):
    for y in years:
        for m in range(1, 13):
            d0, d1 = date(y, m, 1), (date(y + 1, 1, 1) - timedelta(days=1)
                                     if m == 12 else
                                     date(y, m + 1, 1) - timedelta(days=1))
            if d1 < d0_req or d0 > d1_req:
                continue
            sel = [fp for d, fp in files if d0 <= d <= d1]
            clim_path = os.path.join(
                climdir, f"{clim_prefix}_{roi}_{prod}_MO_CLIM_{m:02d}.nc")
            clim, cperiod = load_clim(clim_path, varnames, shape)
            if not sel or clim is None:
                log.info("MO %04d-%02d: skipped", y, m)
                continue
            t0 = time.time()
            mean, _ = composite(sel, varnames, shape)
            name = f"{file_prefix}_{y}{m:02d}_MO_{roi}_{prod}.nc"
            out = write_package(
                os.path.join(outdir, name), sample_path, varnames, mean,
                clim, dict(_region=region, _sensor=sensor,
                           clim_period=f"{cperiod[0][:4]}-{cperiod[1][:4]}",
                           **{"Time interval": "Monthly Composite (mean)",
                              "Composite start date": d0.strftime("%d-%b-%Y"),
                              "Composite end date": d1.strftime("%d-%b-%Y")}))
            log.info("MO %04d-%02d (%d days) -> %s (%.1fs)", y, m, len(sel),
                     os.path.basename(out), time.time() - t0)


def main(argv=None):
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--region", required=True, choices=sorted(REGIONS))
    ap.add_argument("--sensor", required=True, choices=sorted(PRODUCTS))
    ap.add_argument("--product", default="oc",
                    choices=sorted({p for s in PRODUCTS.values() for p in s}))
    ap.add_argument("--period", choices=["8d", "monthly", "both"],
                    default="both")
    ap.add_argument("--start", required=True, help="composite start YYYY-MM-DD")
    ap.add_argument("--end", required=True, help="composite end YYYY-MM-DD")
    ap.add_argument("--clim-start", help="climatology base period start YYYY")
    ap.add_argument("--clim-end", help="climatology base period end YYYY")
    args = ap.parse_args(argv)
    if args.product not in PRODUCTS[args.sensor]:
        ap.error(f"sensor {args.sensor} has no product '{args.product}'")

    l3mdir, _ = stream_dirs(args.region, args.sensor, args.product)
    files = scan_dailies(l3mdir, date.fromisoformat(args.start),
                         date.fromisoformat(args.end))
    if not files:
        ap.error(f"no daily files in {l3mdir} for the requested period")
    sample_path = files[-1][1]
    varnames = data_var_names(sample_path)
    from netCDF4 import Dataset
    with Dataset(sample_path) as ds:
        shape = (len(ds.dimensions["lat"]), len(ds.dimensions["lon"]))
    log.info("%d daily files %s..%s, vars %s, grid %s",
             len(files), files[0][0], files[-1][0], varnames, shape)

    climdir = find_climdir(args.region, args.sensor, args.product,
                           args.clim_start, args.clim_end)
    log.info("climatology set: %s", climdir)

    spec = PRODUCTS[args.sensor][args.product]
    sfx = spec["l2dir_suffix"]
    clim_prefix = SENSOR_PREFIX[args.sensor]     # clim file naming (A_, P_)
    file_prefix = SENSOR_KEYS[args.sensor]       # composite naming (MODA_)
    roi = args.region.upper()
    d0, d1 = (date.fromisoformat(args.start), date.fromisoformat(args.end))
    years = range(d0.year, d1.year + 1)

    periods = (["8d", "monthly"] if args.period == "both" else [args.period])
    for p in periods:
        key = "8D" if p == "8d" else "MO"
        outdir = os.path.join(DATA_ROOT, args.region,
                              f"MEAN_{key}_{file_prefix}", sfx)
        os.makedirs(outdir, exist_ok=True)
        if p == "8d":
            build_8d(files, sample_path, varnames, shape, climdir, outdir,
                     clim_prefix, file_prefix, roi, sfx, args.region,
                     args.sensor, years, d0, d1)
        else:
            build_monthly(files, sample_path, varnames, shape, climdir,
                          outdir, clim_prefix, file_prefix, roi, sfx,
                          args.region, args.sensor, years, d0, d1)


if __name__ == "__main__":
    main()
