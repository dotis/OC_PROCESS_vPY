#!/usr/bin/env python3
"""
make_l3_1d.py - Build daily regional gridded L3 files (1-day mosaics) with OCSSW.

Replaces the gpt/SNAP Mosaic step (MOSAIC_1D_func_dbv24.m) with the standard
OBPG chain: l2bin (regional, area-weighted, quality-controlled) -> l3mapgen
(1-km plate carree), then adds the xml-derived layers in Python:

  - STRAYLIGHT_MASK: 1 where a bin is filled in the main pass but NOT filled
    when STRAYLIGHT is added to flaguse (i.e. the bin's data is present only
    thanks to straylight-flagged observations). Data products themselves are
    NOT masked for STRAYLIGHT (same policy as the old gpt scheme).
  - ABI: nflh / (1 + (Rrs_547 - 0.0015) * 80)   [Hu and Feng 2016]

Outputs (GOM example):
  L3b (binned, kept for future 8D/monthly l3bin composites):
      /srv/pgs/rois2/gom/L3b_1D_MODA_v2/OC/A20250605_GOM_OC_1D.nc
  L3m (mapped):
      /srv/pgs/rois2/gom/L3_1D_MODA_v2/OC/A20250605_GOM_OC_1D.nc

Quality settings (match the old scheme):
  OC   : l2bin qual_max=2, flaguse=LAND,CLDICE,HIGLINT
  SST4 : l2bin qual_max=1 (gpt xml rule: qual_sst4 < 2)
  PACE aop/bgc: same flag policy as OC, qual_max=2; flaguse MUST be given
  explicitly (the OCI l2bin_defaults.par default list masks nearly all
  pixels - total_filled_bins 0)

Usage:
  python3 scripts/make_l3_1d.py --region gom --sensor moda --product oc \
      --start 2025-06-01 --end 2025-06-30
  python3 scripts/make_l3_1d.py --region gom --sensor moda --product oc --date 2025-06-05
  python3 scripts/make_l3_1d.py --region florida --sensor pace --product aop \
      --date 2025-06-05
"""
import argparse
import csv
import glob
import logging
import os
import re
import shutil
import subprocess
import sys
import time

import h5py
import numpy as np

log = logging.getLogger("make_l3")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fetch_l2_cmr import REGIONS  # shared region bounds (west, south, east, north)

OCSSWROOT = "/opt/ocssw"          # MODIS pipeline (7.0.3-V2022.2) - do not disturb
PACE_OCSSWROOT = "/srv/yin/dotis/ocssw_pace"   # OCSSW 8.2.3-V2026.6
                                               # (PACE/OLCI/VIIRS capable)
SENSOR_OCSSW = {"moda": OCSSWROOT, "pace": PACE_OCSSWROOT,
                "s3a": PACE_OCSSWROOT, "s3b": PACE_OCSSWROOT,
                "snpp": PACE_OCSSWROOT, "japs1": PACE_OCSSWROOT}
DATA_ROOT = "/srv/pgs/rois2"
SENSOR_PREFIX = {"moda": "A", "modt": "T", "snpp": "V", "japs1": "J", "pace": "P",
                 "s3a": "S3A", "s3b": "S3B"}
FILE_PREFIX = {"moda": "AQUA_MODIS", "pace": "PACE_OCI",
               "s3a": "S3A_OLCI_EFRNT", "s3b": "S3B_OLCI_EFRNT",
               "snpp": "SNPP_VIIRS", "japs1": "JPSS1_VIIRS"}
# legacy MATLAB-flow archive dir names that differ from L2_<sensor>_r2022
L2DIR_OVERRIDE = {("seus", "snpp"): "L2_VSNPP_r2022",
                  ("seus", "japs1"): "L2_JPSS1_r2022"}

