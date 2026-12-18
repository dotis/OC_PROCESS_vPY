#!/usr/bin/env python3
"""
compare_composites.py - Spot-check the new composites (moda/make_composite.py)
against NASA OB.DAAC 8-day and monthly L3m (4 km; production files) and the legacy IMaRS 7-day files.

NASA    <SENSOR>.<start>_<end>.L3m.<8D|MO>.<SUITE>.<band>.4km.nc (CMR + ~/.netrc;
        cached). Same windows as ours (fixed DOY 8-day periods, calendar months).
        The production composites (SSD working copy) are read. Our 1-km
        composite is aggregated to NASA's 4-km cells (each 4-km cell = 4x4 of
        our 1/96-deg cells; geometric mean for chlor_a/Kd_490, arithmetic
        otherwise, over the valid 1-km values).
        Expected differences: NASA bins all L2 pixels of the 8 days with
        l2bin/l3bin (days with more observations weigh more, no straylight
        exclusion beyond NASA's flags), we average daily values.
legacy  MEAN_7D_<MODA|VSNPP>/<OC|SSTN>/<S>_<start>_<end>_7D_GOM_<TAG>.nc:
        per-pixel MEDIAN of the legacy dailies (log-median for chlor_a), legacy
        straylight flag removed, ~1.01 km grid (nearest cell onto ours). Our
        composite is built for the same start-end window (--window), so the
        days match; method differences remain (median vs mean, legacy vs new
        dailies).

Stats per band (cells valid in both):
  geometric bands: d = log10(ours) - log10(ref): median, robust SD (1.4826
  MAD), share within +-0.1 (about +-26%), r of log10 values.
  others: median relative difference (ours/ref - 1, where ref > 0) and r.
  SST: median and robust SD of ours - ref (C).
  coverage = valid cells ours / valid cells ref.

Usage:
  /usr/bin/python3 pilot/compare_composites.py --sensor moda --nasa 2003-01-17 2008-07-11 ...
  /usr/bin/python3 pilot/compare_composites.py --sensor moda --period MO --nasa 2003-01-15 ... --name prod_mo
  /usr/bin/python3 pilot/compare_composites.py --sensor moda --legacy 2024-06-03 ...   # start dates of legacy weeks
Output: CSV + PNGs under /mnt/bay3/gom/PILOT_moda_v2/composite_compare/<sensor>/
"""
import argparse
import csv
import datetime as dt
import glob
import os
import sys

import numpy as np
import requests
from netCDF4 import Dataset

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "moda"))
sys.path.insert(0, HERE)
import config as C  # noqa: E402
import make_composite as MC  # noqa: E402
from compare_legacy import nearest_index  # noqa: E402

CMR = "https://cmr.earthdata.nasa.gov/search/granules.umm_json"
ROOT = "/mnt/bay3/gom/PILOT_moda_v2/composite_compare"
PGS = "/srv/pgs/rois2/gom"

# band -> (NASA short name, suite, NASA var); legacy dir, prefix, tag, bands
PROFILES = {
    "moda": dict(nasa_sensor="AQUA_MODIS",
                 nasa={"chlor_a": ("MODISA_L3m_CHL", "CHL", "chlor_a"),
                       "Kd_490": ("MODISA_L3m_KD", "KD", "Kd_490"),
                       "Rrs_667": ("MODISA_L3m_RRS", "RRS", "Rrs_667"),
                       "nflh": ("MODISA_L3m_FLH", "FLH", "nflh"),
                       "par": ("MODISA_L3m_PAR", "PAR", "par")},
                 legacy=(f"{PGS}/MEAN_7D_MODA/OC", "MODA", "OC",
                         {"chlor_a": "chlor_a_median", "Kd_490": "Kd_490_median",
                          "Rrs_667": "Rrs_667_median", "ABI": "ABI_median"})),
    "vsnpp": dict(nasa_sensor="SNPP_VIIRS",
                  nasa={"chlor_a": ("VIIRSN_L3m_CHL", "CHL", "chlor_a"),
                        "Kd_490": ("VIIRSN_L3m_KD", "KD", "Kd_490"),
                        "Rrs_671": ("VIIRSN_L3m_RRS", "RRS", "Rrs_671"),
                        "par": ("VIIRSN_L3m_PAR", "PAR", "par")},
                  legacy=(f"{PGS}/MEAN_7D_VSNPP/OC", "VSNPP", "OC",
                          {"chlor_a": "chlor_a_median", "Kd_490": "Kd_490_median",
                           "Rrs_671": "Rrs_671_median"})),
    "moda_sst4": dict(nasa_sensor="AQUA_MODIS",
                      nasa={"sst4": ("MODISA_L3m_SST4", "SST4", "sst4")},
                      legacy=None),                 # no legacy 7-day SST4
    "vsnpp_sstn": dict(nasa_sensor="SNPP_VIIRS",
                       nasa={"sst": ("VIIRSN_L3m_NSST", "NSST", "sst")},
                       legacy=(f"{PGS}/MEAN_7D_VSNPP/SSTN", "VSNPP", "SSTN",
                               {"sst": "sstn_median"})),
}


