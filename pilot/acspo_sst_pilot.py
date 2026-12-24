#!/usr/bin/env python3
"""
acspo_sst_pilot.py - NOAA ACSPO VIIRS L2P night SST (NOAA-20, NOAA-21) vs our
MODIS-Aqua SST4 dailies (user 2026-12-24: pick a long-term SST product, Aqua
is ending; MUR leans on MODIS).

Per night (UTC date, granules with start hour 02-12 UTC = Gulf night, the
same rule as our SST4 dailies):
  - CMR (POCLOUD) lists the L2P granules over the GOM box; downloaded to the
    bay2 scratch disk (kept for re-runs);
  - pixels with quality_level 5 (ACSPO "clear", recommended) are averaged
    into grid cells: (a) our 1/96 deg GOM grid (lat/lon of the SST4 file),
    to compare with MODIS SST4; (b) a 1/144 deg (~750 m) grid for coverage;
  - SST is used as delivered (sea_surface_temperature) and with sses_bias
    removed (SST - sses_bias, ACSPO's recommended buoy-depth estimate).
Stats vs MODIS SST4 (matched 1/96 cells): n, median diff, robust SD
(1.4826*MAD), r; coverage (valid cells in the box) for MODIS, N20, N21,
N20+N21. A figure for one night: work/acspo_pilot/<date>.png.

Usage: /usr/bin/python3 pilot/acspo_sst_pilot.py [--dates 2025-01-15 ...]
"""
import argparse
import os
import sys

import numpy as np
import requests
from netCDF4 import Dataset

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "moda"))
import config as C  # noqa: E402

CMR = "https://cmr.earthdata.nasa.gov/search/granules.umm_json"
SAT = {"N20": "VIIRS_N20-STAR-L2P-v2.80", "N21": "N21-VIIRS-L2P-ACSPO-v2.80"}
SCR = f"{C.SCRATCH_ROOT}/acspo_pilot"
OUT = os.path.join(C.CODE_DIR, "work", "acspo_pilot")
W, S, E, N = C.BOX["west"], C.BOX["south"], C.BOX["east"], C.BOX["north"]
DATES = ["2025-01-15", "2025-03-12", "2025-04-20", "2025-05-18",
         "2025-07-10", "2025-08-14", "2025-10-16", "2025-12-04"]
sess = requests.Session()


def granules(short, day):
    r = sess.get(CMR, params={"short_name": short, "provider": "POCLOUD",
                              "bounding_box": f"{W},{S},{E},{N}",
                              "temporal": f"{day}T02:00:00Z,{day}T12:59:59Z",
                              "page_size": 100}, timeout=120)
    r.raise_for_status()
    out = []
    for it in r.json()["items"]:
        u = [x["URL"] for x in it["umm"].get("RelatedUrls", [])
             if x.get("Type") == "GET DATA" and x["URL"].startswith("https")
             and x["URL"].endswith(".nc")]
        if u:
            out.append(u[0])
    return out


def fetch(url):
    dest = f"{SCR}/l2p/{os.path.basename(url)}"
    if os.path.exists(dest):
        return dest
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with sess.get(url, stream=True, timeout=(30, 600)) as r:
        r.raise_for_status()
        with open(dest + ".part", "wb") as f:
            for c in r.iter_content(1 << 20):
                f.write(c)
    os.replace(dest + ".part", dest)
    return dest


def grid_edges(step):
    return np.arange(S, N + step / 2, step), np.arange(W, E + step / 2, step)


def accumulate(files, step, bias):
    """Mean of QL5 pixels per cell; returns (lat-ascending) 2-D array."""
    late, lone = grid_edges(step)
    ny, nx = len(late) - 1, len(lone) - 1
    s = np.zeros(ny * nx)
    n = np.zeros(ny * nx)
    for f in files:
        with Dataset(f) as d:
            lat, lon = d["lat"][:], d["lon"][:]
            m = (lat >= S) & (lat < N) & (lon >= W) & (lon < E)
            if not m.any():
                continue
            rows = np.where(m.any(1))[0]
            sl = slice(rows[0], rows[-1] + 1)
            lat, lon, m = lat[sl], lon[sl], m[sl]
            ql = np.ma.filled(d["quality_level"][0, sl], 0)
            sst = np.ma.filled(d["sea_surface_temperature"][0, sl].astype("f8"), np.nan)
            if bias:
                sst = sst - np.ma.filled(d["sses_bias"][0, sl].astype("f8"), np.nan)
            ok = m & (ql == 5) & np.isfinite(sst)
            iy = ((lat[ok] - S) / step).astype(int)
            ix = ((lon[ok] - W) / step).astype(int)
            k = np.clip(iy, 0, ny - 1) * nx + np.clip(ix, 0, nx - 1)
            s += np.bincount(k, sst[ok] - 273.15, ny * nx)
            n += np.bincount(k, None, ny * nx)
    with np.errstate(invalid="ignore"):
        return (s / n).reshape(ny, nx)


def modis(day):
    f = f"{C.SST4_PGS_DIR}/A{day.replace('-', '')}_GOM_SST4_1D.nc"
    with Dataset(f) as d:
        lat = d["lat"][:]
        v = np.ma.filled(d["sst4"][:].squeeze().astype("f8"), np.nan)
    return v[::-1] if lat[0] > lat[-1] else v     # to lat-ascending