PRODUCTS = {
    "moda": {  # MODIS-Aqua
        "oc":  dict(
            l2dir_suffix="OC",
            l3bprod="chlor_a,Kd_490,Rrs_667,nflh,par,Rrs_547",
            map_prod="chlor_a,Kd_490,Rrs_667,nflh,par,Rrs_547",
            qual_max="2",
            flaguse="LAND,CLDICE,HIGLINT",
            stray_pass=True,
            abi_green="Rrs_547",      # dropped from output; only feeds ABI
            drop_vars=("Rrs_547",),
            need_min=("chlor_a", "Kd_490", "Rrs_667", "nflh", "par",
                      "STRAYLIGHT_MASK", "ABI"),
        ),
        "sst": dict(
            l2dir_suffix="SST",
            l3bprod="sst",
            map_prod="sst",
            qual_max="1",
            flaguse="LAND,CLDICE,HIGLINT",
            stray_pass=False,
            need_min=("sst",),
            daytime=True,   # 11-um thermal SST for primary productivity (VGPM)
        ),
        "sst4": dict(
            l2dir_suffix="SST4",
            l3bprod="sst4",
            map_prod="sst4",
            qual_max="1",
            flaguse="LAND,CLDICE,HIGLINT",
            stray_pass=False,
            need_min=("sst4",),
        ),
    },
    "pace": {  # PACE OCI
        "aop": dict(
            # v3.2: hyperspectral Rrs is exploded by l3mapgen into ~178
            # per-wavelength 2-D vars (user decision: keep all of them)
            l2dir_suffix="OC_AOP",
            l2dir_rel="L2_PACE_OCE_V3_2/AOP",
            l3bprod="Rrs,nflh",
            map_all=True,
            qual_max="2",
            flaguse="LAND,CLDICE,HIGLINT",
            stray_pass=False,
            need_min=("nflh",),
        ),
        "bgc": dict(
            # v3.2 core products (user decision: no _unc layers)
            l2dir_suffix="OC_BGC",
            l2dir_rel="L2_PACE_OCE_V3_2/BGC",
            l3bprod="chlor_a,carbon_phyto,pic,poc",
            map_all=True,
            qual_max="2",
            flaguse="LAND,CLDICE,HIGLINT",
            stray_pass=False,
            need_min=("chlor_a", "carbon_phyto", "pic", "poc"),
        ),
    },
    # Sentinel-3 OLCI (OB.DAAC EFR, native 300 m) -> own finer grid:
    # l2bin at Q (250 m bins; 300 m is not a bin option) and l3mapgen at
    # 0.3 km = true 300-m plate carree. OBPG OLCI OC L2 carries chlor_a,
    # Kd_490, aot_865, angstrom and Rrs at 12 bands (400-709 nm); NO nflh,
    # so no ABI layer (STRAYLIGHT_MASK still built from the stray pass).
    "s3a": dict(oc=dict(
        l2dir_suffix="OC",
        l3bprod="chlor_a,Kd_490,Rrs_674,Rrs_560",
        map_prod="chlor_a,Kd_490,Rrs_674,Rrs_560",
        l2bin_res="Q",
        map_res="0.3km",
        qual_max="2",
        flaguse="LAND,CLDICE,HIGLINT",
        stray_pass=True,
        rename={"Kd490": "Kd_490"},   # OLCI alias -> standard name
        need_min=("chlor_a", "Kd_490", "Rrs_674", "Rrs_560", "STRAYLIGHT_MASK"),
    )),
    "s3b": dict(oc=dict(
        l2dir_suffix="OC",
        l3bprod="chlor_a,Kd_490,Rrs_674,Rrs_560",
        map_prod="chlor_a,Kd_490,Rrs_674,Rrs_560",
        l2bin_res="Q",
        map_res="0.3km",
        qual_max="2",
        flaguse="LAND,CLDICE,HIGLINT",
        stray_pass=True,
        rename={"Kd490": "Kd_490"},   # OLCI alias -> standard name
        need_min=("chlor_a", "Kd_490", "Rrs_674", "Rrs_560", "STRAYLIGHT_MASK"),
    )),
    # VIIRS (SNPP / NOAA-20) OC, full GOM + SEUS only. Native 750 m:
    # l2bin at H (0.5-km bins; finer than native so no loss), l3mapgen at
    # 0.75 km = true 750-m plate carree. VIIRS OC L2 has NO nflh -> no ABI.
    "snpp": dict(oc=dict(
        l2dir_suffix="OC",
        l3bprod="chlor_a,Kd_490,Rrs_671,par",
        map_prod="chlor_a,Kd_490,Rrs_671,par",
        l2bin_res="H",
        map_res="0.75km",
        qual_max="2",
        flaguse="LAND,CLDICE,HIGLINT",
        stray_pass=True,
        need_min=("chlor_a", "Kd_490", "Rrs_671", "par", "STRAYLIGHT_MASK"),
    )),
    "japs1": dict(oc=dict(
        l2dir_suffix="OC",
        # JPSS-1 VIIRS M6 centre is 667 nm (SNPP is 671)
        l3bprod="chlor_a,Kd_490,Rrs_667,par",
        map_prod="chlor_a,Kd_490,Rrs_667,par",
        l2bin_res="H",
        map_res="0.75km",
        qual_max="2",
        flaguse="LAND,CLDICE,HIGLINT",
        stray_pass=True,
        need_min=("chlor_a", "Kd_490", "Rrs_667", "par", "STRAYLIGHT_MASK"),
    )),
    # NOTE: no OLCI S3C collections exist on CMR/OB.DAAC yet (checked
    # 2026-11-18); add "s3c" (same spec as s3a/s3b) when they appear.
    # VIIRSJ2 (NOAA-21) exists on CMR (v2025.0) - add "japs2" when wanted.
}


