#!/usr/bin/env python3
"""
make_climatology.py - 8-day and monthly climatologies from the daily L3m
archive of any stream (region / sensor / product).

Method
------
Every daily file's date (parsed from the filename) maps to
  - an 8-day bin: 46 per year (DOY 1-8, 9-16, ..., 361-366; leap years
    fold Feb 29 into its DOY window and the last window is short), and
  - a calendar month (1-12).
For each period bin, every pixel accumulates the SUM and COUNT of valid
observations across ALL years in the base period; mean = sum/count where
count > 0. Per-pixel observation counts are stored as 'nobs'. Only data
layers are averaged (STRAYLIGHT_MASK is excluded; ABI is a data product
and included).

Two passes over the archive (one per period type) keep memory flat: only
one bin's accumulators are live at a time (safe even for PACE AOP's ~175
bands).

Outputs (per stream) in /srv/pgs/rois2/<region>/L3_CLIM_<sensor>_v2/<sfx>/:
  <P>_<ROI>_<PROD>_8D_CLIM_001..046.nc   (bin index; DOY range in global attrs)
  <P>_<ROI>_<PROD>_MO_CLIM_01..12.nc

Usage:
  python3 scripts/make_climatology.py --region gom --sensor moda --product oc
  python3 scripts/make_climatology.py --region gom --sensor moda --product oc \
      --start 2020-01-01 --end 2022-12-31 --bins 8,9 --period 8d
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

log = logging.getLogger("clim")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from make_l3_1d import DATA_ROOT, PRODUCTS, REGIONS, SENSOR_PREFIX

DAY_RE = re.compile(
    r"^(?P<pfx>[A-Z0-9]+)(?P<ymd>\d{8})_(?P<roi>[A-Z0-9]+)_(?P<prod>[A-Z0-9]+)"
    r"_1D\.nc$")
FILL = np.float32(-32767.0)

# Per-sensor climatology base period (years). The period is sensor-
# dependent: e.g. MODIS avoids the degraded later years. Sensors without
# an entry fall back to auto-detecting complete archive years.
SENSOR_CLIM_PERIOD = {
    "moda": (2003, 2022),   # user decision 2026-11-19
}

# log-normally distributed products are averaged geometrically (mean of
# log10, then 10^x); valid positive values only
GEO_MEAN_VARS = {"chlor_a"}

# pixels flagged by the daily STRAYLIGHT_MASK exist only thanks to
# straylight-flagged observations; composites/climatologies exclude them
STRAYLIGHT_MASK_NAME = "STRAYLIGHT_MASK"


def read_unpacked(ds, name):
    v = ds[name]
    v.set_auto_maskandscale(False)
    a = np.asarray(v[:], dtype="f4")
    if "_FillValue" in v.ncattrs():
        a[a == np.float32(v.getncattr("_FillValue"))] = np.nan
    if "scale_factor" in v.ncattrs() and "add_offset" in v.ncattrs():
        a = a * np.float32(v.getncattr("scale_factor")) + \
            np.float32(v.getncattr("add_offset"))
    return a


def accumulate_one(raw, name, stray_mask):
    """Returns (accumulator, valid) for one var from one file."""
    ok = np.isfinite(raw)
    if stray_mask is not None:
        ok &= ~stray_mask
    if name in GEO_MEAN_VARS:
        ok &= raw > 0
        acc = np.where(ok, np.log10(np.where(ok, raw, 1.0)), 0.0)
    else:
        acc = np.where(ok, raw, 0.0)
    return acc, ok


def finalize_mean(name, acc, count):
    m = acc / np.maximum(count, 1)
    if name in GEO_MEAN_VARS:
        m = np.power(10.0, m)
    return m


def n_bins_8d(d):
    """8-day bin index (1..46) for a date; DOY windows, leap-safe."""
    doy = d.timetuple().tm_yday
    return min((doy - 1) // 8 + 1, 46)


def bin8_doy_range(k):
    return (k - 1) * 8 + 1, k * 8


def stream_dirs(region, sensor, product):
    spec = PRODUCTS[sensor][product]
    sfx = spec["l2dir_suffix"]
    l3mdir = os.path.join(DATA_ROOT, region, f"L3_1D_{sensor}_v2", sfx)
    # climatologies live in a base-period subdir so several periods can
    # coexist (e.g. clim_2003_2019 vs clim_2003_2025)
    climdir = os.path.join(DATA_ROOT, region, f"L3_CLIM_{sensor}_v2", sfx)
    return l3mdir, climdir


def scan_dailies(l3mdir, start, end):
    """[(date, path)] for daily files inside the base period."""
    out = []
    for fp in sorted(glob.glob(os.path.join(l3mdir, "*_1D.nc"))):
        m = DAY_RE.match(os.path.basename(fp))
        if not m:
            continue
        d = datetime.strptime(m.group("ymd"), "%Y%m%d").date()
        if start <= d <= end:
            out.append((d, fp))
    return out


def data_var_names(sample_path):
    """2-D data variables of the stream (lat/lon grid, no masks)."""
    from netCDF4 import Dataset
    with Dataset(sample_path) as ds:
        names = [n for n, v in ds.variables.items()
                 if v.ndim == 2 and v.dimensions == ("lat", "lon")
                 and n not in ("lat", "lon", "STRAYLIGHT_MASK")]
    return sorted(names)


def accumulate(files, varnames, shape):
    """Per-bin accumulators (mask-aware, geo-mean aware).
    Returns (sums, counts); apply finalize_mean() before writing."""
    from netCDF4 import Dataset
    s = {n: np.zeros(shape, "f8") for n in varnames}
    c = {n: np.zeros(shape, "i4") for n in varnames}
    for fp in files:
        with Dataset(fp) as ds:
            stray = None
            if STRAYLIGHT_MASK_NAME in ds.variables:
                stray = np.asarray(ds[STRAYLIGHT_MASK_NAME][:]) == 1
            for n in varnames:
                raw = read_unpacked(ds, n)
                acc, ok = accumulate_one(raw, n, stray)
                s[n] += acc
                c[n] += ok.astype("i4")
    return s, c


def write_clim(out_path, sample_path, varnames, s, c, extra_attrs):
    """Write one climatology bin file; verify it afterwards."""
    from netCDF4 import Dataset
    if os.path.exists(out_path):
        os.remove(out_path)
    tmp = out_path + ".part"
    with Dataset(sample_path) as sds:
        lat = np.asarray(sds["lat"][:])
        lon = np.asarray(sds["lon"][:])
    with Dataset(tmp, "w") as out:
        out.createDimension("lat", len(lat))
        out.createDimension("lon", len(lon))
        cv = out.createVariable("lat", "f4", ("lat",))
        cv.units = "degrees_north"
        cv.standard_name = "latitude"
        cv[:] = lat
        cv = out.createVariable("lon", "f4", ("lon",))
        cv.units = "degrees_east"
        cv.standard_name = "longitude"
        cv[:] = lon
        with Dataset(sample_path) as sds:
            for n in varnames:
                sv = sds[n]
                s[n] = np.where(c[n] > 0, finalize_mean(n, s[n], c[n]), np.nan)
                mv = out.createVariable(n, "f4", ("lat", "lon"),
                                        zlib=True, complevel=4,
                                        fill_value=FILL)
                for att in ("units", "long_name", "standard_name"):
                    if att in sv.ncattrs():
                        mv.setncattr(att, sv.getncattr(att))
                mv.cell_methods = "time: mean within years time: mean over years"
                mv.comment = ("climatology over the base period; see nobs "
                              "for the per-pixel observation count")
                if n in GEO_MEAN_VARS:
                    mv.Averaging = "geometric mean (log10 space)"
                mv[:] = np.where(np.isfinite(s[n]), s[n], FILL).astype("f4")
                nv = out.createVariable(f"nobs_{n}", "i2", ("lat", "lon"),
                                        zlib=True, complevel=4, fill_value=-1)
                nv.long_name = f"observation count for {n} climatology"
                nv.units = "1"
                nv[:] = np.minimum(c[n], 32767).astype("i2")
            for att in ("Conventions", "institution", "license", "references",
                        "sensor", "platform"):
                if att in sds.ncattrs():
                    out.setncattr(att, sds.getncattr(att))
        base = os.path.basename(out_path)
        out.title = base
        out.product_name = base
        out.id = "L3CLIM//" + base
        out.history = ("(OC_PROCESS_vPY) climatology from daily L3m files "
                       "via make_climatology.py")
        for k, v in extra_attrs.items():
            out.setncattr(k, v)
    os.rename(tmp, out_path)
    return out_path


def build_period(period, files, sample_path, climdir, prefix, roi, prod,
                 varnames, shape, only_bins=None, base_attrs=None):
    """One pass over the archive for one period type."""
    from netCDF4 import Dataset
    t0 = time.time()
    nbins, keyfn, label = ((46, n_bins_8d, "8D") if period == "8d"
                           else (12, lambda d: d.month, "MO"))
    made = 0
    for k in range(1, nbins + 1):
        if only_bins and k not in only_bins:
            continue
        sel = [(d, fp) for d, fp in files if keyfn(d) == k]
        if not sel:
            log.info("%s bin %02d: no input files, skipped", label, k)
            continue
        s, c = accumulate([fp for _, fp in sel], varnames, shape)
        if period == "8d":
            d0, d1 = bin8_doy_range(k)
            attrs = dict(base_attrs or {}, bin_index=k, bin_start_doy=d0,
                         bin_end_doy=d1,
                         period="8-day climatology window")
            name = f"{prefix}_{roi}_{prod}_8D_CLIM_{k:03d}.nc"
        else:
            attrs = dict(base_attrs or {}, month=k,
                         period="monthly climatology window")
            name = f"{prefix}_{roi}_{prod}_MO_CLIM_{k:02d}.nc"
        out = write_clim(os.path.join(climdir, name), sample_path,
                         varnames, s, c, attrs)
        made += 1
        log.info("%s bin %02d: %d days -> %s (%.1fs)", label, k,
                 len(sel), os.path.basename(out), time.time() - t0)
        t0 = time.time()
    return made


def default_base_period(files):
    """Jan 1 of the first COMPLETE archive year .. Dec 31 of the last.

    A partial first year (e.g. MODIS-Aqua starting 2002-07) is excluded so
    every 8-day bin and month draws from the same set of years."""
    dates = [d for d, _ in files]
    first, last = min(dates), max(dates)
    y0 = first.year if (first.month, first.day) == (1, 1) else first.year + 1
    y1 = last.year if (last.month, last.day) == (12, 31) else last.year - 1
    if y1 < y0:
        y1 = last.year          # degenerate archives shorter than one year
    return date(y0, 1, 1), date(y1, 12, 31)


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
    ap.add_argument("--start", help="base-period start YYYY-MM-DD "
                                    "(default: full archive)")
    ap.add_argument("--end", help="base-period end YYYY-MM-DD")
    ap.add_argument("--bins", help="comma list of bin numbers to build "
                                   "(testing; default all)")
    args = ap.parse_args(argv)
    if args.product not in PRODUCTS[args.sensor]:
        ap.error(f"sensor {args.sensor} has no product '{args.product}'")

    l3mdir, climdir = stream_dirs(args.region, args.sensor, args.product)
    if not os.path.isdir(l3mdir):
        ap.error(f"no daily archive at {l3mdir}")
    os.makedirs(climdir, exist_ok=True)

    d0 = date.fromisoformat(args.start) if args.start else None
    d1 = date.fromisoformat(args.end) if args.end else None
    all_files = scan_dailies(l3mdir, date(2000, 1, 1), date.today())
    if not all_files:
        ap.error(f"no daily files in {l3mdir}")
    if d0 is None or d1 is None:
        if args.sensor in SENSOR_CLIM_PERIOD and not args.start and not args.end:
            y0, y1 = SENSOR_CLIM_PERIOD[args.sensor]
            d0, d1 = date(y0, 1, 1), date(y1, 12, 31)
            log.info("base period (sensor default): %s .. %s", d0, d1)
        else:
            a0, a1 = default_base_period(all_files)
            d0, d1 = d0 or a0, d1 or a1
            log.info("base period (auto): %s .. %s", d0, d1)
    files = [(d, fp) for d, fp in all_files if d0 <= d <= d1]
    if not files:
        ap.error(f"no daily files in {l3mdir} for {d0}..{d1}")
    sample_path = files[-1][1]
    varnames = data_var_names(sample_path)
    with __import__("netCDF4").Dataset(sample_path) as ds:
        shape = (len(ds.dimensions["lat"]), len(ds.dimensions["lon"]))
    log.info("%d daily files %s..%s, vars %s, grid %s",
             len(files), files[0][0], files[-1][0], varnames, shape)

    only_bins = ({int(b) for b in args.bins.split(",")}
                 if args.bins else None)
    prefix = SENSOR_PREFIX[args.sensor]
    roi = args.region.upper()
    prod = PRODUCTS[args.sensor][args.product]["l2dir_suffix"]
    climdir = os.path.join(climdir, f"clim_{d0.year}_{d1.year}")
    os.makedirs(climdir, exist_ok=True)
    base_attrs = dict(base_period_start=d0.isoformat(),
                      base_period_end=d1.isoformat())

    periods = (["8d", "monthly"] if args.period == "both" else [args.period])
    for p in periods:
        n = build_period(p, files, sample_path, climdir, prefix, roi, prod,
                         varnames, shape, only_bins, base_attrs)
        log.info("%s: %d climatology file(s) written to %s", p, n, climdir)


if __name__ == "__main__":
    main()
