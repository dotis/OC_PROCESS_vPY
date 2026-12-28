#!/usr/bin/env python3
"""
compare_pace_nasa.py - spot-check of our PACE OCI dailies (make_daily_pace.py,
florida) against NASA's PACE daily L3m (PACE_OCI.<date>.L3m.DAY.<AOP|BGC|IOP>
.V3_2.4km.nc), user 2026-12-28.

Our 1/96 deg cells are averaged into NASA's 1/24 deg (4 km) cells: the grids
are aligned, 4x4 of ours per NASA cell (our row 0 = NASA row 1416, col 0 =
NASA col 2184). chlor_a is averaged in log space, everything else linearly.
Masks differ: ours = MODIS scheme (LAND,CLDICE,HIGLINT; nflh with NASA's FLH
mask); NASA's L3 = 16 flags (incl. STRAYLIGHT, HISATZEN, HISOLZEN, warnings).
So stats are given for all cells and for cells whose 4x4 block is entirely
STRAYLIGHT_MASK 0 (clean).
Stats per band: matched cells, median ratio ours/NASA (log for chlor_a),
r, coverage ours/NASA.

Usage: /usr/bin/python3 pilot/compare_pace_nasa.py [--dates ...] [--keep]
"""
import argparse
import os
import shutil
import sys

import numpy as np
import requests
from netCDF4 import Dataset

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "moda"))
import config as C  # noqa: E402

URL = "https://obdaac-tea.earthdatacloud.nasa.gov/ob-cumulus-prod-public/"
CACHE = f"{C.SCRATCH_ROOT}/pace_nasa_check"
DATES = ["2024-06-20", "2024-10-05", "2025-01-15", "2025-04-20",
         "2025-07-12", "2025-10-16", "2026-03-10", "2026-09-22"]
R0, C0, NY, NX = 1416, 2184, 168, 228          # NASA rows/cols of the florida box
RRS_WL = [413, 442, 490, 555, 665, 678]
BANDS = {"BGC": ["chlor_a", "carbon_phyto", "poc", "pic"],
         "IOP": ["aph_442", "adg_442", "bbp_442", "bbp_s"],
         "AOP": ["avw", "nflh"] + [f"Rrs_{w}" for w in RRS_WL]}
GEO = {"chlor_a"}
sess = requests.Session()


def nasa_file(day, suite):
    name = f"PACE_OCI.{day.replace('-', '')}.L3m.DAY.{suite}.V3_2.4km.nc"
    path = f"{CACHE}/{name}"
    if not os.path.exists(path):
        os.makedirs(CACHE, exist_ok=True)
        with sess.get(URL + name, stream=True, timeout=(30, 900)) as r:
            r.raise_for_status()
            with open(path + ".part", "wb") as f:
                for c in r.iter_content(1 << 22):
                    f.write(c)
        os.replace(path + ".part", path)
    return path


def wl_index(wl, w):
    return int(np.argmin(abs(np.asarray(wl) - w)))


def read_nasa(path, band):
    with Dataset(path) as d:
        assert abs(d["lat"][R0] - (31 - 1 / 48)) < 1e-4 and abs(d["lon"][C0] - (-89 + 1 / 48)) < 1e-4
        if band.startswith("Rrs_"):
            i = wl_index(d["wavelength"][:], int(band[4:]))
            v = d["Rrs"][R0:R0 + NY, C0:C0 + NX, i]
        else:
            v = d[band][R0:R0 + NY, C0:C0 + NX]
        return np.ma.filled(v.astype("f8"), np.nan)


def read_ours(path, band):
    with Dataset(path) as d:
        if band.startswith("Rrs_"):
            i = wl_index(d["wavelength"][:], int(band[4:]))
            v = d["Rrs"][i]
        else:
            v = d[band][:]
        stray = np.ma.filled(d["STRAYLIGHT_MASK"][:], -1)
        return np.ma.filled(v.astype("f8"), np.nan), stray


def blocks(v, geo):
    """Mean of valid 1/96 values per 4x4 block -> (NY, NX)."""
    b = v.reshape(NY, 4, NX, 4)
    ok = np.isfinite(b) & ((b > 0) if geo else True)
    x = np.where(ok, np.log10(np.where(ok, b, 1)) if geo else b, 0)
    with np.errstate(invalid="ignore"):
        m = x.sum((1, 3)) / ok.sum((1, 3))
    return 10 ** m if geo else m


def stats(a, ref, band):
    both = np.isfinite(a) & np.isfinite(ref)
    out = dict(n=int(both.sum()), cov=np.isfinite(a).sum() / max(np.isfinite(ref).sum(), 1))
    if both.sum() < 50:
        return out
    x, y = a[both], ref[both]
    if band in GEO:
        ok = (x > 0) & (y > 0)
        d = np.log10(x[ok]) - np.log10(y[ok])
        out.update(ratio=10 ** np.median(d), r=np.corrcoef(np.log10(x[ok]), np.log10(y[ok]))[0, 1])
    else:
        ok = np.abs(y) > 0
        out.update(ratio=np.median(x[ok] / y[ok]), r=np.corrcoef(x, y)[0, 1],
                   diff=np.median(x - y))
    return out


def fmt(s):
    if "ratio" not in s:
        return f"n={s['n']:>6} cov={s['cov']:.2f}"
    return f"n={s['n']:>6} ratio={s['ratio']:.3f} r={s['r']:.3f} cov={s['cov']:.2f}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dates", nargs="+", default=DATES)
    ap.add_argument("--keep", action="store_true", help="keep the NASA files")
    a = ap.parse_args()
    allst = {}
    for day in a.dates:
        ymd = day.replace("-", "")
        print(f"\n== {day}")
        for suite, bands in BANDS.items():
            ours_path = f"{C.PACE_MASTER}/OC_{suite}/P{ymd}_FLORIDA_OC_{suite}_1D.nc"
            if not os.path.exists(ours_path):
                print(f"  {suite}: no daily file of ours")
                continue
            try:
                npath = nasa_file(day, suite)
            except requests.RequestException as e:
                print(f"  {suite}: NASA file not available ({e})")
                continue
            for band in bands:
                o, stray = read_ours(ours_path, band)
                ob = blocks(o, band in GEO)
                clean = (stray.reshape(NY, 4, NX, 4) <= 0).all((1, 3)) & np.isfinite(ob)
                n = read_nasa(npath, band)
                s_all, s_cl = stats(ob, n, band), stats(np.where(clean, ob, np.nan), n, band)
                allst.setdefault(band, []).append((s_all, s_cl))
                print(f"  {band:<13} all: {fmt(s_all)}   clean: {fmt(s_cl)}")
    print("\n== median over days (ratio ours/NASA, r, coverage ours/NASA)")
    for band, v in allst.items():
        def med(i, k):
            x = [s[i][k] for s in v if k in s[i]]
            return np.median(x) if x else np.nan
        print(f"  {band:<13} days {len(v)}  all: ratio {med(0, 'ratio'):.3f} r {med(0, 'r'):.3f} "
              f"cov {med(0, 'cov'):.2f}   clean: ratio {med(1, 'ratio'):.3f} r {med(1, 'r'):.3f}")
    if not a.keep:
        shutil.rmtree(CACHE, ignore_errors=True)


if __name__ == "__main__":
    main()