def ocssw(cmd, cwd, logname=None, root=None):
    """Run an OCSSW tool with the proper environment.

    root selects the install: the MODIS root has OCSSW_bash.env (source it);
    the PACE root does not, so OCDATAROOT is set directly (share/ layout)."""
    root = root or OCSSWROOT
    if os.path.exists(os.path.join(root, "OCSSW_bash.env")):
        envcmd = f"source {root}/OCSSW_bash.env"
    else:
        datadir = "share" if os.path.isdir(os.path.join(root, "share")) else "data"
        envcmd = f"export OCDATAROOT={root}/{datadir}"
    full = f"export OCSSWROOT={root}; {envcmd}; {cmd}"
    for attempt in (1, 2):
        r = subprocess.run(["bash", "-c", full], cwd=cwd,
                           capture_output=True, text=True)
        if r.returncode == 0:
            break
        if r.returncode == 110:
            break   # no-data day: a legitimate outcome, not transient
        if attempt == 1:
            log.warning("transient failure (rc=%s) on: %s - retrying in 30s",
                        r.returncode, cmd)
            time.sleep(30)
    if r.returncode != 0:
        sys.stderr.write(r.stdout[-4000:] + "\n" + r.stderr[-4000:] + "\n")
        raise RuntimeError(f"command failed ({r.returncode}): {cmd}")
    if logname:
        with open(logname, "w") as f:
            f.write(r.stdout + r.stderr)
    return r.stdout


def is_night_granule(path, roi_center_lon, date=None):
    """True if the granule's start time is local night over the ROI.

    Local solar hour = UTC hour + lon/15; night = before 06:00 or after
    18:00. Matches the old gpt scheme's SST4 granule selection.
    """
    m = re.match(r".*\.(\d{8})T(\d{2})(\d{2})\d{2}\.", os.path.basename(path))
    if not m:
        return False
    utc_hour = int(m.group(2)) + int(m.group(3)) / 60.0
    local = (utc_hour + roi_center_lon / 15.0) % 24.0
    return local < 6.0 or local >= 18.0


