#!/usr/bin/env python3
"""
compare_legacy.py - New daily L3 (moda_v2) vs references, per band.

  chlor_a, Kd_490, Rrs_667, par, ABI
                                 vs legacy MATLAB/gpt daily files
                                 (L3_1D_MODA/OC, read-only), sampled
                                 nearest-neighbour onto the new grid.
  nflh                           vs NASA official daily L3m FLH 4 km
                                 (the legacy gpt graph mosaics nflh only to
                                 compute ABI; it writes no nflh band). New
                                 1-km values are averaged into the 4-km cells.

Per date: one PNG (rows = bands; columns = reference | new | difference |
density scatter) and CSV rows. Across dates: summary scatter per band.
Statistics are given for all shared pixels and for "clean" pixels
(new STRAYLIGHT_MASK == 0 and, for legacy, legacy mask == 0).

  chlor_a, Kd_490   log10(new/ref): median, MAD; r and RMA slope in log10
  Rrs_667, par, ABI, nflh  new - ref: median, MAD; median relative diff; r, slope

Legacy files store no-data as 0.0 (not NaN): exact zeros are treated as
missing. STRAYLIGHT_MASK: cross-table of new levels (0/1/2) vs the legacy
binary mask over cells valid in both (straylight_crosstab.csv).

Output goes to a new run folder on the local disk:
  /mnt/bay3/gom/PILOT_moda_v2/legacy_compare/<run name>/
  (VIIRS: .../legacy_compare_vsnpp/<run name>/)

--sensor vsnpp: new VIIRS-SNPP dailies (L3_1D_snpp_v2) vs legacy
L3_1D_VSNPP/OC for chlor_a, Kd_490, Rrs_671 (the legacy VIIRS files have no
par; VIIRS has no nflh/ABI).

Usage:
  /usr/bin/python3 pilot/compare_legacy.py                  # all available dates
  /usr/bin/python3 pilot/compare_legacy.py --dates 2012-06-14 2026-11-25
  /usr/bin/python3 pilot/compare_legacy.py --max-dates 30   # evenly spaced sample
  /usr/bin/python3 pilot/compare_legacy.py --random 40 --seed 1   # random spot test
  /usr/bin/python3 pilot/compare_legacy.py --sensor vsnpp --random 30 --seed 1
"""
import argparse
import csv
import glob
import os
import sys

import numpy as np
import requests
from netCDF4 import Dataset

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import LogNorm, Normalize  # noqa: E402

NEW_DIR = "/mnt/bay3/gom/L3_1D_moda_v2/OC"         # SSD working copy
LEGACY_DIR = "/srv/pgs/rois2/gom/L3_1D_MODA/OC"
OUT_ROOT = "/mnt/bay3/gom/PILOT_moda_v2/legacy_compare"   # local; pgs unreliable
CMR = "https://cmr.earthdata.nasa.gov/search/granules.json"
FLH = {"final": "C3380709159-OB_CLOUD", "nrt": "C3380709143-OB_CLOUD"}

LETTER = "A"
SENSOR_NAME = "MODIS-Aqua"
NEW_BANDS_EXTRA = ["nflh"]       # read from new files beyond LEGACY_BANDS
LOG_BANDS = ["chlor_a", "Kd_490"]
LIN_BANDS = ["Rrs_667", "par", "ABI", "nflh"]
LEGACY_BANDS = ["chlor_a", "Kd_490", "Rrs_667", "par", "ABI"]
DISPLAY = {"chlor_a": ("log", 0.01, 30), "Kd_490": ("log", 0.01, 3),
           "Rrs_667": ("lin", 0, 0.004), "ABI": ("lin", -0.05, 0.5),
           "nflh": ("lin", -0.05, 0.5), "par": ("lin", 0, 70),
           "Rrs_671": ("lin", 0, 0.004)}


