#!/usr/bin/env python3
"""
nflh_flag_test.py - why is our nflh higher than NASA's? (2026-12-19)

For each day of a NASA 8-day window, the MODIS-Aqua flh pass of
make_daily_l3.py (same L2 inputs, l2bin area_weighting=3, l3mapgen) is run
twice:
  ours  flaguse = config.FLAGUSE (LAND,CLDICE,HIGLINT)
  nasa  flaguse = the 19 flags of NASA's L3m FLH product (l2_flag_names)
nflh is read WITHOUT the valid_min cut (negatives kept). Per pixel the 8-day
arithmetic mean of the daily values is built for:
  ours        - our flags
  ours_sl2    - our flags, STRAYLIGHT_MASK level 2 cells excluded (as the
                production composites, but with negatives kept)
  nasa_flags  - NASA's flags
and each is averaged to NASA's 4-km cells and compared with the NASA 8D L3m
nflh (pilot/compare_composites.py helpers).

Usage:
  /usr/bin/python3 pilot/nflh_flag_test.py --windows 2010-08-05 2018-01-01 2024-06-09 --workers 8
Output: /mnt/bay3/gom/PILOT_moda_v2/nflh_flag_test/ (stats.csv, per-day l3m)
"""
import argparse
import concurrent.futures as cf
import csv
import datetime as dt
import os
import shutil
import sys

import numpy as np
from netCDF4 import Dataset

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "..", "moda"), HERE]
import config as C  # noqa: E402
import make_daily_l3 as D  # noqa: E402

OUT = "/mnt/bay3/gom/PILOT_moda_v2/nflh_flag_test"
NASA_FLAGS = ("ATMFAIL,LAND,HILT,HISATZEN,STRAYLIGHT,CLDICE,COCCOLITH,LOWLW,"
              "CHLWARN,CHLFAIL,NAVWARN,MAXAERITER,ATMWARN,HISOLZEN,NAVFAIL,"
              "FILTER,HIGLINT,PRODWARN,MODGLINT")
ARMS = {"ours": C.FLAGUSE, "nasa_flags": NASA_FLAGS}


def read_nflh_raw(path):
    """nflh as float with negatives kept (no valid_min/valid_max masking)."""
    with Dataset(path) as ds:
        v = ds["nflh"]
        v.set_auto_maskandscale(False)
        raw = v[:].astype("f8")
        fill = getattr(v, "_FillValue", None)
        bad = ~np.isfinite(raw) | ((raw == fill) if fill is not None else False)
        val = raw * getattr(v, "scale_factor", 1.0) + getattr(v, "add_offset", 0.0)
        val[bad] = np.nan
        return val


def run_day(ymd):
    """Both flh passes for one day -> {arm: l3m path or None}."""
    D.configure("moda")
    os.makedirs(f"{OUT}/days", exist_ok=True)
    res = {}
    inputs, _ = D.check_inputs(D.day_inputs(ymd))
    if not inputs:
        return ymd, res
    work = f"{C.SCRATCH_ROOT}/nflhtest_{ymd}_{os.getpid()}"
    C.safe_rmtree(work)
    os.makedirs(work)
    try:
        flist = f"{work}/flist.txt"
        with open(flist, "w") as f:
            f.write("\n".join(inputs) + "\n")
        for arm, flags in ARMS.items():
            dst = f"{OUT}/days/{ymd}_{arm}_l3m.nc"
            if not os.path.exists(dst):
                try:
                    l3m = D.bin_and_map(flist, work, f"flh_{arm}", flags, ["nflh"])
                    shutil.copyfile(l3m, dst + ".part")
                    os.replace(dst + ".part", dst)
                except D.EmptyDay:
                    dst = None
            res[arm] = dst
    finally:
        C.safe_rmtree(work)
    return ymd, res


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--windows", nargs="+", required=True, help="dates inside NASA 8-day windows")
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args()
    C.use_clim_sensor("moda")
    import make_composite as MC
    import compare_composites as CC
    os.makedirs(OUT, exist_ok=True)

    wins = []
    for d in args.windows:
        (w0, w1, _, _), = MC.windows("8D", dt.date.fromisoformat(d), dt.date.fromisoformat(d))
        wins.append((w0, w1, [w0 + dt.timedelta(k) for k in range((w1 - w0).days + 1)]))
    days = sorted({d.strftime("%Y%m%d") for _, _, ds in wins for d in ds})
    done = {}
    with cf.ProcessPoolExecutor(args.workers) as ex:
        for ymd, res in ex.map(run_day, days):
            done[ymd] = res
            print(ymd, {k: bool(v) for k, v in res.items()}, flush=True)

    rows = []
    for w0, w1, wdays in wins:
        sums = {}
        lat = lon = None
        for d in wdays:
            ymd = d.strftime("%Y%m%d")
            prod = MC.daily_path(d)
            sl = None
            if os.path.exists(prod):
                with Dataset(prod) as ds:
                    sl = np.asarray(ds["STRAYLIGHT_MASK"][:])
                    lat = np.asarray(ds["lat"][:], "f8")
                    lon = np.asarray(ds["lon"][:], "f8")
            for arm in ARMS:
                p = done.get(ymd, {}).get(arm)
                if not p:
                    continue
                v = read_nflh_raw(p)
                variants = {arm: v}
                if arm == "ours" and sl is not None:
                    v2 = v.copy()
                    v2[sl == 2] = np.nan
                    variants["ours_sl2"] = v2
                for name, x in variants.items():
                    s, n = sums.setdefault(name, (np.zeros_like(x), np.zeros_like(x)))
                    ok = np.isfinite(x)
                    s[ok] += x[ok]
                    n[ok] += 1
        ref = CC.fetch_nasa("moda", "nflh", w0, w1, "8D")
        a4, iy, ix = CC.read_nasa(ref, "nflh", lat, lon)
        for name, (s, n) in sums.items():
            with np.errstate(invalid="ignore"):
                mean = np.where(n > 0, s / n, np.nan)
            st = CC.stats(CC.to_cells(mean, iy, ix, a4.shape, False), a4, "nflh")
            row = dict(window=f"{w0}_{w1}", arm=name, **st)
            rows.append(row)
            print(f"{w0}  {name:11} median diff {100 * st['median_rel_diff']:+6.1f}%  "
                  f"r {st['r']:.3f}  coverage {st['coverage']}  "
                  f"median ours {st['median_ours']:.4f} NASA {st['median_ref']:.4f}", flush=True)
    keys = []
    for r in rows:
        keys += [k for k in r if k not in keys]
    with open(f"{OUT}/stats.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, keys)
        w.writeheader()
        w.writerows(rows)
    print("->", OUT)


if __name__ == "__main__":
    main()
