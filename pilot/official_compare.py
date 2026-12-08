#!/usr/bin/env python3
"""
official_compare.py - Compare our l2bin/l3mapgen chain with NASA's official
MODIS-Aqua daily L3m chlor_a (4 km, R2022.0) over the GOM.

Per date:
  official   AQUA_MODIS.<ymd>.L3m.DAY.CHL.chlor_a.4km.nc (downloaded via CMR)
  replica    our l2bin at 4.6 km with the OBPG 17-flag default mask
             -> l3mapgen 4km on the same grid. Should match official closely:
             validates our setup against NASA's own processing.
  candidate  our proposed production config (1 km, mask C =
             LAND,CLDICE,HIGLINT,ATMWARN,MAXAERITER, area_weighting=2,
             OCSSW 8.2.3) aggregated to the official 4-km cells by
             geometric mean -> bias + coverage vs official.

Read-only on shared data. Writes under /srv/pgs/rois2/gom/PILOT_moda_v2/official.
"""
import csv
import os
import shutil
import subprocess
import sys

import numpy as np
from netCDF4 import Dataset

import mask_pilot as mp

OUT = "/srv/pgs/rois2/gom/PILOT_moda_v2/official"
NEW_ROOT = "/srv/yin/dotis/ocssw_pace"
NEW_DATA = "/srv/yin/dotis/scratch/ocdata_overlay"
MASK_C = "LAND,CLDICE,HIGLINT,ATMWARN,MAXAERITER"
CMR = "https://cmr.earthdata.nasa.gov/search/granules.json"
L3M_CHL = "C3380709133-OB_CLOUD"


def fetch_official(ymd):
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
    import fetch_l2_cmr as f
    name = f"AQUA_MODIS.{ymd}.L3m.DAY.CHL.chlor_a.4km.nc"
    dest = os.path.join(OUT, "l3m_official", name)
    if os.path.exists(dest):
        return dest
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    s = f.make_session()
    g = s.get(CMR, params={"concept_id": L3M_CHL, "readable_granule_name": name,
                           "page_size": 5}, timeout=60).json()["feed"]["entry"]
    url = f.granule_download_url(g[0])
    with s.get(url, stream=True, timeout=(30, 300)) as r:
        r.raise_for_status()
        with open(dest + ".part", "wb") as fh:
            for chunk in r.iter_content(1 << 20):
                fh.write(chunk)
    with open(dest + ".part", "rb") as fh:
        if fh.read(8) != b"\x89HDF\r\n\x1a\n":
            os.remove(dest + ".part")
            raise RuntimeError(f"not a netCDF4 file: {url}")
    os.replace(dest + ".part", dest)
    return dest


def read_official(path):
    """GOM subset of the official global 4-km grid."""
    with Dataset(path) as ds:
        lat = np.asarray(ds["lat"][:], "f8")
        lon = np.asarray(ds["lon"][:], "f8")
        iy = np.where((lat >= mp.GOM["south"]) & (lat <= mp.GOM["north"]))[0]
        ix = np.where((lon >= mp.GOM["west"]) & (lon <= mp.GOM["east"]))[0]
        chl = ds["chlor_a"][iy[0]:iy[-1] + 1, ix[0]:ix[-1] + 1]
    return lat[iy], lon[ix], np.ma.filled(chl.astype("f8"), np.nan)


def to_cells(lat, lon, olat, olon, img):
    """Geometric mean of fine pixels per official cell (nearest centres)."""
    dy = abs(olat[1] - olat[0]); dx = abs(olon[1] - olon[0])
    iy = np.round((lat - olat[0]) / (olat[1] - olat[0])).astype(int)
    ix = np.round((lon - olon[0]) / (olon[1] - olon[0])).astype(int)
    Y, X = np.meshgrid(iy, ix, indexing="ij")
    ok = np.isfinite(img) & (img > 0) & (Y >= 0) & (Y < len(olat)) & \
        (X >= 0) & (X < len(olon))
    s = np.zeros((len(olat), len(olon))); c = np.zeros_like(s)
    np.add.at(s, (Y[ok], X[ok]), np.log10(img[ok]))
    np.add.at(c, (Y[ok], X[ok]), 1)
    out = np.full_like(s, np.nan)
    out[c > 0] = 10 ** (s[c > 0] / c[c > 0])
    return out


def stats(tag, a, ref):
    va, vr = np.isfinite(a) & (a > 0), np.isfinite(ref) & (ref > 0)
    sh = va & vr
    lr = np.log10(a[sh] / ref[sh])
    return {f"{tag}_n": int(va.sum()), f"{tag}_shared": int(sh.sum()),
            f"{tag}_cov_vs_official": round(va.sum() / max(vr.sum(), 1), 3),
            f"{tag}_medlog": round(float(np.median(lr)), 4) if sh.any() else "",
            f"{tag}_pct_within_1pct": round(100 * float(np.mean(np.abs(lr) < 0.0043)), 1)
            if sh.any() else ""}


