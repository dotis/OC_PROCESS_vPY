#!/usr/bin/env python3
"""
compare_legacy_sst4.py - Spot test: new night SST dailies vs legacy (--sensor
moda_sst4 default, or vsnpp_sstn: VIIRS SSTN vs L3_1D_VSNPP/SSTN and NASA NSST).
MODIS: new night SST4 dailies vs legacy
(MATLAB/SNAP) L3_1D_MODA/SST4 dailies, plus NASA's own daily L3m SST4 (4 km)
as an independent reference.

New:     /mnt/bay3/gom/L3_1D_moda_v2/SST4/A<ymd>_GOM_SST4_1D.nc
         l2bin night=1, qual_sst4 <= 1, area_weighting=2, 1/96 deg grid
Legacy:  /srv/pgs/rois2/gom/L3_1D_MODA/SST4/A<ymd>_GOM_SST4_1D.nc
         SNAP mosaic, nearest neighbour, qual_sst4 < 2, ~1.01 km grid
NASA:    AQUA_MODIS.<ymd>.L3m.DAY.SST4.sst4.4km.nc (global, quality <= 1?
         see its attributes; used only as a bias check)

Legacy and NASA values are put on the new grid by nearest cell. Per date:
coverage (cells valid in each), and over cells valid in both: mean, median
and robust spread of new - legacy, RMSD, r, share within 0.5 C. Also which
granules each file used (legacy keeps NRT; new uses finals where available).

Output: /mnt/bay3/gom/PILOT_moda_v2/legacy_compare_sst4/<run>/
  stats.csv, summary.txt, A<ymd>.png

Usage:
  /usr/bin/python3 pilot/compare_legacy_sst4.py --random 20 --seed 1 --name spot_sst4_20261215
  /usr/bin/python3 pilot/compare_legacy_sst4.py --dates 2026-06-15 2025-08-01
"""
import argparse
import csv
import datetime as dt
import glob
import os
import random
import sys

import numpy as np
import requests
from netCDF4 import Dataset

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from compare_legacy import nearest_index  # noqa: E402

# Per sensor (--sensor): new/legacy folders, file letter + tag, variables, NASA L3m.
PROFILES = {
    "moda_sst4": dict(new_dir="/mnt/bay3/gom/L3_1D_moda_v2/SST4",
                      legacy_dir="/srv/pgs/rois2/gom/L3_1D_MODA/SST4",
                      out_root="/mnt/bay3/gom/PILOT_moda_v2/legacy_compare_sst4",
                      letter="A", tag="SST4", var="sst4", legacy_var="sst4",
                      nasa=[("MODISA_L3m_SST4", "AQUA_MODIS.{ymd}.L3m.DAY.SST4.sst4.4km.nc", "sst4"),
                            ("MODISA_L3m_SST4_NRT", "AQUA_MODIS.{ymd}.L3m.DAY.SST4.sst4.4km.NRT.nc", "sst4")],
                      title="MODIS-Aqua night SST4"),
    "vsnpp_sstn": dict(new_dir="/mnt/bay3/gom/L3_1D_snpp_v2/SSTN",
                       legacy_dir="/srv/pgs/rois2/gom/L3_1D_VSNPP/SSTN",
                       out_root="/mnt/bay3/gom/PILOT_moda_v2/legacy_compare_vsnpp_sstn",
                       letter="V", tag="SSTN", var="sst", legacy_var="sstn",
                       nasa=[("VIIRSN_L3m_NSST", "SNPP_VIIRS.{ymd}.L3m.DAY.NSST.sst.4km.nc", "sst"),
                             ("VIIRSN_L3m_NSST_NRT", "SNPP_VIIRS.{ymd}.L3m.DAY.NSST.sst.4km.NRT.nc", "sst")],
                       title="VIIRS-SNPP night SST (11 um)"),
}
P = PROFILES["moda_sst4"]
NEW_DIR, LEGACY_DIR, OUT_ROOT = P["new_dir"], P["legacy_dir"], P["out_root"]
NASA_CACHE = f"{OUT_ROOT}/nasa_l3m"


def use(sensor):
    global P, NEW_DIR, LEGACY_DIR, OUT_ROOT, NASA_CACHE
    P = PROFILES[sensor]
    NEW_DIR, LEGACY_DIR, OUT_ROOT = P["new_dir"], P["legacy_dir"], P["out_root"]
    NASA_CACHE = f"{OUT_ROOT}/nasa_l3m"


def fname(ymd):
    return f"{P['letter']}{ymd}_GOM_{P['tag']}_1D.nc"
CMR = "https://cmr.earthdata.nasa.gov/search/granules.umm_json"


# ---------------------------------------------------------------- readers
def read_new(ymd):
    with Dataset(f"{NEW_DIR}/{fname(ymd)}") as ds:
        return (np.ma.filled(ds[P["var"]][:].astype("f8"), np.nan),
                np.asarray(ds["lat"][:], "f8"), np.asarray(ds["lon"][:], "f8"),
                ds.getncattr("input_granules").split("\n"))


