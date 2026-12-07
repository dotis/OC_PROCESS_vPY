#!/usr/bin/env python3
"""
extract_ts.py - Daily time-series extraction for locations of interest.

Location groups live in /srv/yin/dotis/DB_files/DB_v24/loc_files/<group>/
as geojson (Polygon / Point / MultiPoint / MultiPolygon). For each
location and each product of a stream's daily L3m files:
  - Point/MultiPoint: mean of the 3x3 pixel box around the nearest pixel
  - Polygon: mean over pixels whose center falls inside the polygon
  - pixels flagged by the daily STRAYLIGHT_MASK are EXCLUDED
  - <var>_clim / <var>_anom layers are picked up from the daily files
    when present (they appear after add_daily_anom.py runs)

Outputs mirror the legacy MATLAB csv_ts_data (same dir, same names):
  <GROUP>_<var>_TS_MODA_daily_<loc>.csv  with header
  Time,mean,climatology,anomaly  and dates DD-MM-YYYYT00:00:00Z
plus a metrics summary per group: <GROUP>_MODA_daily_metrics.csv with
(loc, var, mean, std, cov, numobs, first, last).

Usage:
  python3 scripts/extract_ts.py --group GOM
  python3 scripts/extract_ts.py --group SEUS_MBON
  python3 scripts/extract_ts.py --group GOM --start 2003-01-01 --end 2022-12-31
"""
import argparse
import csv
import glob
import json
import logging
import os
import sys
import time
from datetime import date, datetime, timedelta

import numpy as np

log = logging.getLogger("ts")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from make_l3_1d import DATA_ROOT, PRODUCTS
from make_climatology import GEO_MEAN_VARS, read_unpacked

LOC_ROOT = "/srv/yin/dotis/DB_files/DB_v24/loc_files"
DAY_RE_TS = __import__("re").compile(r"([A-Z0-9]+)(\d{8})_")

# group -> (out csv dir, prefix, region grid, note)
GROUPS = {
    "GOM": dict(out=f"{DATA_ROOT}/gom/csv_ts_data/data", prefix="GOM",
                region="gom"),
    "SEUS": dict(out=f"{DATA_ROOT}/seus/csv_ts_data/data", prefix="SEUS",
                 region="seus"),
    "MBON_SFER": dict(out=f"{DATA_ROOT}/gom/csv_ts_data/data",
                      prefix="MBON_SFER", region="gom"),
    "SEUS_MBON": dict(out=f"{DATA_ROOT}/gom/csv_ts_data/data",
                      prefix="SEUS_MBON", region="gom"),
}
SENSOR = "moda"
PRODUCTS_EXTRACT = ["chlor_a", "Kd_490", "Rrs_667", "nflh", "par", "ABI"]


def load_locs(group):
    """[(name, type, coords)] for every feature in the group.

    Naming mirrors the legacy MATLAB flow: the geojson FILE BASENAME is
    the location name (feature 'name' properties are KML leftovers like
    'Carysfort_box' and are ignored). MultiPoint files produce
    <basename>_<index> per point."""
    locs = []
    for fp in sorted(glob.glob(os.path.join(LOC_ROOT, group, "*.geojson"))):
        base = os.path.basename(fp).replace(".geojson", "")
        d = json.load(open(fp))
        feats = d["features"]
        if isinstance(feats, dict):
            feats = [feats]
        for i, f in enumerate(feats):
            g = f["geometry"]
            name = base if len(feats) == 1 else f"{base}_{i}"
            if g["type"] == "MultiPoint":
                for j, pt in enumerate(g["coordinates"]):
                    locs.append((f"{base}_{j:03d}", "Point", pt))
            elif g["type"] == "Point":
                locs.append((name, "Point", g["coordinates"]))
            elif g["type"] == "Polygon":
                locs.append((name, "Polygon", g["coordinates"][0]))
            elif g["type"] == "MultiPolygon":
                for j, poly in enumerate(g["coordinates"]):
                    locs.append((f"{base}_{j}", "Polygon", poly[0]))
            else:
                log.warning("unsupported geometry %s in %s", g["type"], fp)
    return locs


def pixel_sel(loc, kind, lat, lon, half=1):
    """Indices (ilat, ilon) selecting the pixels for one location."""
    while isinstance(loc[0], (list, tuple)):
        loc = loc[0]
    lonv, latv = float(loc[0]), float(loc[1])
    iy = int(np.argmin(np.abs(lat - latv)))
    ix = int(np.argmin(np.abs(lon - lonv)))
    iy0, iy1 = max(iy - half, 0), min(iy + half, len(lat) - 1)
    ix0, ix1 = max(ix - half, 0), min(ix + half, len(lon) - 1)
    return np.arange(iy0, iy1 + 1), np.arange(ix0, ix1 + 1)