def use_sensor(sensor):
    global NEW_DIR, LEGACY_DIR, OUT_ROOT, LETTER, SENSOR_NAME, NEW_BANDS_EXTRA
    global LIN_BANDS, LEGACY_BANDS
    if sensor == "vsnpp":
        NEW_DIR = "/mnt/bay3/gom/L3_1D_snpp_v2/OC"
        LEGACY_DIR = "/srv/pgs/rois2/gom/L3_1D_VSNPP/OC"
        OUT_ROOT = "/mnt/bay3/gom/PILOT_moda_v2/legacy_compare_vsnpp"
        LETTER, SENSOR_NAME, NEW_BANDS_EXTRA = "V", "VIIRS-SNPP", []
        LEGACY_BANDS = ["chlor_a", "Kd_490", "Rrs_671"]
        LIN_BANDS = ["Rrs_671"]


# ---------------------------------------------------------------- readers
def read_new(ymd):
    path = f"{NEW_DIR}/{LETTER}{ymd}_GOM_OC_1D.nc"
    with Dataset(path) as ds:
        if "pipeline_version" not in ds.ncattrs():
            return None                           # old-py file, not rebuilt yet
        out = {v: np.ma.filled(ds[v][:].astype("f8"), np.nan)
               for v in LEGACY_BANDS + NEW_BANDS_EXTRA}
        out["stray"] = np.ma.filled(ds["STRAYLIGHT_MASK"][:].astype("f8"), np.nan)
        out["lat"] = np.asarray(ds["lat"][:], "f8")
        out["lon"] = np.asarray(ds["lon"][:], "f8")
    return out


def nearest_index(src, dst):
    order = np.argsort(src)
    s = src[order]
    i = np.clip(np.searchsorted(s, dst), 1, len(s) - 1)
    i -= (dst - s[i - 1]) < (s[i] - dst)
    step = np.median(np.abs(np.diff(s)))
    ok = (dst >= s[0] - step) & (dst <= s[-1] + step)
    return order[i], ok


def read_legacy(ymd, lat, lon):
    path = f"{LEGACY_DIR}/{LETTER}{ymd}_GOM_OC_1D.nc"
    if not os.path.exists(path):
        return None
    with Dataset(path) as ds:
        llat = np.asarray(ds["lat"][:, 0], "f8")
        llon = np.asarray(ds["lon"][0, :], "f8")
        data = {}
        for p in LEGACY_BANDS + ["STRAYLIGHT_MASK"]:
            a = np.ma.filled(ds[p][:].astype("f8"), np.nan)
            if p != "STRAYLIGHT_MASK":
                a[a == 0.0] = np.nan                 # legacy no-data = 0.0
            data[p] = a
    iy, oky = nearest_index(llat, lat)
    ix, okx = nearest_index(llon, lon)
    inside = np.outer(oky, okx)
    out = {}
    for p, a in data.items():
        g = a[np.ix_(iy, ix)]
        g[~inside] = np.nan
        out[p] = g
    return out


def input_match(ymd):
    """Compare the L2 files behind the legacy file (gpt 'sources' group) with
    the new file's input_granules. Different versions (NRT vs final) of the
    same granule explain most value differences."""
    with Dataset(f"{LEGACY_DIR}/{LETTER}{ymd}_GOM_OC_1D.nc") as ds:
        src = []
        def walk(g):
            for k in g.ncattrs():
                v = str(g.getncattr(k))
                if k.startswith("sourceProducts") and v.startswith("file:"):
                    src.append(os.path.basename(v))   # skip graph refs (mosaicNode)
            for sub in g.groups.values():
                walk(sub)
        walk(ds)
    with Dataset(f"{NEW_DIR}/{LETTER}{ymd}_GOM_OC_1D.nc") as ds:
        new = ds.getncattr("input_granules").split("\n")
    key = lambda n: n.split(".L2.")[0]
    lk = {key(n): ".NRT." in n for n in src}
    nk = {key(n): ".NRT." in n for n in new}
    common = set(lk) & set(nk)
    return dict(legacy_n_files=len(src), legacy_n_nrt=sum(lk.values()),
                new_n_nrt=sum(nk.values()),
                legacy_only_granules=len(set(lk) - set(nk)),
                version_differs=sum(lk[k] != nk[k] for k in common))


