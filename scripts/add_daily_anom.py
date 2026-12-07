#!/usr/bin/env python3
"""
add_daily_anom.py - Inject <var>_clim + <var>_anom layers into the daily
L3m files of a stream (the value-added package the legacy MATLAB flow
embedded in its 1D files; anomalies use the matching 8-day climatology
window, which is less noisy than daily climatology).

Files are REWRITTEN from scratch in /tmp (variable deletion is broken in
this netCDF4-python build, so in-place edits can never remove old layers)
and moved back with size verification. Idempotent: a file already carrying
the requested base period's _clim/_anom layers is skipped; if the stamped
"Climatology base period" differs (e.g. climatology rebuilt for a new
period), the file is rewritten.

Usage:
  python3 scripts/add_daily_anom.py --region gom --sensor moda --product oc
  python3 scripts/add_daily_anom.py --region florida --sensor moda \
      --product oc --dirs /srv/pgs/rois2/florida/L3_1D_moda_v2/OC
  python3 scripts/add_daily_anom.py ... --start 2021-01-01 --end 2021-12-31
"""
import argparse
import glob
import logging
import os
import sys
import time
from datetime import date

import numpy as np

log = logging.getLogger("anom")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from make_l3_1d import DATA_ROOT, PRODUCTS, REGIONS, SENSOR_PREFIX, robust_move
from make_climatology import (SENSOR_CLIM_PERIOD, data_var_names,
                              n_bins_8d, scan_dailies, stream_dirs, FILL)
from make_composites import find_climdir, unpack


def clim_tag(y0, y1):
    return f"{y0}-{y1}"


def rewrite_with_anom(src_path, clim_bin_path, varnames, clim_period):
    """Copy src -> /tmp, adding <var>_clim and <var>_anom layers."""
    from netCDF4 import Dataset

    with Dataset(src_path) as s:
        lat = np.asarray(s["lat"][:])
        lon = np.asarray(s["lon"][:])
        lat_attrs = {a: s["lat"].getncattr(a) for a in s["lat"].ncattrs()
                     if a != "_FillValue"}
        lon_attrs = {a: s["lon"].getncattr(a) for a in s["lon"].ncattrs()
                     if a != "_FillValue"}
        # base data layers only - stale _clim/_anom from an older period
        # are regenerated, never copied
        varlist = []
        for n, v in s.variables.items():
            if v.ndim != 2 or v.dimensions != ("lat", "lon"):
                continue
            if n.endswith("_clim") or n.endswith("_anom"):
                continue
            attrs = {a: v.getncattr(a) for a in v.ncattrs()
                     if a not in ("_FillValue", "scale_factor", "add_offset")}
            varlist.append((n, attrs, unpack(s, n)))
        # mask layers are copied but never get clim/anom layers
        anom_vars = [n for n, _, _ in varlist if n != "STRAYLIGHT_MASK"]
        gattrs = {a: s.getncattr(a) for a in s.ncattrs()}

    clim = {}
    with Dataset(clim_bin_path) as cs:
        for n in anom_vars:
            clim[n] = unpack(cs, n) if n in cs.variables \
                else np.full(lat.shape + lon.shape, np.nan, "f4")

    tmp = os.path.join("/tmp", "anom_" + os.path.basename(src_path))
    if os.path.exists(tmp):
        os.remove(tmp)
    with Dataset(tmp, "w") as o:
        o.createDimension("lat", len(lat))
        o.createDimension("lon", len(lon))
        cv = o.createVariable("lat", "f4", ("lat",))
        for a, v in lat_attrs.items():
            cv.setncattr(a, v)
        cv[:] = lat
        cv = o.createVariable("lon", "f4", ("lon",))
        for a, v in lon_attrs.items():
            cv.setncattr(a, v)
        cv[:] = lon
        for n, attrs, base in varlist:
            nv = o.createVariable(n, "f4", ("lat", "lon"),
                                  zlib=True, complevel=4, fill_value=FILL)
            for a, v in attrs.items():
                nv.setncattr(a, v)
            nv[:] = np.where(np.isfinite(base), base, FILL).astype("f4")
            if n not in anom_vars:
                continue
            u = attrs.get("units", "")
            cvv = o.createVariable(f"{n}_clim", "f4", ("lat", "lon"),
                                   zlib=True, complevel=4, fill_value=FILL)
            cvv.Product = f"{n}_climatology"
            cvv.Units = u
            cvv.long_name = f"{n} climatology"
            cvv.setncattr("Climatology period", clim_period)
            cvv[:] = np.where(np.isfinite(clim[n]), clim[n], FILL).astype("f4")
            av = o.createVariable(f"{n}_anom", "f4", ("lat", "lon"),
                                  zlib=True, complevel=4, fill_value=FILL)
            av.Product = f"{n}_anomaly"
            av.Units = u
            av.long_name = f"{n} anomaly (daily - 8-day climatology)"
            anom = base - clim[n]
            av[:] = np.where(np.isfinite(anom), anom, FILL).astype("f4")
        base_name = os.path.basename(src_path)
        for k, v in gattrs.items():
            if k != "Climatology base period":
                o.setncattr(k, v)
        o.setncattr("Climatology base period", clim_period)
        o.title = base_name
        o.product_name = base_name
    return tmp