def polygon_sel(ring, lat, lon):
    """Pixel indices whose center is inside the polygon ring."""
    lons = [p[0] for p in ring]
    lats = [p[1] for p in ring]
    x0, x1 = min(lons), max(lons)
    y0, y1 = min(lats), max(lats)
    jj, ii = np.where((lon[None, :] >= x0) & (lon[None, :] <= x1)
                      & (lat[:, None] >= y0) & (lat[:, None] <= y1))
    inside = []
    for jj_i, ii_i in zip(jj, ii):
        if point_in_ring(lon[ii_i], lat[jj_i], ring):
            inside.append((jj_i, ii_i))
    if not inside:
        return None
    return (np.array([a for a, _ in inside]),
            np.array([b for _, b in inside]))


def point_in_ring(x, y, ring):
    """Ray casting."""
    inside = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if ((yi > y) != (yj > y)) and \
                (x < (xj - xi) * (y - yi) / (yj - yi) + xi):
            inside = not inside
        j = i
    return inside


def extract_group(group, vars_, start, end, min_valid_frac=0.25,
                  update=False):
    cfg = GROUPS[group]
    region = cfg["region"]
    spec = PRODUCTS[SENSOR][  # MODIS oc product stream
        "oc"] if SENSOR == "moda" else None
    l3dir = os.path.join(DATA_ROOT, region, "L3_1D_moda_v2", "OC")
    if not os.path.isdir(l3dir):
        log.warning("%s: L3 archive %s not built yet - skipped",
                    group, l3dir)
        return None
    files = []
    for fp in sorted(glob.glob(os.path.join(l3dir, "*_1D.nc"))):
        m = DAY_RE_TS.search(os.path.basename(fp))
        if not m:
            continue
        d = datetime.strptime(m.group(2), "%Y%m%d").date()
        if (start is None or d >= start) and (end is None or d <= end):
            files.append((d, fp))
    if not files:
        log.warning("%s: no daily files in range", group)
        return None

    # --update: restrict the scan to a recent window and merge over the
    # existing CSVs (fresher values win). Full era runs when no CSVs exist.
    base_rows = {}
    if update:
        existing = glob.glob(os.path.join(
            cfg["out"], f"{cfg['prefix']}_*_TS_MODA_daily_*.csv"))
        if existing:
            last = None
            for fp in existing:
                with open(fp, errors="replace") as f:
                    rows = [ln for ln in f if not ln.startswith("Time,")]
                for ln in reversed(rows):
                    try:
                        last = datetime.strptime(
                            ln.split(",")[0][:10], "%m-%d-%Y").date()
                        break
                    except ValueError:
                        continue
                if last:
                    break
            if last:
                win_start = last - timedelta(days=14)
                if start is None or start < win_start:
                    start = win_start
                files = [(d, fp) for d, fp in files if d >= start]
                log.info("%s: update mode - %d days since %s", group,
                         len(files), start)

    from netCDF4 import Dataset
    sample = files[-1][1]
    with Dataset(sample) as ds:
        lat = np.asarray(ds["lat"][:])
        lon = np.asarray(ds["lon"][:])
    avail = [v for v in vars_ if v in
             (list(__import__("netCDF4").Dataset(sample).variables))]
    log.info("%s: %d days, %d vars, grid %dx%d",
             group, len(files), len(avail), len(lat), len(lon))

    locs = load_locs(group)
    log.info("%s: %d locations", group, len(locs))
    sels = []
    want_locs = ({s.strip() for s in os.environ.get("TS_LOCS", "").split(",")}
                 if os.environ.get("TS_LOCS") else None)
    for name, kind, geom in locs:
        if want_locs and name not in want_locs:
            continue
        if kind == "Point":
            idx = pixel_sel(geom, kind, lat, lon)
            sels.append((name, idx, int(len(idx[0]) * len(idx[1]))))
        else:
            idx = polygon_sel(geom, lat, lon)
            if idx is None:
                log.warning("%s: %s polygon has no in-grid pixels - skipped",
                            group, name)
                continue
            sels.append((name, idx, int(len(idx[0]))))

    # time series storage: {loc: {var: {date: (mean, std, cov, nobs, cl, an)}}}
    ts = {name: {v: {} for v in avail} for name, _, _ in sels}
    t0 = time.time()
    for n_day, (d, fp) in enumerate(files):
        with Dataset(fp) as ds:
            stray = None
            if "STRAYLIGHT_MASK" in ds.variables:
                stray = np.asarray(ds["STRAYLIGHT_MASK"][:]) == 1
            for v in avail:
                grid = read_unpacked(ds, v)
                clim = read_unpacked(ds, f"{v}_clim") \
                    if f"{v}_clim" in ds.variables else None
                anom = read_unpacked(ds, f"{v}_anom") \
                    if f"{v}_anom" in ds.variables else None
                for name, (jj, ii), npix in sels:
                    vals = grid[jj, ii]
                    ok = np.isfinite(vals)
                    if stray is not None:
                        ok &= ~stray[jj, ii]
                    nobs = int(ok.sum())
                    if nobs:
                        mean = float(np.mean(vals[ok]))
                        std = float(np.std(vals[ok]))
                        cov = std / mean if mean else np.nan
                    else:
                        mean = std = cov = np.nan
                    cl = float(np.nanmean(clim[jj, ii])) if clim is not None \
                        and np.isfinite(clim[jj, ii]).any() else np.nan
                    an = float(np.nanmean(anom[jj, ii])) if anom is not None \
                        and np.isfinite(anom[jj, ii]).any() else np.nan
                    # quality rule (user): valid fraction < 25% -> the point
                    # is left out of the time series (values blanked; the
                    # counts stay visible so the reason is traceable)
                    if nobs / npix < min_valid_frac:
                        mean = std = cov = np.nan
                    ts[name][v][d] = (mean, std, cov, nobs, npix, cl, an)
        if (n_day + 1) % 500 == 0:
            log.info("%s: %d/%d days (%.0fs)", group, n_day + 1,
                     len(files), time.time() - t0)

    # write CSVs (legacy-compatible layout + per-day pixel statistics)
    os.makedirs(cfg["out"], exist_ok=True)
    metric_rows = []
    for name, _, _ in sels:
        for v in avail:
            series = ts[name][v]
            vals = np.array([series[d][0] for d in sorted(series)])
            finite = vals[np.isfinite(vals)]
            out_path = os.path.join(
                cfg["out"], f"{cfg['prefix']}_{v}_TS_MODA_daily_{name}.csv")
            # merge with existing rows in update mode (fresher wins)
            rows = {}
            if update and os.path.exists(out_path):
                with open(out_path, errors="replace") as f:
                    r = csv.reader(f)
                    next(r, None)
                    for row in r:
                        try:
                            dd = datetime.strptime(
                                row[0][:10], "%m-%d-%Y").date()
                        except (ValueError, IndexError):
                            continue
                        rows[dd] = row[1:]
            for d in sorted(series):
                m, sd, cv, nb, npix, cl, an = series[d]
                rows[d] = [d.strftime("%m-%d-%YT00:00:00Z"),
                           fmt(m), fmt(cl), fmt(an),
                           fmt(sd), fmt(cv),
                           nb if nb else "NaN", npix]
            with open(out_path, "w", newline="") as f:
                w = csv.writer(f)
                w.writerow(["Time", "mean", "climatology", "anomaly",
                            "stdev", "cov", "numobs", "npix"])
                for d in sorted(rows):
                    w.writerow(rows[d])
            if len(finite):
                gm = (10 ** np.mean(np.log10(finite))
                      if v in GEO_MEAN_VARS else float(np.mean(finite)))
                sd = float(np.std(finite))
                metric_rows.append(
                    dict(loc=name, var=v, nobs=len(finite),
                         mean=gm, std=sd,
                         cov=sd / gm if gm else np.nan,
                         first=str(min(series)),
                         last=str(max(series))))
    met_path = os.path.join(cfg["out"],
                            f"{cfg['prefix']}_MODA_daily_metrics.csv")
    with open(met_path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["loc", "var", "nobs", "mean",
                                          "std", "cov", "first", "last"])
        w.writeheader()
        for r in metric_rows:
            w.writerow({k: (f"{r[k]:.5g}" if isinstance(r[k], float) else r[k])
                        for k in w.fieldnames})
    log.info("%s: %d csv + %s (%d metric rows, %.0fs)",
             group, len(metric_rows), os.path.basename(met_path),
             len(metric_rows), time.time() - t0)
    return metric_rows