def stats(a, b):
    ok = np.isfinite(a) & np.isfinite(b)
    if ok.sum() < 10:
        return dict(n=int(ok.sum()))
    d = a[ok] - b[ok]
    med = np.median(d)
    return dict(n=int(ok.sum()), med=med, rsd=1.4826 * np.median(abs(d - med)),
                r=np.corrcoef(a[ok], b[ok])[0, 1])


def fmt(st):
    if "med" not in st:
        return f"n={st['n']:>7}"
    return f"n={st['n']:>7} med={st['med']:+.2f} rsd={st['rsd']:.2f} r={st['r']:.3f}"


def figure(day, mo, g, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    panels = [("MODIS-Aqua SST4 (1 km)", mo), ("NOAA-20 ACSPO (750 m)", g.get("N20")),
              ("NOAA-21 ACSPO (750 m)", g.get("N21"))]
    fin = np.concatenate([p[np.isfinite(p)] for _, p in panels if p is not None])
    lo, hi = np.percentile(fin, [2, 98]) if fin.size else (20, 32)
    # top: whole box; bottom: West Florida Shelf zoom (pixel detail).
    # interpolation="nearest": 750-m cells have small gaps between pixels,
    # and the default antialiasing blanks them out when downsampled.
    zw, zs, ze, zn = -84.5, 25.0, -81.0, 28.5
    fig, ax = plt.subplots(2, 3, figsize=(18, 11), constrained_layout=True)
    for col, (t, p) in enumerate(panels):
        for row in (0, 1):
            a = ax[row, col]
            if p is None:
                a.set_axis_off()
                continue
            im = a.imshow(p, origin="lower", extent=[W, E, S, N], vmin=lo, vmax=hi,
                          cmap="turbo", interpolation="nearest", interpolation_stage="data")
            a.set_facecolor("0.85")
            a.set_title(f"{t}, night {day}" + (" - WFS zoom" if row else ""))
            if row:
                a.set_xlim(zw, ze)
                a.set_ylim(zs, zn)
            else:
                a.add_patch(plt.Rectangle((zw, zs), ze - zw, zn - zs, fill=False, ec="k", lw=1))
    fig.colorbar(im, ax=ax, shrink=0.8, label="SST (°C)")
    fig.savefig(path, dpi=110)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dates", nargs="+", default=DATES)
    ap.add_argument("--figure-date", default="2025-04-20")
    a = ap.parse_args()
    os.makedirs(OUT, exist_ok=True)
    rows = []
    for day in a.dates:
        mo = modis(day)
        files = {k: [fetch(u) for u in granules(sn, day)] for k, sn in SAT.items()}
        g96, g96b, g144 = {}, {}, {}
        for k, fl in files.items():
            if fl:
                g96[k] = accumulate(fl, 1 / 96, False)
                g96b[k] = accumulate(fl, 1 / 96, True)
                g144[k] = accumulate(fl, 1 / 144, False)
        if mo.shape != next(iter(g96.values())).shape:
            sys.exit(f"grid mismatch {mo.shape} vs {next(iter(g96.values())).shape}")
        both = np.nanmean(np.stack([g96[k] for k in g96]), 0) if g96 else None
        print(f"\n== {day}  granules " + ", ".join(f"{k}:{len(v)}" for k, v in files.items()))
        print(f"  coverage 1/96 cells: MODIS {np.isfinite(mo).sum():>7}  "
              + "  ".join(f"{k} {np.isfinite(v).sum():>7}" for k, v in g96.items())
              + (f"  N20+N21 {np.isfinite(both).sum():>7}" if both is not None else ""))
        print("  coverage ~750 m cells: " + "  ".join(f"{k} {np.isfinite(v).sum():>8}" for k, v in g144.items()))
        for k in g96:
            s1, s2 = stats(g96[k], mo), stats(g96b[k], mo)
            print(f"  {k} - MODIS   SST           {fmt(s1)}")
            print(f"  {k} - MODIS   SST-sses_bias {fmt(s2)}")
            rows.append((day, k, s1, s2, np.isfinite(mo).sum(), np.isfinite(g96[k]).sum()))
        if "N20" in g96 and "N21" in g96:
            print(f"  N20 - N21               {fmt(stats(g96['N20'], g96['N21']))}")
        if day == a.figure_date:
            figure(day, mo, g144, f"{OUT}/{day}.png")
            print(f"  figure: {OUT}/{day}.png")
    print("\n== all nights (median of nightly values)")
    for k in SAT:
        r = [x for x in rows if x[1] == k and "med" in x[2]]
        if r:
            print(f"  {k}: nights {len(r)}  med diff {np.median([x[2]['med'] for x in r]):+.2f} "
                  f"(bias-corr {np.median([x[3]['med'] for x in r]):+.2f})  rsd "
                  f"{np.median([x[2]['rsd'] for x in r]):.2f}  r {np.median([x[2]['r'] for x in r]):.3f}  "
                  f"coverage vs MODIS x{np.median([x[5] / max(x[4], 1) for x in r]):.2f}")


if __name__ == "__main__":
    main()