def day_inputs(l2dir, date, product, region="gom", sensor="moda"):
    """L2 files for a date; prefer final over NRT when both exist.

    Legacy MATLAB-flow archives may also hold OBPG-cut variants named
    "...L2.OC.x.nc" (and ".NRT.x.nc"); per canonical granule we keep the
    highest-ranked variant: standard final (2) > .x cut (1) > NRT (0)."""
    ymd = date.replace("-", "")
    suffix = PRODUCTS[sensor][product]["l2dir_suffix"]
    files = sorted(glob.glob(os.path.join(
        l2dir, f"{FILE_PREFIX[sensor]}.{ymd}T*.L2.{suffix}*.nc")))
    canon = {}
    for f in files:
        b = os.path.basename(f)
        key = b.replace(".x.nc", ".nc").replace(".NRT.nc", ".nc")
        rank = 0 if b.endswith(".NRT.nc") else \
            (1 if b.endswith(".x.nc") else 2)
        if key not in canon or rank > canon[key][0]:
            canon[key] = (rank, f)
    out = sorted(f for _, f in canon.values())
    if product == "sst4":
        # SST4 (4-um) is a nighttime product: drop daytime granules over the
        # ROI (same policy as the old gpt scheme)
        lon_c = (REGIONS[region][0] + REGIONS[region][2]) / 2.0
        night = [f for f in out if is_night_granule(f, lon_c)]
        dropped = len(out) - len(night)
        if dropped:
            log.info("sst4: dropped %d daytime granule(s) for %s", dropped, date)
        out = night
    return out


def write_par(path, content):
    with open(path, "w") as f:
        f.write(content)


def bin_and_map(flist, workdir, spec, bounds, tag="main", extra_flaguse="",
                root=None):
    """l2bin -> l3mapgen for one pass; l3b/l3m stay in the workdir.
    Returns (l3m_tmp, l3b_tmp, t_bin, t_map)."""
    root = root or OCSSWROOT
    flaguse = spec["flaguse"] + ("," + extra_flaguse if extra_flaguse else "")
    l3b_tmp = os.path.join(workdir, f"{tag}_l3b.nc")
    l3m_tmp = os.path.join(workdir, f"{tag}_l3m.nc")
    par = os.path.join(workdir, "pass_l2bin.par")
    write_par(par, (
        f"ifile={flist}\n"
        f"resolution={spec.get('l2bin_res', '1')}\n"
        f"l3bprod={spec['l3bprod']}\n"
        f"flaguse={flaguse}\n"
        "prodtype=regional\n"
        f"latnorth={bounds[3]}\nlatsouth={bounds[1]}\n"
        f"loneast={bounds[2]}\nlonwest={bounds[0]}\n"
        "rowgroup=270\n"
        f"qual_max={spec['qual_max']}\n"))
    t0 = time.time()
    ocssw(f"{root}/bin/l2bin par={par} ofile={l3b_tmp}", workdir, root=root)
    t_bin = time.time() - t0
    mpar = os.path.join(workdir, f"{tag}_l3mapgen.par")
    prod_line = "" if spec.get("map_all") else f"product={spec['map_prod']}\n"
    write_par(mpar, (
        "projection=platecarree\n"
        f"resolution={spec.get('map_res', '1km')}\n"
        "interp=area\n"
        "oformat=netcdf4\n"
        f"{prod_line}"
        f"north={bounds[3]}\nsouth={bounds[1]}\n"
        f"east={bounds[2]}\nwest={bounds[0]}\n"))
    t0 = time.time()
    ocssw(f"{root}/bin/l3mapgen par={mpar} ifile={l3b_tmp} ofile={l3m_tmp}",
          workdir, root=root)
    t_map = time.time() - t0

    return l3m_tmp, l3b_tmp, t_bin, t_map


