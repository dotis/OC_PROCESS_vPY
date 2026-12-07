#!/usr/bin/env python3
"""
make_region_subset.py - Crop daily GOM L3 files to a regional subset window.

Regional daily subsets (florida, nwgom, ...) share the standardized OBPG grid
of the GOM daily files; this is a pure lat/lon slice, no re-binning. Once the
climatology/anomaly steps exist, these are the files intended for ERDDAP.

Usage:
  python3 scripts/make_region_subset.py --region florida --date 2025-06-05
  python3 scripts/make_region_subset.py --region nwgom --start 2025-06-01 --end 2025-06-30
"""
import argparse
import os
import shutil
import sys
from datetime import date as D, timedelta

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fetch_l2_cmr import REGIONS

DATA_ROOT = "/srv/pgs/rois2"
SENSOR_PREFIX = {"moda": "A"}

# per-region day-file naming suffix, e.g. FL / NWGOM
REGION_TAG = {"florida": "FL", "nwgom": "NWGOM", "gom": "GOM", "seus": "SEUS"}


def subset_window(region):
    """(lat0, lat1, lon0, lon1) of the region, clipped to the GOM daily grid."""
    w, s_, e, n = REGIONS[region]
    # the GOM daily grid bounds (make_l3_1d bounds for gom)
    g = REGIONS["gom"]
    return (max(s_, g[1]), min(n, g[3]), max(w, g[0]), min(e, g[2]))


def crop_file(src, dst, win):
    from netCDF4 import Dataset

    lat0, lat1, lon0, lon1 = win
    with Dataset(src) as s:
        lat = np.asarray(s["lat"][:])
        lon = np.asarray(s["lon"][:])
        # keep grid ascending for slicing
        lat_asc = lat[1] > lat[0]
        i0 = int(np.searchsorted(lat if lat_asc else lat[::-1], min(lat0, lat1)))
        i1 = int(np.searchsorted(lat if lat_asc else lat[::-1], max(lat0, lat1)))
        j0 = int(np.searchsorted(lon, lon0))
        j1 = int(np.searchsorted(lon, lon1))
        if not lat_asc:
            ii = slice(len(lat) - i1, len(lat) - i0 if i0 > 0 else None)
        else:
            ii = slice(i0, max(i1, i0 + 1))
        jj = slice(j0, max(j1, j0 + 1))

        with Dataset(dst, "w") as o:
            o.createDimension("lat", ii.stop - ii.start)
            o.createDimension("lon", jj.stop - jj.start)
            for name in ("lat", "lon"):
                sv = s[name]
                fv = sv.getncattr("_FillValue") \
                    if "_FillValue" in sv.ncattrs() else False
                cv = o.createVariable(name, "f4", (name,),
                                      fill_value=fv if fv is not None else False)
                for att in sv.ncattrs():
                    if att == "_FillValue":
                        continue
                    cv.setncattr(att, sv.getncattr(att))
                cv[:] = np.asarray(sv[ii if name == "lat" else jj])

            skip = {"title", "product_name", "id", "history"}
            for name, sv in s.variables.items():
                if sv.ndim != 2 or sv.dimensions != ("lat", "lon"):
                    continue
                nv = o.createVariable(name, sv.dtype, ("lat", "lon"),
                                      zlib=True, complevel=4,
                                      fill_value=sv.getncattr("_FillValue")
                                      if "_FillValue" in sv.ncattrs() else False)
                nv.set_auto_maskandscale(False)
                for att in sv.ncattrs():
                    if att != "_FillValue":
                        nv.setncattr(att, sv.getncattr(att))
                nv[:] = np.asarray(sv[ii, jj])
            for att in s.ncattrs():
                if att not in skip:
                    o.setncattr(att, s.getncattr(att))
            obase = os.path.basename(dst)
            o.title = obase
            o.product_name = obase
            o.id = "L3//" + obase
            return (ii.stop - ii.start, jj.stop - jj.start)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--region", required=True, choices=["florida", "nwgom"])
    ap.add_argument("--sensor", default="moda", choices=["moda"])
    ap.add_argument("--product", default="oc", choices=["oc", "sst4"])
    ap.add_argument("--date")
    ap.add_argument("--start")
    ap.add_argument("--end")
    args = ap.parse_args(argv)

    if args.date:
        dates = [args.date]
    elif args.start and args.end:
        d0, d1 = D.fromisoformat(args.start), D.fromisoformat(args.end)
        dates = [(d0 + timedelta(days=i)).isoformat()
                 for i in range((d1 - d0).days + 1)]
    else:
        ap.error("give --date or --start/--end")

    prefix = SENSOR_PREFIX[args.sensor]
    src_dir = os.path.join(DATA_ROOT, "gom", f"L3_1D_{args.sensor}_v2", args.product.upper())
    dst_dir = os.path.join(DATA_ROOT, args.region, f"L3_1D_{args.sensor}_v2",
                           args.product.upper())
    os.makedirs(dst_dir, exist_ok=True)
    win = subset_window(args.region)
    tag = REGION_TAG[args.region]
    prod = args.product.upper()

    for d in dates:
        ymd = d.replace("-", "")
        src = os.path.join(src_dir, f"{prefix}{ymd}_GOM_{prod}_1D.nc")
        dst = os.path.join(dst_dir, f"{prefix}{ymd}_{tag}_{prod}_1D.nc")
        if not os.path.exists(src):
            print(f"{d}  no GOM daily file, skipped")
            continue
        if os.path.exists(dst):
            print(f"{d}  exists")
            continue
        shape = crop_file(src, dst, win)
        print(f"{d}  {os.path.basename(dst)}  {shape[0]}x{shape[1]} px")


if __name__ == "__main__":
    main()