# ---------------------------------------------------------------- ours
def read_ours(path):
    with Dataset(path) as ds:
        lat = np.asarray(ds["lat"][:], "f8")
        lon = np.asarray(ds["lon"][:], "f8")
        bands = {b: ds[b][:].astype("f8").filled(np.nan) for b in C.CLIM_BANDS}
        nfiles = int(ds.n_daily_files)
    return lat, lon, bands, nfiles


def ours(w0, w1, sensor):
    """Build (cached in ROOT/<sensor>/ours) and read our composite for any
    window (legacy weeks)."""
    out = f"{ROOT}/{sensor}/ours"
    idx = min((w0.timetuple().tm_yday - 1) // 8, 45)
    r = MC.build(w0, w1, "8D", idx, "8D", out, force=False)
    if r["status"] == "no-data":
        return None
    return read_ours(f"{out}/{r['name']}")


def production(w0, w1, period):
    """Read the production composite (SSD working copy) for a NASA window."""
    path = f"{MC.comp_dir(C.FAST_DAILY_DIR, period)}/{MC.comp_name(w0, w1, period)}"
    return read_ours(path) if os.path.exists(path) else None


# ---------------------------------------------------------------- NASA
def fetch_nasa(sensor, band, w0, w1, period="8D"):
    sn, suite, var = PROFILES[sensor]["nasa"][band]
    name = (f"{PROFILES[sensor]['nasa_sensor']}.{w0:%Y%m%d}_{w1:%Y%m%d}"
            f".L3m.{period}.{suite}.{var}.4km.nc")
    cache = f"{ROOT}/nasa_l3m"
    os.makedirs(cache, exist_ok=True)
    path = f"{cache}/{name}"
    if os.path.exists(path):
        return path
    import time
    for attempt in range(4):
        try:
            r = requests.get(CMR, params={
                "short_name": sn, "page_size": 20,
                "temporal": f"{w0}T00:00:00Z,{w1}T23:59:59Z",
                "readable_granule_name": name}, timeout=60)
            urls = [u["URL"] for it in r.json().get("items", [])
                    for u in it["umm"].get("RelatedUrls", [])
                    if u.get("Type") == "GET DATA" and u["URL"].endswith(name)]
            if not urls:
                return None
            with requests.get(urls[0], stream=True, timeout=(30, 300)) as resp:
                resp.raise_for_status()
                with open(path + ".part", "wb") as fh:
                    for c in resp.iter_content(1 << 20):
                        fh.write(c)
            break
        except (requests.RequestException, ValueError) as e:
            print(f"  {name}: {type(e).__name__} (attempt {attempt + 1})")
            time.sleep(20 * (attempt + 1))
    else:
        return None
    os.replace(path + ".part", path)
    return path


def read_nasa(path, var, lat, lon):
    """NASA 4-km values over our box: (2-D array, row index, col index)
    where index maps each of our 1-km rows/cols to a NASA row/col."""
    with Dataset(path) as ds:
        nlat = np.asarray(ds["lat"][:], "f8")
        nlon = np.asarray(ds["lon"][:], "f8")
        y = np.where((nlat >= lat.min() - 0.05) & (nlat <= lat.max() + 0.05))[0]
        x = np.where((nlon >= lon.min() - 0.05) & (nlon <= lon.max() + 0.05))[0]
        a = np.ma.filled(ds[var][y.min():y.max() + 1, x.min():x.max() + 1]
                         .astype("f8"), np.nan)
    nlat, nlon = nlat[y.min():y.max() + 1], nlon[x.min():x.max() + 1]
    iy, _ = nearest_index(nlat, lat)
    ix, _ = nearest_index(nlon, lon)
    return a, iy, ix


def to_cells(v, iy, ix, shape, geo):
    """Mean of our valid 1-km values per NASA cell (geometric if geo)."""
    ok = np.isfinite(v) & ((v > 0) if geo else True)
    vv = np.log10(np.where(ok, v, 1.0)) if geo else np.where(ok, v, 0.0)
    cell = (iy[:, None] * shape[1] + ix[None, :])
    s = np.bincount(cell[ok], vv[ok], minlength=shape[0] * shape[1])
    n = np.bincount(cell[ok], minlength=shape[0] * shape[1])
    with np.errstate(invalid="ignore", divide="ignore"):
        m = (s / n).reshape(shape)
    return 10.0 ** m if geo else m


# ---------------------------------------------------------------- legacy
def legacy_files(sensor):
    d, pre, tag, _ = PROFILES[sensor]["legacy"]
    out = {}
    for f in glob.glob(f"{d}/{pre}_*_7D_GOM_{tag}.nc"):
        p = os.path.basename(f).split("_")
        out[dt.date.fromisoformat(f"{p[1][:4]}-{p[1][4:6]}-{p[1][6:]}")] = (
            f, dt.date.fromisoformat(f"{p[2][:4]}-{p[2][4:6]}-{p[2][6:]}"))
    return out


def read_legacy(path, var, lat, lon):
    with Dataset(path) as ds:
        a = np.ma.filled(ds[var][:].astype("f8"), np.nan)
        llat = np.asarray(ds["latitude"][:], "f8")
        llon = np.asarray(ds["longitude"][:], "f8")
    if var.startswith("sst"):
        a[a == 0.0] = np.nan                 # legacy SST uses 0 as no-data
    iy, oky = nearest_index(llat, lat)
    ix, okx = nearest_index(llon, lon)
    g = a[np.ix_(iy, ix)]
    g[~np.outer(oky, okx)] = np.nan
    return g


# ---------------------------------------------------------------- stats
def stats(a, ref, band):
    va, vr = np.isfinite(a), np.isfinite(ref)
    both = va & vr
    out = dict(n_ours=int(va.sum()), n_ref=int(vr.sum()), n_both=int(both.sum()),
               coverage=round(va.sum() / max(vr.sum(), 1), 3))
    if both.sum() < 100:
        return out
    x, y = a[both], ref[both]
    if band in C.GEOMETRIC_BANDS:
        ok = (x > 0) & (y > 0)
        d = np.log10(x[ok]) - np.log10(y[ok])
        med = np.median(d)
        out.update(median_log10_diff=round(float(med), 4),
                   median_ratio=round(float(10 ** med), 3),
                   robust_sd_log10=round(float(1.4826 * np.median(np.abs(d - med))), 4),
                   pct_within_0p1_log=round(100 * float((np.abs(d) <= 0.1).mean()), 1),
                   r_log10=round(float(np.corrcoef(np.log10(x[ok]), np.log10(y[ok]))[0, 1]), 4))
    elif band.startswith("sst"):
        d = x - y
        med = np.median(d)
        out.update(median_diff_C=round(float(med), 3),
                   robust_sd_C=round(float(1.4826 * np.median(np.abs(d - med))), 3),
                   pct_within_0p5C=round(100 * float((np.abs(d) <= 0.5).mean()), 1),
                   r=round(float(np.corrcoef(x, y)[0, 1]), 4))
    else:
        ok = y > 0
        rel = x[ok] / y[ok] - 1
        out.update(median_rel_diff=round(float(np.median(rel)), 4),
                   median_ours=float(f"{np.median(x):.4g}"),
                   median_ref=float(f"{np.median(y):.4g}"),
                   r=round(float(np.corrcoef(x, y)[0, 1]), 4))
    return out


def plot(a, ref, band, lat, lon, title, path):
    geo = band in C.GEOMETRIC_BANDS
    sst = band.startswith("sst")
    ext = [lon.min(), lon.max(), lat.min(), lat.max()]
    org = "upper" if lat[0] > lat[-1] else "lower"
    fig, ax = plt.subplots(1, 3, figsize=(18, 5.5))
    vals = np.concatenate([a[np.isfinite(a)], ref[np.isfinite(ref)]])
    if geo:
        kw = dict(norm=matplotlib.colors.LogNorm(0.02, 20), cmap="turbo")
    else:
        lo, hi = np.percentile(vals, [1, 99]) if vals.size else (0, 1)
        kw = dict(vmin=lo, vmax=hi, cmap="turbo")
    for k, (img, t) in enumerate(((a, "new"), (ref, "reference"))):
        im = ax[k].imshow(img, extent=ext, origin=org, interpolation="nearest", **kw)
        ax[k].set_title(f"{t} {band}")
        plt.colorbar(im, ax=ax[k], fraction=0.035)
    with np.errstate(invalid="ignore", divide="ignore"):
        if geo:
            d, lim, lab = np.log10(a / ref), 0.3, "log10(new/ref)"
        elif sst:
            d, lim, lab = a - ref, 1.0, "new - ref (C)"
        else:
            d, lim, lab = a / ref - 1, 0.3, "new/ref - 1"
    im = ax[2].imshow(d, extent=ext, origin=org, cmap="RdBu_r", vmin=-lim, vmax=lim,
                      interpolation="nearest")
    ax[2].set_title(lab)
    plt.colorbar(im, ax=ax[2], fraction=0.035)
    fig.suptitle(title)
    fig.tight_layout()
    fig.savefig(path, dpi=70)
    plt.close(fig)


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sensor", default="moda", choices=sorted(PROFILES))
    ap.add_argument("--nasa", nargs="*", default=[], help="dates inside NASA 8-day/monthly windows")
    ap.add_argument("--period", default="8D", choices=["8D", "MO"],
                    help="NASA comparison period (production composites are read)")
    ap.add_argument("--legacy", nargs="*", default=[], help="start dates of legacy 7-day files")
    ap.add_argument("--plots", type=int, default=2, help="windows per reference to plot")
    ap.add_argument("--name", default="spot")
    args = ap.parse_args()
    C.use_clim_sensor(args.sensor)
    prof = PROFILES[args.sensor]
    out = f"{ROOT}/{args.sensor}/{args.name}"
    os.makedirs(out, exist_ok=True)
    rows = []

    for k, ds_ in enumerate(args.nasa):
        d = dt.date.fromisoformat(ds_)
        (w0, w1, _, _), = MC.windows(args.period, d, d)
        o = production(w0, w1, args.period)
        if o is None:
            print(w0, "no production composite")
            continue
        lat, lon, bands, nfiles = o
        for band in prof["nasa"]:
            p = fetch_nasa(args.sensor, band, w0, w1, args.period)
            if not p:
                print(w0, band, "no NASA file")
                continue
            a4, iy, ix = read_nasa(p, prof["nasa"][band][2], lat, lon)
            mine = to_cells(bands[band], iy, ix, a4.shape, band in C.GEOMETRIC_BANDS)
            row = dict(ref=f"NASA_{args.period}", window=f"{w0}_{w1}", band=band, n_days_ours=nfiles,
                       grid="4km")
            row.update(stats(mine, a4, band))
            rows.append(row)
            print(row)
            if k < args.plots and band in ("chlor_a", "sst", "sst4"):
                plot(mine, a4, band, np.linspace(lat[0], lat[-1], a4.shape[0]),
                     np.linspace(lon[0], lon[-1], a4.shape[1]),
                     f"{args.sensor} {band} {args.period} {w0}..{w1}: new (on NASA 4 km) vs NASA L3m",
                     f"{out}/nasa_{args.period}_{band}_{w0:%Y%m%d}.png")

    if args.legacy:
        if not prof["legacy"]:
            print("no legacy 7-day product for", args.sensor)
        else:
            files = legacy_files(args.sensor)
            for k, ds_ in enumerate(args.legacy):
                w0 = dt.date.fromisoformat(ds_)
                if w0 not in files:
                    print(w0, "no legacy file starting that day")
                    continue
                path, w1 = files[w0]
                o = ours(w0, w1, args.sensor)
                if o is None:
                    continue
                lat, lon, bands, nfiles = o
                for band, var in prof["legacy"][3].items():
                    if band not in bands:
                        continue
                    ref = read_legacy(path, var, lat, lon)
                    row = dict(ref="legacy_7D", window=f"{w0}_{w1}", band=band,
                               n_days_ours=nfiles, grid="1km")
                    row.update(stats(bands[band], ref, band))
                    rows.append(row)
                    print(row)
                    if k < args.plots and band in ("chlor_a", "sst"):
                        plot(bands[band], ref, band, lat, lon,
                             f"{args.sensor} {band} {w0}..{w1}: new mean vs legacy 7-day median",
                             f"{out}/legacy_{band}_{w0:%Y%m%d}.png")

    keys = []
    for r in rows:
        keys += [k for k in r if k not in keys]
    with open(f"{out}/stats.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, keys)
        w.writeheader()
        w.writerows(rows)
    print("->", out)


if __name__ == "__main__":
    main()