def robust_move(src, dst, attempts=5):
    """Copy to (possibly CIFS) dst with size verification; remove src on success."""
    s_sz = os.path.getsize(src)
    for i in range(attempts):
        try:
            shutil.copy(src, dst)
            if os.path.getsize(dst) == s_sz:
                os.remove(src)
                return
            log.warning("robust_move attempt %d: size mismatch %s (%d != %d)",
                        i + 1, dst, os.path.getsize(dst), s_sz)
        except OSError as exc:
            log.warning("robust_move attempt %d failed for %s: %s", i + 1, dst, exc)
        time.sleep(5)
    raise RuntimeError(f"robust_move failed after {attempts} attempts: {src} -> {dst}")


def postprocess(l3m_main, l3m_stray, final_out, l3b_out=None, spec=None):
    """Build the final daily file from the l3mapgen output.

    Writes a NEW file containing only the wanted variables (variable
    deletion is unreliable in this netCDF4 build, so we never delete),
    verifies it on the local workdir, then moves it to the destination.
    For OC, adds STRAYLIGHT_MASK and ABI layers.
    """
    from netCDF4 import Dataset

    spec = spec or PRODUCTS["moda"]["oc"]
    base = os.path.basename(final_out)
    tmp_final = os.path.join(os.path.dirname(l3m_main), "final_" + base)
    if os.path.exists(tmp_final):
        os.remove(tmp_final)

    clean_valid = None
    if l3m_stray:
        with Dataset(l3m_stray) as ssrc:
            sa = np.asarray(ssrc["chlor_a"][:], dtype="float64")
            sfv = float(ssrc["chlor_a"].getncattr("_FillValue")) \
                if "_FillValue" in ssrc["chlor_a"].ncattrs() else None
            clean_valid = (sa > 0) if sfv is None else (sa != sfv) & (sa > 0)

    with Dataset(l3m_main) as src:
        nlat = len(src.dimensions["lat"])
        nlon = len(src.dimensions["lon"])

        def unpack(v):
            v.set_auto_maskandscale(False)
            a = np.asarray(v[:], dtype="float64")
            if "_FillValue" in v.ncattrs():
                a[a == float(v.getncattr("_FillValue"))] = np.nan
            if "scale_factor" in v.ncattrs() and "add_offset" in v.ncattrs():
                a = a * float(v.getncattr("scale_factor")) \
                    + float(v.getncattr("add_offset"))
            return a

        with Dataset(tmp_final, "w") as out:
            out.createDimension("lat", nlat)
            out.createDimension("lon", nlon)

            # coordinate variables
            for name in ("lat", "lon"):
                sv = src[name]
                fv = np.float32(sv.getncattr("_FillValue")) \
                    if "_FillValue" in sv.ncattrs() else False
                cv = out.createVariable(name, "f4", (name,),
                                        fill_value=fv if fv else False)
                for att in sv.ncattrs():
                    if att == "_FillValue":
                        continue
                    cv.setncattr(att, sv.getncattr(att))
                cv[:] = np.asarray(sv[:])

            # data variables, copied raw (packed) with their attributes
            # (Rrs_547 is NOT copied - it stays in the temp l3m and is only
            # used to compute ABI, matching the old product structure)
            # NOTE: auto-mask/scale is disabled on BOTH ends so the raw
            # packed values are copied verbatim.
            for name, sv in src.variables.items():
                if name in ("lat", "lon") or name in spec.get("drop_vars", ()) \
                        or sv.ndim != 2:
                    continue
                if sv.dimensions != ("lat", "lon"):
                    continue  # skip palette/rgb etc.
                out_name = spec.get("rename", {}).get(name, name)
                fv = sv.getncattr("_FillValue") \
                    if "_FillValue" in sv.ncattrs() else False
                sv.set_auto_maskandscale(False)
                nv = out.createVariable(out_name, sv.dtype, ("lat", "lon"),
                                        zlib=True, complevel=4,
                                        fill_value=fv if fv is not None else False)
                nv.set_auto_maskandscale(False)
                for att in sv.ncattrs():
                    if att == "_FillValue":
                        continue
                    nv.setncattr(att, sv.getncattr(att))
                nv[:] = np.asarray(sv[:])

            # OC extras
            if clean_valid is not None and "chlor_a" in src.variables:
                chl_raw = np.asarray(src["chlor_a"][:])
                cfv = float(src["chlor_a"].getncattr("_FillValue")) \
                    if "_FillValue" in src["chlor_a"].ncattrs() else None
                main_valid = (chl_raw > 0) if cfv is None else \
                    (chl_raw != cfv) & (chl_raw > 0)
                mask = np.where(main_valid & ~clean_valid, 1.0, 0.0).astype("float32")
                mv = out.createVariable("STRAYLIGHT_MASK", "f4", ("lat", "lon"),
                                        zlib=True, complevel=4,
                                        fill_value=np.float32(-32767.0))
                mv.long_name = "Bins filled only by straylight-flagged observations"
                mv.units = "1"
                mv.comment = ("1 = this bin has data only because STRAYLIGHT-"
                              "flagged observations were retained")
                mv[:] = mask

                green = spec.get("abi_green", "Rrs_547")
                if "nflh" in src.variables and green in src.variables:
                    nflh = unpack(src["nflh"])
                    rrsgreen = unpack(src[green])
                    with np.errstate(divide="ignore", invalid="ignore"):
                        abi = nflh / (1.0 + (rrsgreen - 0.0015) * 80.0)
                    abi[(abi <= -0.5) | (abi >= 100.0)] = np.nan
                    av = out.createVariable("ABI", "f4", ("lat", "lon"),
                                            zlib=True, complevel=4,
                                            fill_value=np.float32(-32767.0))
                    av.long_name = "Algal Bloom Index (Hu and Feng 2016)"
                    av.units = "1"
                    av[:] = np.where(np.isfinite(abi), abi, np.float32(-32767.0))

            # global attributes from the source file
            skip = {"title", "product_name", "id", "history"}
            for att in src.ncattrs():
                if att not in skip:
                    out.setncattr(att, src.getncattr(att))
            out.title = base
            out.product_name = base
            out.id = "L3//" + base
            out.history = "(OC_PROCESS_vPY) l2bin+l3mapgen (OCSSW); inputs: " + \
                "; ".join(sorted(os.path.basename(f) for f in
                                 open(os.path.join(os.path.dirname(l3m_main),
                                                   "flist.txt")).read().split()))

    need = set(spec.get("need_min", ())) | {"lat", "lon"}
    if not verify_final(tmp_final, expected_name=base, need=need):
        raise RuntimeError(f"post-verification failed: {tmp_final}")
    robust_move(tmp_final, final_out)