def fmt(x):
    return "NaN" if x is None or not np.isfinite(x) else f"{x:.6g}"


def main(argv=None):
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--group", required=True, choices=sorted(GROUPS))
    ap.add_argument("--vars", default=",".join(PRODUCTS_EXTRACT),
                    help="products to extract (comma list)")
    ap.add_argument("--start", help="YYYY-MM-DD")
    ap.add_argument("--end", help="YYYY-MM-DD")
    ap.add_argument("--out", help="override output dir (staging/tests)")
    ap.add_argument("--locs", help="comma list of location names to extract "
                                   "(default: all in the group)")
    ap.add_argument("--min-valid-frac", type=float, default=0.25,
                    help="days with numobs/npix below this are left out of "
                         "the time series (values blanked; default 0.25)")
    ap.add_argument("--update", action="store_true",
                    help="incremental: only re-extract the last ~2 weeks "
                         "and merge over the existing CSVs (for nightly "
                         "cron); without it the full era is rebuilt")
    args = ap.parse_args(argv)
    start = date.fromisoformat(args.start) if args.start else None
    end = date.fromisoformat(args.end) if args.end else None
    if args.out:
        GROUPS[args.group]["out"] = args.out
    if args.locs:
        os.environ["TS_LOCS"] = args.locs
    extract_group(args.group, args.vars.split(","), start, end,
                  min_valid_frac=args.min_valid_frac, update=args.update)


if __name__ == "__main__":
    main()