def fetch_official_flh(ymd):
    """NASA daily L3m FLH 4 km (final, else NRT). Cached under OUT_ROOT (shared by runs)."""
    cache = f"{OUT_ROOT}/official_flh"
    os.makedirs(cache, exist_ok=True)
    for kind, cid in FLH.items():
        name = (f"AQUA_MODIS.{ymd}.L3m.DAY.FLH.nflh.4km"
                f"{'.NRT' if kind == 'nrt' else ''}.nc")
        dest = f"{cache}/{name}"
        if os.path.exists(dest):
            return dest, kind
        r = requests.get(CMR, params={"concept_id": cid, "readable_granule_name": name,
                                      "page_size": 5}, timeout=60)
        r.raise_for_status()
        entries = r.json()["feed"]["entry"]
        if not entries:
            continue
        url = next((l["href"] for l in entries[0].get("links", [])
                    if l.get("title", "").startswith("Download")
                    and l.get("href", "").startswith("http")), None)
        if not url:
            continue
        with requests.get(url, stream=True, timeout=(30, 300)) as resp:
            resp.raise_for_status()
            with open(dest + ".part", "wb") as fh:
                for chunk in resp.iter_content(1 << 20):
                    fh.write(chunk)
        with open(dest + ".part", "rb") as fh:
            if fh.read(8) != b"\x89HDF\r\n\x1a\n":
                os.remove(dest + ".part")
                continue
        os.replace(dest + ".part", dest)
        return dest, kind
    return None, None


def read_official(path, lat, lon):
    with Dataset(path) as ds:
        olat = np.asarray(ds["lat"][:], "f8")
        olon = np.asarray(ds["lon"][:], "f8")
        iy = np.where((olat >= lat.min() - 0.05) & (olat <= lat.max() + 0.05))[0]
        ix = np.where((olon >= lon.min() - 0.05) & (olon <= lon.max() + 0.05))[0]
        a = ds["nflh"][iy[0]:iy[-1] + 1, ix[0]:ix[-1] + 1]
    return olat[iy], olon[ix], np.ma.filled(a.astype("f8"), np.nan)


def to_cells(lat, lon, olat, olon, img, mask=None):
    """Arithmetic mean of fine pixels per official cell (nearest centres)."""
    iy = np.round((lat - olat[0]) / (olat[1] - olat[0])).astype(int)
    ix = np.round((lon - olon[0]) / (olon[1] - olon[0])).astype(int)
    Y, X = np.meshgrid(iy, ix, indexing="ij")
    ok = np.isfinite(img) & (Y >= 0) & (Y < len(olat)) & (X >= 0) & (X < len(olon))
    if mask is not None:
        ok &= mask
    s = np.zeros((len(olat), len(olon)))
    c = np.zeros_like(s)
    np.add.at(s, (Y[ok], X[ok]), img[ok])
    np.add.at(c, (Y[ok], X[ok]), 1)
    out = np.full_like(s, np.nan)
    out[c > 0] = s[c > 0] / c[c > 0]
    return out


# ---------------------------------------------------------------- stats
def rma_slope(x, y):
    if len(x) < 3 or np.std(x) == 0:
        return np.nan
    r = np.corrcoef(x, y)[0, 1]
    return np.sign(r) * np.std(y) / np.std(x)