def verify_final(final_out, expected_name=None, need=None):
    """Confirm the finished daily file is CF/ERDDAP-clean; retry-safe.

    Returns True/False; failures are logged but the caller decides policy.
    """
    from netCDF4 import Dataset
    import xarray as xr
    need = need or {"chlor_a", "Kd_490", "Rrs_667", "nflh", "par",
                    "STRAYLIGHT_MASK", "ABI", "lat", "lon"}
    junk = {"palette", "rgb", "eightbitcolor"}
    exp_name = expected_name or os.path.basename(final_out)
    for attempt in range(3):
        try:
            with Dataset(final_out) as ds:
                have = set(ds.variables)
                name_ok = ds.product_name == exp_name \
                    if "product_name" in ds.ncattrs() else False
                # structural check: every 2-D var must sit on (lat, lon) -
                # catches broken dimension scales from non-netCDF edits
                struct_ok = True
                for k, v in ds.variables.items():
                    if v.ndim == 2 and v.dimensions != ("lat", "lon"):
                        struct_ok = False
            d = xr.open_dataset(final_out, engine="netcdf4")
            xr_ok = need <= (set(d.data_vars) | set(d.coords))
            d.close()
            if have >= need and name_ok and struct_ok and xr_ok \
                    and not (have & junk):
                return True
        except Exception as exc:
            log.warning("verify attempt %d failed for %s: %s",
                        attempt + 1, final_out, exc)
        time.sleep(3)
        try:
            with Dataset(final_out, "a") as ds:
                for j in (set(ds.variables) & junk):
                    del ds.variables[j]
                if "product_name" not in ds.ncattrs() or \
                        ds.getncattr("product_name") != exp_name:
                    ds.setncattr("product_name", exp_name)
                    ds.setncattr("title", exp_name)
        except Exception as exc:
            log.warning("verify cleanup pass failed for %s: %s", final_out, exc)
    return False