def process_dir(d, files, varnames, climdir, prefix, roi, prod, y0, y1,
                dry_run=False):
    period = clim_tag(y0, y1)
    done = skip = fail = 0
    for dte, fp in files:
        with __import__("netCDF4").Dataset(fp) as ds:
            g = ds.ncattrs()
            stamped = str(ds.getncattr("Climatology base period")) \
                if "Climatology base period" in g else None
            has_anom = f"{varnames[0]}_anom" in ds.variables
        if stamped == period and has_anom:
            skip += 1
            continue
        k = n_bins_8d(dte)
        clim_path = os.path.join(
            climdir, f"{prefix}_{roi}_{prod}_8D_CLIM_{k:03d}.nc")
        if not os.path.exists(clim_path):
            log.warning("%s: no climatology bin %03d, skipped",
                        os.path.basename(fp), k)
            fail += 1
            continue
        if dry_run:
            print(f"would rewrite {os.path.basename(fp)} "
                  f"(stamped: {stamped}, bin {k:03d})")
            continue
        t0 = time.time()
        tmp = rewrite_with_anom(fp, clim_path, varnames, period)
        # quick structural check before moving
        from netCDF4 import Dataset
        import xarray as xr
        with Dataset(tmp) as ds:
            assert f"{varnames[0]}_clim" in ds.variables and \
                f"{varnames[0]}_anom" in ds.variables
            assert ds.product_name == os.path.basename(fp)
        xr.open_dataset(tmp, engine="netcdf4").close()
        robust_move(tmp, fp)
        done += 1
        if done % 100 == 0:
            log.info("progress: %d rewritten, %d skipped, %.1fs avg",
                     done, skip, (time.time() - t0))
    return done, skip, fail


def main(argv=None):
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--region", required=True, choices=sorted(REGIONS))
    ap.add_argument("--sensor", required=True, choices=sorted(PRODUCTS))
    ap.add_argument("--product", default="oc",
                    choices=sorted({p for s in PRODUCTS.values() for p in s}))
    ap.add_argument("--dirs", help="override: dirs with daily files "
                                   "(space-separated; for regional subsets)")
    ap.add_argument("--start", help="only files from this date")
    ap.add_argument("--end", help="only files to this date")
    ap.add_argument("--clim-start", help="climatology base period start YYYY")
    ap.add_argument("--clim-end", help="climatology base period end YYYY")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    if args.product not in PRODUCTS[args.sensor]:
        ap.error(f"sensor {args.sensor} has no product '{args.product}'")

    # base period: explicit > per-sensor default > single existing set
    if args.clim_start and args.clim_end:
        y0, y1 = int(args.clim_start), int(args.clim_end)
    elif args.sensor in SENSOR_CLIM_PERIOD:
        y0, y1 = SENSOR_CLIM_PERIOD[args.sensor]
    else:
        subs = sorted(glob.glob(os.path.join(
            stream_dirs(args.region, args.sensor, args.product)[1],
            "clim_*")))
        if len(subs) != 1:
            ap.error("no/ambiguous climatology set; give --clim-start/--clim-end")
        y0, y1 = (int(x) for x in subs[0].rsplit("clim_", 1)[1].split("_"))
    climdir = find_climdir(args.region, args.sensor, args.product,
                           str(y0), str(y1))
    log.info("climatology set: %s (%s-%s)", climdir, y0, y1)

    varnames = None
    total_done = total_skip = total_fail = 0
    dirs = (args.dirs.split() if args.dirs else
            [stream_dirs(args.region, args.sensor, args.product)[0]])
    for d in dirs:
        d0 = date.fromisoformat(args.start) if args.start else date(2000, 1, 1)
        d1 = date.fromisoformat(args.end) if args.end else date.today()
        files = scan_dailies(d, d0, d1)
        if not files:
            log.info("%s: no daily files", d)
            continue
        if varnames is None:
            varnames = data_var_names(files[-1][1])
        log.info("%s: %d file(s), vars %s", d, len(files), varnames)
        prefix = SENSOR_PREFIX[args.sensor]
        done, skip, fail = process_dir(
            d, files, varnames, climdir, prefix, args.region.upper(),
            PRODUCTS[args.sensor][args.product]["l2dir_suffix"], y0, y1,
            dry_run=args.dry_run)
        total_done += done
        total_skip += skip
        total_fail += fail
    log.info("done: %d rewritten, %d already current, %d without climatology",
             total_done, total_skip, total_fail)


if __name__ == "__main__":
    main()