def band_stats(band, new, ref):
    ok = np.isfinite(new) & np.isfinite(ref)
    if band in LOG_BANDS:
        ok &= (new > 0) & (ref > 0)
    d = dict(n_new=int(np.isfinite(new).sum()), n_ref=int(np.isfinite(ref).sum()),
             n_shared=int(ok.sum()))
    d["coverage_new_over_ref"] = round(d["n_new"] / max(d["n_ref"], 1), 3)
    if ok.sum() < 10:
        return d
    a, b = new[ok], ref[ok]
    if band in LOG_BANDS:
        la, lb = np.log10(a), np.log10(b)
        lr = la - lb
        d.update(median_log10_ratio=round(float(np.median(lr)), 4),
                 mad_log10_ratio=round(float(np.median(np.abs(lr - np.median(lr)))), 4),
                 pct_within_10pct=round(100 * float(np.mean(np.abs(lr) < 0.0414)), 1),
                 r_log=round(float(np.corrcoef(la, lb)[0, 1]), 4),
                 rma_slope_log=round(float(rma_slope(lb, la)), 4))
    else:
        df = a - b
        big = np.abs(b) > np.percentile(np.abs(b), 10)
        d.update(median_diff=float(f"{np.median(df):.4g}"),
                 mad_diff=float(f"{np.median(np.abs(df - np.median(df))):.4g}"),
                 median_rel_diff_pct=round(100 * float(np.median(df[big] / b[big])), 2),
                 r=round(float(np.corrcoef(a, b)[0, 1]), 4),
                 rma_slope=round(float(rma_slope(b, a)), 4))
    return d


# ---------------------------------------------------------------- plots
def norm_for(band):
    kind, lo, hi = DISPLAY[band]
    return LogNorm(lo, hi) if kind == "log" else Normalize(lo, hi)


def diff_img(band, new, ref):
    with np.errstate(invalid="ignore", divide="ignore"):
        if band in LOG_BANDS:
            return np.log10(new / ref), "log10(new/ref)", 0.3
        span = DISPLAY[band][2] - DISPLAY[band][1]
        return new - ref, "new - ref", 0.2 * span


def scatter(ax, band, new, ref):
    ok = np.isfinite(new) & np.isfinite(ref)
    kind, lo, hi = DISPLAY[band]
    if kind == "log":
        ok &= (new > 0) & (ref > 0)
        x, y = np.log10(ref[ok]), np.log10(new[ok])
        lo, hi = np.log10(lo), np.log10(hi)
    else:
        x, y = ref[ok], new[ok]
    if ok.sum() < 10:
        ax.text(0.5, 0.5, "too few shared pixels", ha="center", transform=ax.transAxes)
        return
    ax.hexbin(x, y, gridsize=80, extent=(lo, hi, lo, hi), bins="log", mincnt=1,
              cmap="viridis")
    ax.plot([lo, hi], [lo, hi], "r-", lw=0.8)
    ax.set_xlim(lo, hi)
    ax.set_ylim(lo, hi)
    lab = "log10 " if kind == "log" else ""
    ax.set_xlabel(f"{lab}reference")
    ax.set_ylabel(f"{lab}new")


def plot_day(ymd, panels, path):
    fig, axs = plt.subplots(len(panels), 4, figsize=(20, 3.6 * len(panels)),
                            constrained_layout=True)
    for row, (band, refname, ext_ref, ref, ext_new, new, ext_d, dref, dnew) in \
            zip(axs, panels):
        for ax, img, ext, title in [(row[0], ref, ext_ref, f"{band}: {refname}"),
                                    (row[1], new, ext_new, f"{band}: new (v2)")]:
            ax.set_facecolor("0.85")
            im = ax.imshow(img, extent=ext, norm=norm_for(band), interpolation="nearest")
            ax.set_title(f"{title}\nvalid {int(np.isfinite(img).sum()):,}", fontsize=9)
        fig.colorbar(im, ax=row[:2], shrink=0.8)
        d, lab, lim = diff_img(band, dnew, dref)
        row[2].set_facecolor("0.85")
        im = row[2].imshow(d, extent=ext_d, cmap="RdBu_r", vmin=-lim, vmax=lim,
                           interpolation="nearest")
        row[2].set_title(lab, fontsize=9)
        fig.colorbar(im, ax=row[2], shrink=0.8)
        scatter(row[3], band, dnew, dref)
    fig.suptitle(f"{SENSOR_NAME} GOM {ymd}: new daily L3 vs references", fontsize=13)
    fig.savefig(path, dpi=70)
    plt.close(fig)


