#!/usr/bin/env python3
"""continuity_2021.py - Is there a step at the mid-2021 switch from R2022.0 to
R2022.0.3 L2? Daily median of clean pixels (STRAYLIGHT_MASK==0) in a deep,
oligotrophic central-Gulf box, averaged by month, 2015-2025. Read-only.
Output: /mnt/bay3/gom/PILOT_moda_v2/continuity/"""
import glob, os, sys, csv
import numpy as np
from multiprocessing import Pool
from netCDF4 import Dataset
import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
D = "/mnt/bay3/gom/L3_1D_moda_v2/OC"; OUT = "/mnt/bay3/gom/PILOT_moda_v2/continuity"
BOX = (-92.0, -86.0, 23.0, 26.0)          # lon0, lon1, lat0, lat1 (deep water)
BANDS = ["chlor_a", "Kd_490", "Rrs_667", "nflh", "ABI", "par"]
def one(f):
    with Dataset(f) as ds:
        lat, lon = ds["lat"][:], ds["lon"][:]
        iy = np.flatnonzero((lat >= BOX[2]) & (lat <= BOX[3]))
        ix = np.flatnonzero((lon >= BOX[0]) & (lon <= BOX[1]))
        sl = (slice(iy[0], iy[-1] + 1), slice(ix[0], ix[-1] + 1))
        m = ds["STRAYLIGHT_MASK"][sl].filled(-1) == 0
        out = {"date": os.path.basename(f)[1:9], "n": int(m.sum())}
        for b in BANDS:
            a = ds[b][sl].astype("f8").filled(np.nan)
            v = a[m & np.isfinite(a)]
            out[b] = float(np.median(v)) if v.size >= 500 else np.nan
    return out
files = sorted(f for y in range(2015, 2026) for f in glob.glob(f"{D}/A{y}*_GOM_OC_1D.nc"))
with Pool(12) as p: rows = p.map(one, files, chunksize=8)
with open(f"{OUT}/daily_box_medians.csv", "w", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
years = range(2015, 2026)
fig, axs = plt.subplots(len(BANDS), 1, figsize=(11, 2.6 * len(BANDS)), constrained_layout=True)
print("band  month-mean ratio: (mid-2021..2025) / (2015..2020), by month")
for ax, b in zip(axs, BANDS):
    tab = np.full((len(years), 12), np.nan)
    for yi, y in enumerate(years):
        for mo in range(12):
            v = [r[b] for r in rows if r["date"][:4] == str(y) and int(r["date"][4:6]) == mo + 1]
            v = np.array(v, float); v = v[np.isfinite(v)]
            if v.size >= 5: tab[yi, mo] = np.median(v)
    for yi, y in enumerate(years):
        post = y > 2021
        ax.plot(range(1, 13), tab[yi], "-o", ms=3, lw=1.6 if post else 0.8,
                color=plt.cm.autumn((y - 2021) / 5) if y >= 2021 else "0.6",
                label=str(y) if y >= 2021 or y == 2015 else None)
    ax.set_title(f"{b}: monthly median of daily box medians (grey 2015-2020)", fontsize=9)
    pre = np.nanmean(tab[:6], 0); post = np.nanmean(tab[7:], 0)   # 2015-20 vs 2022-25
    ratio = post / pre
    print(f"{b:8s}", " ".join(f"{x:5.2f}" for x in ratio), f" mean {np.nanmean(ratio):.3f}")
    # where do 2022-25 months fall within the 2015-2020 spread?
axs[0].legend(ncol=7, fontsize=7)
fig.savefig(f"{OUT}/continuity_2015_2025.png", dpi=75)
print("written", OUT)
