#!/usr/bin/env python3
"""
mask_pilot.py - Compare L2 flag masks for the MODIS-Aqua GOM daily L3.

For each test date, bins the same L2 granules three ways (l2bin -> l3mapgen,
1-km plate carree, interp=area):

  A  legacy mask   flaguse = LAND,CLDICE,HIGLINT
  B  OBPG mask     OBPG l2bin default (17 flags) minus STRAYLIGHT
                   (straylight pixels kept, per the legacy policy)
  S  OBPG full     all 17 flags incl. STRAYLIGHT, chlor_a only
                   -> STRAYLIGHT_MASK for B = valid in B but not in S

then compares A vs B (coverage, values on shared pixels, what the extra
legacy-only pixels look like) and both vs the operational legacy MATLAB/gpt
daily file (L3_1D_MODA, read-only). Writes one PNG per day and a summary CSV.

Read-only on all shared/legacy data. Writes only under --out (must be a
"_v2" path); the per-day scratch dir is removed after each day.

Usage:
  /usr/bin/python3 pilot/mask_pilot.py --dates 2003-06-12 2012-06-14 2020-06-10 2025-06-05
"""
import argparse
import csv
import glob
import os
import shutil
import subprocess
import sys
import time

import numpy as np
from netCDF4 import Dataset

OCSSWROOT = "/opt/ocssw"
GOM = dict(west=-98.0, south=18.0, east=-78.5, north=31.0)
L2DIR = "/srv/pgs/rois2/gom/L2_MODA_r2022/OC"
LEGACY_DIR = "/srv/pgs/rois2/gom/L3_1D_MODA/OC"
PRODS = ["chlor_a", "Kd_490", "Rrs_667", "nflh", "par"]

OBPG17 = ("ATMFAIL,LAND,HILT,HISATZEN,STRAYLIGHT,CLDICE,COCCOLITH,LOWLW,"
          "CHLWARN,CHLFAIL,NAVWARN,MAXAERITER,ATMWARN,HISOLZEN,NAVFAIL,"
          "FILTER,HIGLINT")
MASKS = {
    "A": dict(flaguse="LAND,CLDICE,HIGLINT", prods=PRODS),
    "B": dict(flaguse=",".join(f for f in OBPG17.split(",")
                               if f != "STRAYLIGHT"), prods=PRODS),
    "S": dict(flaguse=OBPG17, prods=["chlor_a"]),
}


def safe_rmtree(path):
    """Delete only inside a _v2 tree (guard against touching legacy data)."""
    if "_v2" not in path or not path.startswith("/srv/pgs/rois2/"):
        raise RuntimeError(f"refusing to delete outside a _v2 tree: {path}")
    shutil.rmtree(path, ignore_errors=True)


def day_inputs(ymd):
    """One file per granule: standard final > OBPG-cut .x > NRT."""
    canon = {}
    for f in sorted(glob.glob(f"{L2DIR}/AQUA_MODIS.{ymd}T*.L2.OC*.nc")):
        b = os.path.basename(f)
        key = b.split(".L2.")[0]
        rank = 0 if ".NRT." in b else (1 if b.endswith(".x.nc") else 2)
        if key not in canon or rank > canon[key][0]:
            canon[key] = (rank, f)
    return sorted(f for _, f in canon.values())


def run(cmd, cwd):
    env = (f"export OCSSWROOT={OCSSWROOT}; source {OCSSWROOT}/OCSSW_bash.env; "
           f"{cmd}")
    r = subprocess.run(["bash", "-c", env], cwd=cwd, capture_output=True,
                       text=True)
    if r.returncode != 0:
        raise RuntimeError(f"rc={r.returncode}: {cmd}\n{r.stdout[-2000:]}"
                           f"\n{r.stderr[-2000:]}")