def regrid(a, alat, alon, lat, lon):
    iy, oky = nearest_index(alat, lat)
    ix, okx = nearest_index(alon, lon)
    g = a[np.ix_(iy, ix)]
    g[~np.outer(oky, okx)] = np.nan
    return g


def legacy_sources(ds):
    src = []

    def walk(g):
        for k in g.ncattrs():
            v = str(g.getncattr(k))
            if k.startswith("sourceProducts") and v.startswith("file:"):
                src.append(os.path.basename(v))
        for sub in g.groups.values():
            walk(sub)
    walk(ds)
    return src


def read_legacy(ymd, lat, lon):
    path = f"{LEGACY_DIR}/{fname(ymd)}"
    if not os.path.exists(path):
        return None, []
    with Dataset(path) as ds:
        a = np.ma.filled(ds[P["legacy_var"]][:].astype("f8"), np.nan)
        a[a == 0.0] = np.nan
        llat = np.asarray(ds["lat"][:, 0], "f8")
        llon = np.asarray(ds["lon"][0, :], "f8")
        src = legacy_sources(ds)
    return regrid(a, llat, llon, lat, lon), src


def fetch_nasa(ymd):
    """NASA daily L3m SST4 4 km (final collection, else NRT); cached."""
    os.makedirs(NASA_CACHE, exist_ok=True)
    for sn, pat, _ in P["nasa"]:
        name = pat.format(ymd=ymd)
        path = f"{NASA_CACHE}/{name}"
        if os.path.exists(path):
            return path
        try:
            d = f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:]}"
            r = requests.get(CMR, params=dict(short_name=sn, page_size=50,
                                              temporal=f"{d}T00:00:00Z,{d}T23:59:59Z"),
                             timeout=60)
            urls = [u["URL"] for it in r.json()["items"]
                    for u in it["umm"].get("RelatedUrls", [])
                    if u.get("Type") == "GET DATA" and u["URL"].endswith(name)]
            if not urls:
                continue
            with requests.get(urls[0], stream=True, timeout=(30, 300)) as resp:
                resp.raise_for_status()
                with open(path + ".part", "wb") as fh:
                    for c in resp.iter_content(1 << 20):
                        fh.write(c)
            os.replace(path + ".part", path)
            return path
        except (requests.RequestException, ValueError, KeyError):
            continue
    return None


def read_nasa(path, lat, lon):
    with Dataset(path) as ds:
        nlat = np.asarray(ds["lat"][:], "f8")
        nlon = np.asarray(ds["lon"][:], "f8")
        y = np.where((nlat >= lat.min() - 0.1) & (nlat <= lat.max() + 0.1))[0]
        x = np.where((nlon >= lon.min() - 0.1) & (nlon <= lon.max() + 0.1))[0]
        a = np.ma.filled(ds[P["nasa"][0][2]][y.min():y.max() + 1, x.min():x.max() + 1].astype("f8"), np.nan)
    return regrid(a, nlat[y.min():y.max() + 1], nlon[x.min():x.max() + 1], lat, lon)


# ---------------------------------------------------------------- stats
def stats(new, ref, tag):
    both = np.isfinite(new) & np.isfinite(ref)
    out = {f"{tag}_n_ref": int(np.isfinite(ref).sum()), f"{tag}_n_both": int(both.sum())}
    if both.sum() < 100:
        return out
    d = new[both] - ref[both]
    med = np.median(d)
    out.update({
        f"{tag}_mean_diff": round(float(d.mean()), 3),
        f"{tag}_median_diff": round(float(med), 3),
        f"{tag}_robust_sd": round(float(1.4826 * np.median(np.abs(d - med))), 3),
        f"{tag}_rmsd": round(float(np.sqrt((d ** 2).mean())), 3),
        f"{tag}_r": round(float(np.corrcoef(new[both], ref[both])[0, 1]), 4),
        f"{tag}_pct_within_0.5C": round(100.0 * float((np.abs(d) <= 0.5).mean()), 1),
        f"{tag}_pct_over_2C": round(100.0 * float((np.abs(d) > 2.0).mean()), 2),
    })
    return out


