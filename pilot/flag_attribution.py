#!/usr/bin/env python3
"""
flag_attribution.py - Which L2 flags would remove pixels that the legacy
mask (LAND,CLDICE,HIGLINT) keeps?  Works directly on the L2 granules.

Baseline = GOM-box pixels with valid chlor_a and none of LAND/CLDICE/HIGLINT.
For each candidate flag (the 14 extra OBPG l2bin-default flags, plus
STRAYLIGHT for reference) reports, over the baseline pixels:

  pct_flagged  % of baseline pixels carrying the flag
  pct_unique   % removed ONLY by this flag (no other candidate flag set)
               -> the real cost of adding this flag on its own
  med_chl_flagged / med_chl_clean   median chlor_a of flagged pixels vs
               pixels with no candidate flag at all (a large ratio suggests
               the flag is catching contaminated retrievals)

Read-only on the shared L2 archive. Writes a CSV under --out.

Usage:
  /usr/bin/python3 pilot/flag_attribution.py --dates 2003-06-12 2012-06-14 2020-06-10 2025-06-05
"""
import argparse
import csv
import os

import numpy as np
from netCDF4 import Dataset

from mask_pilot import GOM, day_inputs

LEGACY = ["LAND", "CLDICE", "HIGLINT"]
CANDIDATES = ["ATMFAIL", "HILT", "HISATZEN", "COCCOLITH", "LOWLW", "CHLWARN",
              "CHLFAIL", "NAVWARN", "MAXAERITER", "ATMWARN", "HISOLZEN",
              "NAVFAIL", "FILTER", "STRAYLIGHT"]


def granule_pixels(path):
    """(chl, flags) for pixels inside the GOM box, or None."""
    with Dataset(path) as ds:
        g, n = ds["geophysical_data"], ds["navigation_data"]
        lat = np.asarray(n["latitude"][:], "f4")
        lon = np.asarray(n["longitude"][:], "f4")
        fl = g["l2_flags"]
        bits = dict(zip(fl.flag_meanings.split(),
                        (int(m) & 0xFFFFFFFF for m in fl.flag_masks)))
        flags = np.asarray(fl[:]).astype("i8") & 0xFFFFFFFF
        chl = np.ma.filled(g["chlor_a"][:].astype("f4"), np.nan)
    if lat.shape != chl.shape:      # control-point navigation: interpolate
        cols = np.asarray(Dataset(path)["navigation_data"]["cntl_pt_cols"][:]) - 1
        x = np.arange(chl.shape[1])
        lat = np.array([np.interp(x, cols, r) for r in lat])
        lon = np.array([np.interp(x, cols, r) for r in lon])
    inbox = ((lat >= GOM["south"]) & (lat <= GOM["north"]) &
             (lon >= GOM["west"]) & (lon <= GOM["east"]))
    if not inbox.any():
        return None
    return chl[inbox], flags[inbox], bits


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dates", nargs="+", required=True)
    ap.add_argument("--out", default="/srv/pgs/rois2/gom/PILOT_moda_v2/mask")
    args = ap.parse_args()

    rows = []
    for date in args.dates + ["ALL"]:
        if date == "ALL":
            dates = args.dates
        else:
            dates = [date]
        chl_all, fl_all, bits = [], [], None
        for d in dates:
            for f in day_inputs(d.replace("-", "")):
                r = granule_pixels(f)
                if r:
                    chl_all.append(r[0]); fl_all.append(r[1]); bits = r[2]
        if not chl_all:
            continue
        chl = np.concatenate(chl_all)
        fl = np.concatenate(fl_all)
        leg = sum(bits[b] for b in LEGACY)
        base = ((fl & leg) == 0) & np.isfinite(chl) & (chl > 0)
        chl, fl = chl[base], fl[base]
        nb = len(chl)
        cand_bits = {c: bits[c] for c in CANDIDATES}
        obpg16 = sum(v for k, v in cand_bits.items() if k != "STRAYLIGHT")
        anyc = (fl & obpg16) != 0
        clean_med = float(np.median(chl[~anyc])) if (~anyc).any() else np.nan
        rows.append(dict(date=date, flag="(baseline: legacy-valid px)",
                         n=nb, pct_flagged=100.0, pct_unique="",
                         med_chl_flagged=round(float(np.median(chl)), 3),
                         med_chl_clean=round(clean_med, 3)))
        rows.append(dict(date=date, flag="ANY of OBPG-16 (no STRAYLIGHT)",
                         n=int(anyc.sum()),
                         pct_flagged=round(100 * anyc.mean(), 2), pct_unique="",
                         med_chl_flagged=round(float(np.median(chl[anyc])), 3)
                         if anyc.any() else "", med_chl_clean=round(clean_med, 3)))
        for c, b in cand_bits.items():
            hit = (fl & b) != 0
            others = obpg16 & ~b
            uniq = hit & ((fl & others) == 0)
            rows.append(dict(
                date=date, flag=c, n=int(hit.sum()),
                pct_flagged=round(100 * hit.mean(), 2),
                pct_unique=round(100 * uniq.mean(), 2),
                med_chl_flagged=round(float(np.median(chl[hit])), 3)
                if hit.any() else "",
                med_chl_clean=round(clean_med, 3)))
        print(f"{date}: {nb:,} legacy-valid pixels", flush=True)

    out = os.path.join(args.out, "flag_attribution.csv")
    os.makedirs(args.out, exist_ok=True)
    with open(out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"written: {out}")


if __name__ == "__main__":
    main()