def bin_map(flist, work, tag, mask):
    l3b = os.path.join(work, f"{tag}_l3b.nc")
    l3m = os.path.join(work, f"{tag}_l3m.nc")
    with open(os.path.join(work, f"{tag}_l2bin.par"), "w") as f:
        f.write(f"ifile={flist}\nofile={l3b}\nresolution=1\n"
                f"l3bprod={','.join(mask['prods'])}\n"
                f"flaguse={mask['flaguse']}\nprodtype=regional\n"
                f"latnorth={GOM['north']}\nlatsouth={GOM['south']}\n"
                f"loneast={GOM['east']}\nlonwest={GOM['west']}\n"
                "rowgroup=270\nqual_max=2\n")
    run(f"l2bin par={tag}_l2bin.par", work)
    with open(os.path.join(work, f"{tag}_l3mapgen.par"), "w") as f:
        f.write(f"ifile={l3b}\nofile={l3m}\nprojection=platecarree\n"
                "resolution=1km\ninterp=area\noformat=netcdf4\n"
                f"product={','.join(mask['prods'])}\n"
                f"north={GOM['north']}\nsouth={GOM['south']}\n"
                f"east={GOM['east']}\nwest={GOM['west']}\n")
    run(f"l3mapgen par={tag}_l3mapgen.par", work)
    os.remove(l3b)
    return l3m


def read_l3m(path, prods):
    with Dataset(path) as ds:
        lat = np.asarray(ds["lat"][:], "f8")
        lon = np.asarray(ds["lon"][:], "f8")
        out = {}
        for p in prods:
            a = ds[p][:]          # auto mask + scale
            out[p] = np.ma.filled(a.astype("f8"), np.nan)
    return lat, lon, out


def read_legacy(ymd, lat, lon):
    """Legacy gpt file sampled (nearest) onto the new grid; None if absent."""
    path = f"{LEGACY_DIR}/A{ymd}_GOM_OC_1D.nc"
    if not os.path.exists(path):
        return None
    with Dataset(path) as ds:
        llat = np.asarray(ds["lat"][:, 0], "f8")
        llon = np.asarray(ds["lon"][0, :], "f8")
        # legacy gpt files store no-data as 0.0 (not the NaN _FillValue)
        data = {}
        for p in ("chlor_a", "Kd_490", "Rrs_667", "par"):
            if p in ds.variables:
                a = np.ma.filled(ds[p][:].astype("f8"), np.nan)
                a[a == 0.0] = np.nan
                data[p] = a
    def nearest(src, dst):
        order = np.argsort(src)
        s = src[order]
        i = np.clip(np.searchsorted(s, dst), 1, len(s) - 1)
        i -= (dst - s[i - 1]) < (s[i] - dst)
        ok = (dst >= s[0] - 0.01) & (dst <= s[-1] + 0.01)
        return order[i], ok
    iy, oky = nearest(llat, lat)
    ix, okx = nearest(llon, lon)
    out = {}
    for p, a in data.items():
        g = a[np.ix_(iy, ix)]
        g[~np.outer(oky, okx)] = np.nan
        out[p] = g
    return out


def log_ratio_median(a, b):
    m = np.isfinite(a) & np.isfinite(b) & (a > 0) & (b > 0)
    if not m.any():
        return np.nan, 0
    return float(np.median(np.log10(a[m] / b[m]))), int(m.sum())


def quicklook(png, ymd, lat, lon, A, B, S, leg):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import LogNorm
    ext = [lon[0], lon[-1], lat[-1], lat[0]] if lat[0] > lat[-1] else \
        [lon[0], lon[-1], lat[0], lat[-1]]
    norm = LogNorm(0.01, 30)
    fig, ax = plt.subplots(2, 2, figsize=(14, 9.5), constrained_layout=True)
    panels = [(leg["chlor_a"] if leg else None, "Legacy MATLAB/gpt (L3_1D_MODA)"),
              (A["chlor_a"], "A: legacy mask LAND,CLDICE,HIGLINT"),
              (B["chlor_a"], "B: OBPG mask (16 flags, straylight kept)")]
    for a, (img, title) in zip(ax.flat[:3], panels):
        a.set_facecolor("0.85")
        if img is not None:
            im = a.imshow(img, extent=ext, origin="upper", norm=norm,
                          cmap="viridis", interpolation="nearest")
        a.set_title(f"{title}\nchlor_a valid px: "
                    f"{int(np.isfinite(img).sum()) if img is not None else 0:,}",
                    fontsize=10)
    fig.colorbar(im, ax=ax.flat[:3], shrink=0.6, label="chlor_a (mg m$^{-3}$)")
    a = ax.flat[3]
    a.set_facecolor("0.85")
    va, vb = np.isfinite(A["chlor_a"]), np.isfinite(B["chlor_a"])
    vs = np.isfinite(S["chlor_a"])
    cat = np.full(va.shape, np.nan)
    cat[va & vb] = 0          # both
    cat[va & ~vb] = 1         # legacy only
    cat[vb & ~vs] = 2         # B straylight-only
    from matplotlib.colors import ListedColormap
    a.imshow(cat, extent=ext, origin="upper", interpolation="nearest",
             cmap=ListedColormap(["#4a90d9", "#e8543c", "#f2b134"]),
             vmin=-0.5, vmax=2.5)
    a.set_title("blue = valid in A and B;  red = A only (removed by OBPG flags)"
                "\norange = B pixels flagged STRAYLIGHT (STRAYLIGHT_MASK=1)",
                fontsize=10)
    fig.suptitle(f"MODIS-Aqua GOM {ymd} - flag-mask pilot", fontsize=13)
    fig.savefig(png, dpi=80)
    plt.close(fig)