def plot_day(ymd, new, leg, lat, lon, row, path):
    ext = [lon.min(), lon.max(), lat.min(), lat.max()]
    v = np.concatenate([new[np.isfinite(new)], leg[np.isfinite(leg)]])
    lo, hi = (np.percentile(v, [1, 99]) if v.size else (15, 32))
    fig, ax = plt.subplots(2, 2, figsize=(13, 9))
    for a, img, t in ((ax[0, 0], new, f"new (n={row['n_new']})"),
                      (ax[0, 1], leg, f"legacy (n={row['legacy_n_ref']})")):
        im = a.imshow(img, extent=ext, origin="upper" if lat[0] > lat[-1] else "lower",
                      cmap="turbo", vmin=lo, vmax=hi, interpolation="nearest")
        a.set_title(t)
        plt.colorbar(im, ax=a, label="SST (C)")
    im = ax[1, 0].imshow(new - leg, extent=ext, origin="upper" if lat[0] > lat[-1] else "lower",
                         cmap="RdBu_r", vmin=-1.5, vmax=1.5, interpolation="nearest")
    ax[1, 0].set_title("new - legacy")
    plt.colorbar(im, ax=ax[1, 0], label="C")
    both = np.isfinite(new) & np.isfinite(leg)
    if both.sum():
        ax[1, 1].hexbin(leg[both], new[both], gridsize=80, bins="log", cmap="viridis")
        ax[1, 1].plot([lo, hi], [lo, hi], "r-", lw=0.8)
    ax[1, 1].set_xlabel("legacy (C)")
    ax[1, 1].set_ylabel("new (C)")
    ax[1, 1].set_title(f"median diff {row.get('legacy_median_diff')}  r {row.get('legacy_r')}")
    fig.suptitle(f"{P['title']} {ymd}")
    fig.tight_layout()
    fig.savefig(path, dpi=80)
    plt.close(fig)


# ---------------------------------------------------------------- main
def available():
    g = f"{P['letter']}*_GOM_{P['tag']}_1D.nc"
    new = {os.path.basename(f)[1:9] for f in glob.glob(f"{NEW_DIR}/{g}")}
    old = {os.path.basename(f)[1:9] for f in glob.glob(f"{LEGACY_DIR}/{g}")}
    return sorted(new & old)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sensor", default="moda_sst4", choices=sorted(PROFILES))
    ap.add_argument("--dates", nargs="+")
    ap.add_argument("--random", type=int)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--name")
    ap.add_argument("--no-nasa", action="store_true")
    args = ap.parse_args()
    use(args.sensor)

    if args.dates:
        days = [d.replace("-", "") for d in args.dates]
    else:
        pool = available()
        random.seed(args.seed)
        days = sorted(random.sample(pool, min(args.random or 20, len(pool))))
    out = f"{OUT_ROOT}/{args.name or dt.datetime.utcnow().strftime('spot_%Y%m%d_%H%M')}"
    os.makedirs(out, exist_ok=True)
    rows = []
    for ymd in days:
        new, lat, lon, new_in = read_new(ymd)
        leg, leg_in = read_legacy(ymd, lat, lon)
        if leg is None:
            print(ymd, "no legacy file")
            continue
        key = lambda n: n.split(".L2.")[0]
        row = dict(date=ymd, n_new=int(np.isfinite(new).sum()),
                   new_granules=len(new_in), legacy_granules=len(leg_in),
                   legacy_nrt=sum(".NRT." in n for n in leg_in),
                   new_nrt=sum(".NRT." in n for n in new_in),
                   granules_only_legacy=len({key(n) for n in leg_in} - {key(n) for n in new_in}),
                   granules_only_new=len({key(n) for n in new_in} - {key(n) for n in leg_in}))
        row.update(stats(new, leg, "legacy"))
        if not args.no_nasa:
            p = fetch_nasa(ymd)
            if p:
                nasa = read_nasa(p, lat, lon)
                row.update(stats(new, nasa, "nasa"))
                row.update({k.replace("nasa_", "legacy_vs_nasa_"): v
                            for k, v in stats(leg, nasa, "nasa").items()
                            if k.endswith(("median_diff", "rmsd"))})
        plot_day(ymd, new, leg, lat, lon, row, f"{out}/{P['letter']}{ymd}.png")
        rows.append(row)
        print(ymd, {k: row[k] for k in ("n_new", "legacy_n_ref", "legacy_median_diff",
                                        "legacy_rmsd", "legacy_r", "nasa_median_diff")
                    if k in row})
    keys = sorted({k for r in rows for k in r}, key=lambda k: (k != "date", k))
    with open(f"{out}/stats.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, keys)
        w.writeheader()
        w.writerows(rows)
    with open(f"{out}/summary.txt", "w") as fh:
        fh.write(f"dates: {len(rows)}  run: {dt.datetime.utcnow():%Y-%m-%d %H:%M} UTC\n")
        for k in ("legacy_median_diff", "legacy_robust_sd", "legacy_rmsd", "legacy_r",
                  "legacy_pct_within_0.5C", "nasa_median_diff", "nasa_rmsd",
                  "legacy_vs_nasa_median_diff", "legacy_vs_nasa_rmsd"):
            v = [r[k] for r in rows if k in r]
            if v:
                fh.write(f"{k:30s} median {np.median(v):8.3f}  min {min(v):8.3f}  max {max(v):8.3f}\n")
        cov = [r["n_new"] / r["legacy_n_ref"] for r in rows if r.get("legacy_n_ref")]
        if cov:
            fh.write(f"{'coverage new/legacy':30s} median {np.median(cov):8.3f}  "
                     f"min {min(cov):8.3f}  max {max(cov):8.3f}\n")
    print(open(f"{out}/summary.txt").read())
    print("output:", out)


if __name__ == "__main__":
    main()