def unpack_from(h5file, name):
    ds = h5file[name]
    a = ds[()].astype("float64")
    if "_FillValue" in ds.attrs:
        fv = float(np.asarray(ds.attrs["_FillValue"]).ravel()[0])
        a[a == fv] = np.nan
    if "scale_factor" in ds.attrs and "add_offset" in ds.attrs:
        sf = float(np.asarray(ds.attrs["scale_factor"]).ravel()[0])
        ao = float(np.asarray(ds.attrs["add_offset"]).ravel()[0])
        a = a * sf + ao
    return a


def process_day(date, region, sensor, product, dry_run=False, keep_l3b=False):
    spec = PRODUCTS[sensor][product]
    need = set(spec.get("need_min", ())) | {"lat", "lon"}
    bounds = REGIONS[region]
    prefix = SENSOR_PREFIX[sensor]
    ymd = date.replace("-", "")
    roi = region.upper()

    if "l2dir_rel" in spec:
        l2dir = os.path.join(DATA_ROOT, region, spec["l2dir_rel"])
    else:
        # legacy MATLAB-flow VIIRS archives in seus use their own dir names
        l2base = L2DIR_OVERRIDE.get((region, sensor), f"L2_{sensor}_r2022")
        l2dir = os.path.join(DATA_ROOT, region, l2base, spec["l2dir_suffix"])
    l3bdir = os.path.join(DATA_ROOT, region, f"L3b_1D_{sensor}_v2", spec["l2dir_suffix"])
    l3mdir = os.path.join(DATA_ROOT, region, f"L3_1D_{sensor}_v2", spec["l2dir_suffix"])
    if keep_l3b:
        os.makedirs(l3bdir, exist_ok=True)
    os.makedirs(l3mdir, exist_ok=True)
    workdir = os.environ.get("L3_WORKDIR", "/tmp/l3tmp")
    os.makedirs(workdir, exist_ok=True)

    out_name = f"{prefix}{ymd}_{roi}_{spec['l2dir_suffix']}_1D.nc"
    l3b_out = os.path.join(l3bdir, out_name)
    l3m_out = os.path.join(l3mdir, out_name)

    files = day_inputs(l2dir, date, product, region=region, sensor=sensor)
    if not files:
        return dict(date=date, n_in=0, status="no-inputs", secs=0.0)
    if dry_run:
        return dict(date=date, n_in=len(files), status="dry-run", secs=0.0)
    if os.path.exists(l3m_out):
        if verify_final(l3m_out, need=need):
            return dict(date=date, n_in=len(files), status="exists", secs=0.0,
                        out=l3m_out)
        try:
            os.remove(l3m_out)
        except OSError:
            return dict(date=date, n_in=len(files), status="locked-existing",
                        secs=0.0, out=l3m_out)

    flist = os.path.join(workdir, "flist.txt")
    with open(flist, "w") as f:
        f.write("\n".join(files) + "\n")

    t0 = time.time()
    try:
        l3m_main, l3b_main, t_bin1, t_map1 = bin_and_map(
            flist, workdir, spec, bounds, tag="main",
            root=SENSOR_OCSSW[sensor])
        l3m_stray = l3b_stray = None
        t_bin2 = t_map2 = 0.0
        if spec.get("stray_pass"):
            l3m_stray, l3b_stray, t_bin2, t_map2 = bin_and_map(
                flist, workdir, spec, bounds, tag="stray",
                extra_flaguse="STRAYLIGHT", root=SENSOR_OCSSW[sensor])
    except RuntimeError as exc:
        if "returncode 110" in str(exc) or "110" in str(exc):
            return dict(date=date, n_in=len(files), status="no-data", secs=0.0)
        raise
    postprocess(l3m_main, l3m_stray, l3m_out, l3b_out, spec=spec)
    if l3m_stray:
        os.remove(l3m_stray)
        os.remove(l3b_stray)
    with h5py.File(l3b_main, "r") as f:
        first_prod = spec["l3bprod"].split(",")[0]
        n_bins = int(f[f"level-3_binned_data/{first_prod}"].shape[0]) \
            if first_prod in f["level-3_binned_data"] else -1
    if keep_l3b:
        robust_move(l3b_main, l3b_out)
    else:
        os.remove(l3b_main)
    secs = time.time() - t0
    return dict(date=date, n_in=len(files), n_bins=n_bins, status="ok",
                secs=secs, bin_s=round(t_bin1 + t_bin2, 1),
                map_s=round(t_map1 + t_map2, 1), out=l3m_out,
                size_mb=round(os.path.getsize(l3m_out) / 1e6, 1))