def do_day(date, outroot):
    ymd = date.replace("-", "")
    files = day_inputs(ymd)
    if not files:
        print(f"{date}: no L2 inputs", flush=True)
        return []
    dayout = os.path.join(outroot, ymd)
    work = os.path.join(outroot, "work", ymd)
    safe_rmtree(work)
    os.makedirs(work)
    os.makedirs(dayout, exist_ok=True)
    flist = os.path.join(work, "flist.txt")
    with open(flist, "w") as f:
        f.write("\n".join(files) + "\n")
    t0 = time.time()
    res = {}
    for tag, mask in MASKS.items():
        l3m = bin_map(flist, work, tag, mask)
        keep = os.path.join(dayout, f"A{ymd}_GOM_OC_1D_mask{tag}.nc")
        shutil.copy(l3m, keep + ".part")
        os.replace(keep + ".part", keep)
        res[tag] = read_l3m(keep, mask["prods"])
    lat, lon = res["A"][0], res["A"][1]
    A, B, S = res["A"][2], res["B"][2], res["S"][2]
    leg = read_legacy(ymd, lat, lon)
    quicklook(os.path.join(dayout, f"A{ymd}_mask_pilot.png"),
              ymd, lat, lon, A, B, S, leg)
    safe_rmtree(work)

    rows = []
    for p in PRODS:
        va, vb = np.isfinite(A[p]), np.isfinite(B[p])
        both, aonly = va & vb, va & ~vb
        r = dict(date=date, n_granules=len(files), product=p,
                 n_A=int(va.sum()), n_B=int(vb.sum()),
                 B_over_A=round(vb.sum() / max(va.sum(), 1), 3),
                 B_not_in_A=int((vb & ~va).sum()))
        if p == "chlor_a":
            r["n_B_straylight"] = int((vb & ~np.isfinite(S[p])).sum())
            r["medlog_A_vs_B_shared"] = round(
                log_ratio_median(A[p][both], B[p][both])[0], 4)
            r["median_shared"] = round(float(np.nanmedian(A[p][both])), 3) \
                if both.any() else np.nan
            r["median_A_only"] = round(float(np.nanmedian(A[p][aonly])), 3) \
                if aonly.any() else np.nan
        else:
            d = (A[p][both] - B[p][both])
            r["median_abs_diff_shared"] = float(np.nanmedian(np.abs(d))) \
                if both.any() else np.nan
        if leg and p in leg:
            vl = np.isfinite(leg[p])
            r["n_legacy"] = int(vl.sum())
            if p == "chlor_a":
                r["medlog_A_vs_legacy"] = round(
                    log_ratio_median(A[p], leg[p])[0], 4)
                r["medlog_B_vs_legacy"] = round(
                    log_ratio_median(B[p], leg[p])[0], 4)
        rows.append(r)
    print(f"{date}: {len(files)} granules, {time.time() - t0:.0f}s", flush=True)
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dates", nargs="+", required=True)
    ap.add_argument("--out", default="/srv/pgs/rois2/gom/PILOT_moda_v2/mask")
    args = ap.parse_args()
    if "_v2" not in args.out:
        sys.exit("--out must be inside a _v2 tree")
    os.makedirs(args.out, exist_ok=True)
    rows = []
    for d in args.dates:
        try:
            rows += do_day(d, args.out)
        except Exception as exc:          # keep going; report at the end
            print(f"{d}: FAILED: {exc}", flush=True)
    if rows:
        keys = []
        for r in rows:
            keys += [k for k in r if k not in keys]
        out = os.path.join(args.out, "mask_pilot_summary.csv")
        with open(out, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=keys)
            w.writeheader()
            w.writerows(rows)
        print(f"summary: {out}")


if __name__ == "__main__":
    main()