def main():
    dates = sys.argv[1:] or ["2003-06-12", "2012-06-14", "2020-06-10", "2025-06-05"]
    rows = []
    for d in dates:
        ymd = d.replace("-", "")
        off = fetch_official(ymd)
        olat, olon, ochl = read_official(off)
        work = os.path.join(OUT, "work", ymd)
        mp.safe_rmtree(work); os.makedirs(work)
        flist = os.path.join(work, "flist.txt")
        with open(flist, "w") as fh:
            fh.write("\n".join(mp.day_inputs(ymd)) + "\n")

        # replica: OBPG 17 flags, 4.6-km bins, /opt/ocssw (as in mp.run)
        l3b, l3m = os.path.join(work, "rep_l3b.nc"), os.path.join(work, "rep_l3m.nc")
        with open(os.path.join(work, "rep_l2bin.par"), "w") as fh:
            fh.write(f"ifile={flist}\nofile={l3b}\nresolution=4\nl3bprod=chlor_a\n"
                     f"flaguse={mp.OBPG17}\nprodtype=regional\n"
                     f"latnorth={mp.GOM['north']}\nlatsouth={mp.GOM['south']}\n"
                     f"loneast={mp.GOM['east']}\nlonwest={mp.GOM['west']}\nqual_max=2\n")
        mp.run("l2bin par=rep_l2bin.par", work)
        with open(os.path.join(work, "rep_map.par"), "w") as fh:
            fh.write(f"ifile={l3b}\nofile={l3m}\nprojection=platecarree\n"
                     "resolution=4km\ninterp=area\noformat=netcdf4\nproduct=chlor_a\n"
                     f"north={mp.GOM['north']}\nsouth={mp.GOM['south']}\n"
                     f"east={mp.GOM['east']}\nwest={mp.GOM['west']}\n")
        mp.run("l3mapgen par=rep_map.par", work)
        rlat, rlon, r = mp.read_l3m(l3m, ["chlor_a"])
        rep = to_cells(rlat, rlon, olat, olon, r["chlor_a"])

        # candidate: mask C, area weighting 2, 1 km, OCSSW 8.2.3
        def run_new(cmd, cwd):
            p = subprocess.run(["bash", "-c", f"export OCSSWROOT={NEW_ROOT}; "
                                f"export OCDATAROOT={NEW_DATA}; {NEW_ROOT}/bin/{cmd}"],
                               cwd=cwd, capture_output=True, text=True)
            if p.returncode:
                raise RuntimeError(p.stdout[-1500:] + p.stderr[-500:])
        l3b, l3m = os.path.join(work, "cand_l3b.nc"), os.path.join(work, "cand_l3m.nc")
        with open(os.path.join(work, "cand_l2bin.par"), "w") as fh:
            fh.write(f"ifile={flist}\nofile={l3b}\nresolution=1\nl3bprod=chlor_a\n"
                     f"flaguse={MASK_C}\nprodtype=regional\narea_weighting=2\n"
                     f"latnorth={mp.GOM['north']}\nlatsouth={mp.GOM['south']}\n"
                     f"loneast={mp.GOM['east']}\nlonwest={mp.GOM['west']}\nqual_max=2\n")
        run_new("l2bin par=cand_l2bin.par", work)
        with open(os.path.join(work, "cand_map.par"), "w") as fh:
            fh.write(f"ifile={l3b}\nofile={l3m}\nprojection=platecarree\n"
                     "resolution=1km\ninterp=area\noformat=netcdf4\nproduct=chlor_a\n"
                     f"north={mp.GOM['north']}\nsouth={mp.GOM['south']}\n"
                     f"east={mp.GOM['east']}\nwest={mp.GOM['west']}\n")
        run_new("l3mapgen par=cand_map.par", work)
        clat, clon, c = mp.read_l3m(l3m, ["chlor_a"])
        cand = to_cells(clat, clon, olat, olon, c["chlor_a"])
        mp.safe_rmtree(work)

        row = dict(date=d, official_n=int(np.isfinite(ochl).sum()))
        row.update(stats("replica", rep, ochl))
        row.update(stats("candidate", cand, ochl))
        rows.append(row)
        print(row, flush=True)

        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.colors import LogNorm
        ext = [olon[0], olon[-1], olat[-1], olat[0]]
        fig, ax = plt.subplots(1, 3, figsize=(18, 4.6), constrained_layout=True)
        for a, (img, t) in zip(ax, [(ochl, "NASA official L3m DAY 4km"),
                                    (rep, "our replica (OBPG 17 flags, 4.6 km)"),
                                    (cand, "candidate (mask C, aw2, 1 km -> 4 km)")]):
            a.set_facecolor("0.85")
            im = a.imshow(img, extent=ext, norm=LogNorm(0.01, 30),
                          interpolation="nearest")
            a.set_title(f"{t}\nvalid cells {int(np.isfinite(img).sum()):,}", fontsize=10)
        fig.colorbar(im, ax=ax, shrink=0.8, label="chlor_a")
        fig.suptitle(f"MODIS-Aqua GOM {ymd} vs NASA official daily L3")
        fig.savefig(os.path.join(OUT, f"A{ymd}_official_compare.png"), dpi=75)
        plt.close(fig)

    keys = list(rows[0])
    with open(os.path.join(OUT, "official_compare.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader(); w.writerows(rows)


if __name__ == "__main__":
    main()