def main(argv=None):
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--region", default="gom", choices=sorted(REGIONS))
    ap.add_argument("--sensor", default="moda",
                    choices=sorted(SENSOR_OCSSW))  # grows as L2 archives land
    ap.add_argument("--product", default="oc",
                    choices=sorted({p for s in PRODUCTS.values()
                                    for p in s}))
    ap.add_argument("--date", help="single date YYYY-MM-DD")
    ap.add_argument("--start", help="range start YYYY-MM-DD")
    ap.add_argument("--end", help="range end YYYY-MM-DD (inclusive)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--keep-l3b", action="store_true",
                    help="archive the intermediate daily L3b (default: deleted)")
    args = ap.parse_args(argv)
    if args.product not in PRODUCTS[args.sensor]:
        ap.error(f"sensor {args.sensor} has no product '{args.product}' "
                 f"(has: {sorted(PRODUCTS[args.sensor])})")

    if args.date:
        dates = [args.date]
    elif args.start and args.end:
        from datetime import date as D, timedelta
        d0 = D.fromisoformat(args.start)
        d1 = D.fromisoformat(args.end)
        dates = [(d0 + timedelta(days=i)).isoformat()
                 for i in range((d1 - d0).days + 1)]
    else:
        ap.error("give --date or --start/--end")

    rows = []
    for d in dates:
        r = process_day(d, args.region, args.sensor, args.product,
                        dry_run=args.dry_run, keep_l3b=args.keep_l3b)
        rows.append(r)
        print(f"{r['date']}  n_in={r['n_in']:>3}  bins={r.get('n_bins', '-'):>7}  "
              f"status={r['status']:>10}  {r['secs']:6.1f}s  "
              f"size={r.get('size_mb', '-')}MB  {r.get('out', '')}", flush=True)

    ok = [r for r in rows if r["status"] == "ok"]
    if ok:
        secs = [r["secs"] for r in ok]
        print(f"\ndone: {len(ok)} days built, "
              f"{sum(r['status'] == 'no-inputs' for r in rows)} without inputs, "
              f"mean {np.mean(secs):.1f}s/day (bin {np.mean([r.get('bin_s', 0) for r in ok]):.1f}s, "
              f"map {np.mean([r.get('map_s', 0) for r in ok]):.1f}s)")


if __name__ == "__main__":
    main()