# ---------------------------------------------------------------- main
def available_dates():
    new = {os.path.basename(f)[1:9] for f in glob.glob(f"{NEW_DIR}/{LETTER}*_GOM_OC_1D.nc")}
    old = {os.path.basename(f)[1:9] for f in glob.glob(f"{LEGACY_DIR}/{LETTER}*_GOM_OC_1D.nc")}
    return sorted(new & old)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dates", nargs="+")
    ap.add_argument("--max-dates", type=int, default=0,
                    help="evenly spaced sample of the available dates")
    ap.add_argument("--random", type=int, default=0,
                    help="random sample of N available dates")
    ap.add_argument("--seed", type=int, default=None,
                    help="seed for --random (recorded in run_info.txt)")
    ap.add_argument("--name", help="run folder name (default: spot_<UTC time>)")
    ap.add_argument("--no-nflh", action="store_true", help="skip NASA FLH download")
    ap.add_argument("--sensor", default="moda", choices=["moda", "vsnpp"])
    ap.add_argument("--start", help="YYYY-MM-DD: sample only dates from here")
    ap.add_argument("--end", help="YYYY-MM-DD: sample only dates up to here")
    args = ap.parse_args()
    use_sensor(args.sensor)
    if args.sensor == "vsnpp":
        args.no_nflh = True
    import datetime as dt
    now = dt.datetime.now(dt.timezone.utc)
    OUT = f"{OUT_ROOT}/{args.name or now.strftime('spot_%Y%m%d_%H%M')}"
    if os.path.exists(OUT):
        raise SystemExit(f"{OUT} exists - choose another --name")

    dates = [d.replace("-", "") for d in args.dates] if args.dates else available_dates()
    if args.start:
        dates = [d for d in dates if d >= args.start.replace("-", "")]
    if args.end:
        dates = [d for d in dates if d <= args.end.replace("-", "")]
    if args.max_dates and len(dates) > args.max_dates:
        idx = np.linspace(0, len(dates) - 1, args.max_dates).round().astype(int)
        dates = [dates[i] for i in idx]
    seed = args.seed
    if args.random and len(dates) > args.random:
        if seed is None:
            seed = int(now.timestamp()) % 100000
        dates = sorted(np.random.default_rng(seed).choice(
            dates, args.random, replace=False).tolist())
    os.makedirs(f"{OUT}/days")
    with open(f"{OUT}/run_info.txt", "w") as fh:
        fh.write(f"created {now:%Y-%m-%dT%H:%MZ}\nargs {vars(args)}\n"
                 f"seed {seed}\ndates {' '.join(dates)}\n")
    print(f"{len(dates)} dates -> {OUT}", flush=True)
    xtab = []

    rows = []
    pool = {b: {"all": ([], []), "clean": ([], [])} for b in LOG_BANDS + LIN_BANDS}
    rng = np.random.default_rng(0)
    for ymd in dates:
        new = read_new(ymd)
        if new is None:
            print(f"{ymd}: new file not rebuilt yet - skipped", flush=True)
            continue
        leg = read_legacy(ymd, new["lat"], new["lon"])
        if leg is None:
            print(f"{ymd}: no legacy file - skipped", flush=True)
            continue
        lat, lon = new["lat"], new["lon"]
        ext = [lon[0], lon[-1], lat[-1], lat[0]]
        clean = (new["stray"] == 0) & (leg["STRAYLIGHT_MASK"] == 0)
        try:
            im = input_match(ymd)
        except Exception:  # noqa: BLE001
            im = {}
        panels = []
        both = np.isfinite(new["chlor_a"]) & np.isfinite(leg["chlor_a"])
        for lv in (0, 1, 2):
            for lg in (0, 1):
                xtab.append(dict(date=ymd, new_level=lv, legacy_mask=lg,
                                 n=int((both & (new["stray"] == lv) &
                                        (leg["STRAYLIGHT_MASK"] == lg)).sum())))
        for band in LEGACY_BANDS:
            for subset, m in [("all", np.ones_like(clean)), ("clean", clean)]:
                a = np.where(m, new[band], np.nan)
                b = np.where(m, leg[band], np.nan)
                rows.append(dict(date=ymd, band=band, reference="legacy",
                                 subset=subset, **im, **band_stats(band, a, b)))
                ok = np.flatnonzero(np.isfinite(a) & np.isfinite(b))
                take = rng.choice(ok, min(len(ok), 20000), replace=False) if len(ok) else ok
                pool[band][subset][0].append(a.ravel()[take])
                pool[band][subset][1].append(b.ravel()[take])
            panels.append((band, "legacy (gpt)", ext, leg[band], ext, new[band],
                           ext, leg[band], new[band]))
        if not args.no_nflh:
            try:
                path, kind = fetch_official_flh(ymd)
            except requests.RequestException as e:
                path, kind = None, None
                print(f"{ymd}: NASA FLH download failed: {e}", flush=True)
            if path:
                olat, olon, oflh = read_official(path, lat, lon)
                if not np.isfinite(oflh).any():
                    print(f"{ymd}: NASA FLH ({kind}) has no valid GOM pixels - "
                          "nflh skipped", flush=True)
                    path = None
            if path:
                oext = [olon[0], olon[-1], olat[-1], olat[0]]
                for subset, m in [("all", None), ("clean", new["stray"] == 0)]:
                    cells = to_cells(lat, lon, olat, olon, new["nflh"], m)
                    rows.append(dict(date=ymd, band="nflh", reference=f"NASA L3m 4km {kind}",
                                     subset=subset, **band_stats("nflh", cells, oflh)))
                    ok = np.flatnonzero(np.isfinite(cells) & np.isfinite(oflh))
                    pool["nflh"][subset][0].append(cells.ravel()[ok])
                    pool["nflh"][subset][1].append(oflh.ravel()[ok])
                    if subset == "all":
                        allcells = cells
                panels.append(("nflh", f"NASA L3m DAY 4km ({kind})", oext, oflh,
                               ext, new["nflh"], oext, oflh, allcells))
        plot_day(ymd, panels, f"{OUT}/days/{LETTER}{ymd}_compare.png")
        print(f"{ymd}: done", flush=True)

    if not rows:
        print("nothing compared")
        return 1
    keys = []
    for r in rows:
        keys += [k for k in r if k not in keys]
    with open(f"{OUT}/compare_summary.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    with open(f"{OUT}/straylight_crosstab.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["date", "new_level", "legacy_mask", "n"])
        w.writeheader()
        w.writerows(xtab)

    # pooled scatter across dates
    bands = [b for b in LOG_BANDS + LIN_BANDS if pool[b]["all"][0]]
    fig, axs = plt.subplots(2, len(bands), figsize=(4.4 * len(bands), 8.6),
                            constrained_layout=True, squeeze=False)
    for j, b in enumerate(bands):
        for i, subset in enumerate(["all", "clean"]):
            n = np.concatenate(pool[b][subset][0])
            r = np.concatenate(pool[b][subset][1])
            scatter(axs[i, j], b, n, r)
            st = band_stats(b, n, r)
            key = "median_log10_ratio" if b in LOG_BANDS else "median_rel_diff_pct"
            axs[i, j].set_title(f"{b} ({subset}) vs "
                                f"{'NASA 4km' if b == 'nflh' else 'legacy'}\n"
                                f"n={st['n_shared']:,} {key}={st.get(key, '')}",
                                fontsize=9)
    fig.suptitle(f"Pooled over {len(set(r['date'] for r in rows))} dates "
                 "(subsample of up to 20k px per date)")
    fig.savefig(f"{OUT}/pooled_scatter.png", dpi=70)
    plt.close(fig)
    print(f"written: {OUT}/compare_summary.csv, pooled_scatter.png, days/*.png")
    return 0


if __name__ == "__main__":
    sys.exit(main())
