#!/usr/bin/env python3
"""
make_daily_l3.py - Stage 2: GOM daily L3 ocean color (new scheme),
MODIS-Aqua (default) or VIIRS-SNPP (--sensor vsnpp; config.OC_DAILY).
VIIRS: "main" pass (chlor_a Kd_490 Rrs_671 par) + "par" pass, no nflh/ABI.

Per UTC day:
  1. inputs   one L2 OC file per granule (final > OBPG-cut .x > NRT) from
              the LOCAL mirror of the shared L2 dirs (/mnt/bay3, see
              sync_l2_local.py). Unreadable files are skipped and recorded.
  2. passes   l2bin (flaguse LAND,CLDICE,HIGLINT, area_weighting=3, 1 km)
              -> l3mapgen 1-km plate carree, interp=area. Two passes because
              l2bin drops pixels from every product of a pass when some are
              invalid: "main" = chlor_a Kd_490 Rrs_667 par; "flh" = nflh +
              Rrs_547 (Rrs_547 only feeds ABI).
     "par" = par alone with NASA's L3 PAR mask (LAND,NAVFAIL,FILTER,
              HIGLINT; no CLDICE): all-sky PAR, which is what the file keeps
              (user 2026-12-17, for NPP; "main" still bins par so the other
              bands keep the same pixel set).
  3. stray    chlor_a again with STRAYLIGHT added to the mask.
              STRAYLIGHT_MASK: 0 clean (same value), 1 mixed (value differs),
              2 straylight only (no clean value), -1 no data.
  4. output   A<yyyymmdd>_GOM_OC_1D.nc written to the SSD working copy
              (/mnt/bay3) and the local master (/mnt/bay4), each via
              <name>.part + rename. Input list stored in the file.
  5. publish  best-effort copy to /srv/pgs (remote share, may be down).
              A failure there does not fail the day: it is marked
              "publish pending" and publish_pgs.py catches up later.

A day is skipped when its recorded input list is unchanged; it is rebuilt
when the list changes (NRT -> final, late granules). Days with no valid
pixels are recorded as "empty" so they are not retried every run.

Clim/anom layers are NOT in these files yet: they need the climatologies
(stage 4). Daily files will be rewritten whole once those exist.

Usage:
  python3 moda/make_daily_l3.py --dates 2025-06-05
  python3 moda/make_daily_l3.py --start 2002-07-04 --end 2026-12-06 \
      --workers 12 --newest-first
  python3 moda/make_daily_l3.py --start 2002-07-04 --end 2026-12-16 \
      --workers 20 --par-only      # one-off: all-sky par into existing files
"""
import argparse
import concurrent.futures as cf
import datetime as dt
import fcntl
import glob
import json
import logging
import os
import shutil
import subprocess
import sys
import time

import numpy as np
from netCDF4 import Dataset

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C  # noqa: E402

log = logging.getLogger("daily_l3")
P = None          # sensor profile (config.OC_DAILY[sensor]); set by configure()


def configure(sensor):
    """Select the sensor profile (before worker processes are forked)."""
    global P
    P = C.OC_DAILY[sensor]


configure("moda")


def out_name(ymd):
    return f"{P['letter']}{ymd}_GOM_OC_1D.nc"


# ---------------------------------------------------------------- inputs
def day_inputs(ymd):
    """One file per granule: standard final > OBPG-cut .x > NRT."""
    best = {}
    for d in P["l2_dirs"]:
        for f in glob.glob(f"{d}/{P['prefix']}.{ymd}T*.L2.OC*.nc"):
            b = os.path.basename(f)
            if b.endswith(".part"):
                continue
            key = b.split(".L2.")[0]
            rank = 0 if ".NRT." in b else (1 if b.endswith(".x.nc") else 2)
            if key not in best or rank > best[key][0]:
                best[key] = (rank, f)
    return sorted(f for _, f in best.values())


def check_inputs(files):
    """Split into (readable, bad) - bad = cannot be opened as netCDF/HDF5
    (e.g. truncated subscription downloads)."""
    good, bad = [], []
    for f in files:
        try:
            with Dataset(f) as ds:
                ds["geophysical_data"]["chlor_a"].shape
            good.append(f)
        except Exception:  # noqa: BLE001
            bad.append(f"{os.path.basename(f)}:{os.path.getsize(f)}")
    return good, bad


# ---------------------------------------------------------------- OCSSW
def ocssw(prog, par, cwd):
    env = dict(os.environ, OCSSWROOT=C.OCSSWROOT, OCDATAROOT=C.OCDATAROOT)
    p = subprocess.run([f"{C.OCSSWROOT}/bin/{prog}", f"par={par}"], cwd=cwd,
                       env=env, capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr


class EmptyDay(Exception):
    pass


def bin_and_map(flist, work, tag, flaguse, prods, aw=None):
    l3b, l3m = f"{work}/{tag}_l3b.nc", f"{work}/{tag}_l3m.nc"
    with open(f"{work}/{tag}_l2bin.par", "w") as f:
        f.write(f"ifile={flist}\nofile={l3b}\nresolution=1\n"
                f"l3bprod={C.l3bprod(prods)}\nflaguse={flaguse}\n"
                f"area_weighting={aw or P['area_weighting']}\nprodtype=regional\n"
                f"latnorth={C.BOX['north']}\nlatsouth={C.BOX['south']}\n"
                f"loneast={C.BOX['east']}\nlonwest={C.BOX['west']}\n")
    rc, out = ocssw("l2bin", f"{tag}_l2bin.par", work)
    with open(f"{work}/{tag}_l2bin.log", "w") as f:
        f.write(out)
    if rc != 0 or not os.path.exists(l3b):
        if rc == 110 or "no valid" in out.lower() or "no bins" in out.lower():
            raise EmptyDay(f"{tag}: l2bin found no valid data (rc={rc})")
        raise RuntimeError(f"{tag} l2bin rc={rc}: {out[-1500:]}")
    with open(f"{work}/{tag}_l3mapgen.par", "w") as f:
        f.write(f"ifile={l3b}\nofile={l3m}\nprojection=platecarree\n"
                f"resolution={C.MAP_RESOLUTION}\ninterp=area\noformat=netcdf4\n"
                f"product={','.join(prods)}\n"
                f"north={C.BOX['north']}\nsouth={C.BOX['south']}\n"
                f"east={C.BOX['east']}\nwest={C.BOX['west']}\n")
    rc, out = ocssw("l3mapgen", f"{tag}_l3mapgen.par", work)
    with open(f"{work}/{tag}_l3mapgen.log", "w") as f:
        f.write(out)
    if rc != 0 or not os.path.exists(l3m):
        if rc == 110 or "no valid" in out.lower():
            raise EmptyDay(f"{tag}: l3mapgen found no valid data (rc={rc})")
        raise RuntimeError(f"{tag} l3mapgen rc={rc}: {out[-1500:]}")
    return l3m


def read_var(ds, name):
    """Float array, fill -> NaN. nflh is read without the valid_min/valid_max
    cut (files from before 2027-01-01 carry valid_min -32766; negative nflh is
    now excluded at L2, see config.L2BIN_RANGE)."""
    v = ds[name]
    if name != "nflh":
        return np.ma.filled(v[:].astype("f8"), np.nan)
    v.set_auto_maskandscale(False)
    raw = v[:]
    out = raw.astype("f8") * float(getattr(v, "scale_factor", 1.0)) \
        + float(getattr(v, "add_offset", 0.0))
    if hasattr(v, "_FillValue"):
        out[raw == v._FillValue] = np.nan
    v.set_auto_maskandscale(True)
    return out


def calc_abi(nflh, g):
    with np.errstate(invalid="ignore", divide="ignore"):
        abi = nflh / (1.0 + (g - 0.0015) * 80.0)
    abi[(abi <= -0.5) | (abi >= 100.0)] = np.nan
    return abi


# ---------------------------------------------------------------- output
def write_daily(path, l3ms, stray, abi, ymd, inputs):
    """Write the daily file fresh (to <path>.part, then rename).
    l3ms: {pass tag: l3m path}; products are copied packed, unchanged."""
    tmp = path + ".part"
    if os.path.exists(tmp):
        os.remove(tmp)
    srcs = {t: Dataset(f) for t, f in l3ms.items() if f is not None}
    src_of = {p: srcs[t] for t, prods in P["bin_groups"].items() for p in prods
              if t in srcs}
    with Dataset(tmp, "w", format="NETCDF4") as out:
        src = srcs["main"]
        ny, nx = len(src.dimensions["lat"]), len(src.dimensions["lon"])
        for t, d in srcs.items():          # all passes must share the grid
            if (len(d.dimensions["lat"]), len(d.dimensions["lon"])) != (ny, nx):
                raise RuntimeError(f"grid mismatch in pass {t}")
        out.createDimension("lat", ny)
        out.createDimension("lon", nx)
        for v in ("lat", "lon"):
            o = out.createVariable(v, "f4", (v,))
            o.setncatts({k: src[v].getncattr(k) for k in src[v].ncattrs()
                         if k != "_FillValue"})
            o[:] = src[v][:]
        for p in P["products"]:
            if p not in src_of:              # pass had no valid data
                write_empty_band(out, p)
                continue
            s = src_of[p][p]
            fill = s.getncattr("_FillValue") if "_FillValue" in s.ncattrs() else None
            o = out.createVariable(p, s.dtype, ("lat", "lon"), zlib=True,
                                   complevel=4, shuffle=True, fill_value=fill)
            o.setncatts({k: s.getncattr(k) for k in s.ncattrs()
                         if k != "_FillValue"})
            s.set_auto_maskandscale(False)
            o.set_auto_maskandscale(False)
            o[:] = s[:]                      # copy packed values unchanged
            if p == "par" and "par" in srcs:
                o.comment = C.PAR_COMMENT
            if p == "nflh":
                o.valid_min = np.int16(C.NFLH_VALID_MIN)
                o.comment = C.FLH_COMMENT
        if P["abi"]:
            a = out.createVariable("ABI", "f4", ("lat", "lon"), zlib=True,
                                   complevel=4, shuffle=True, fill_value=np.float32(-32767.0))
            a.long_name = "Algal Bloom Index"
            a.units = "W m^-2 um^-1 sr^-1"
            a.comment = ABI_COMMENT
            a[:] = np.where(np.isfinite(abi), abi, -32767.0).astype("f4")
        m = out.createVariable("STRAYLIGHT_MASK", "i1", ("lat", "lon"), zlib=True,
                               complevel=4, shuffle=True, fill_value=np.int8(-1))
        m.long_name = "Straylight contamination mask (IMaRS, non-standard)"
        m.flag_values = np.array([0, 1, 2], "i1")
        m.flag_meanings = "clean mixed straylight_only"
        m.valid_range = np.array([0, 2], "i1")
        m.comment = C.STRAY_DESCRIPTION
        m.method = C.STRAY_METHOD.replace(
            "Both use area_weighting=3,",
            f"Both use area_weighting={P['area_weighting']},")
        m.recommended_use = C.STRAY_USE
        m.source_flag = ("OBPG L2 l2_flags bit STRAYLIGHT (probable stray-light "
                         "contamination, typically pixels adjacent to clouds "
                         "or bright targets)")
        m[:] = stray
        for d in srcs.values():
            d.close()
        day = dt.datetime.strptime(ymd, "%Y%m%d")
        out.setncatts(dict(
            title=f"{P['name']} daily L3 ocean color, {C.REGION}",
            pipeline_version=C.PIPELINE_VERSION,
            date=day.strftime("%Y-%m-%d"),
            time_coverage_start=day.strftime("%Y-%m-%dT00:00:00Z"),
            time_coverage_end=day.strftime("%Y-%m-%dT23:59:59Z"),
            l2bin_flaguse=C.FLAGUSE,
            l2bin_flaguse_par=C.PAR_FLAGUSE,
            l2bin_flaguse_flh=C.FLH_FLAGUSE,
            l2bin_range_flh=C.L2BIN_RANGE["nflh"],
            l2bin_area_weighting=np.int32(P["area_weighting"]),
            l2bin_pass_groups="; ".join(f"{t}: {','.join(v)}"
                                        for t, v in P["bin_groups"].items()),
            straylight_mask_note=("STRAYLIGHT_MASK is not a standard NASA/OBPG "
                                  "product. Product bands are NOT straylight-"
                                  "masked; see the STRAYLIGHT_MASK variable "
                                  "attributes (comment, method, recommended_use)."),
            l3mapgen="platecarree 1km interp=area",
            ocssw_root=C.OCSSWROOT,
            input_granules="\n".join(os.path.basename(f) for f in inputs),
            n_input_granules=np.int32(len(inputs)),
            date_created=dt.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
            institution="USF IMaRS",
        ))
        empty = [t for t, f in l3ms.items() if f is None]
        if empty:
            out.empty_bin_passes = ", ".join(
                f"{t} ({','.join(P['bin_groups'][t])})" for t in empty)
            out.empty_bin_passes_note = (
                "l2bin found no valid pixels for these products on this day "
                "(e.g. a single edge-of-swath granule); their bands, and ABI, "
                "are all _FillValue.")
    # read-back check
    with Dataset(tmp) as ds:
        for p in P["products"] + (["ABI"] if P["abi"] else []) + ["STRAYLIGHT_MASK"]:
            ds[p][0, 0]
    os.replace(tmp, path)


# Band layout used when a bin pass is empty (same packing as OCSSW 8.2.3
# l3mapgen output, so every daily file has identical variables/types).
EMPTY_BAND = {
    "nflh": dict(dtype="i2", fill=np.int16(-32767), attrs=dict(
        long_name="Normalized Fluorescence Line Height",
        scale_factor=np.float32(8.5e-05), add_offset=np.float32(2.25),
        units="W m^-2 um^-1 sr^-1",
        valid_min=np.int16(C.NFLH_VALID_MIN), valid_max=np.int16(32352))),
}

ABI_COMMENT = ("ABI = nflh / (1 + (Rrs_547 - 0.0015) * 80) (Hu and Feng 2016); "
               "nflh and Rrs_547 from the flh pass (NASA's L3 FLH mask, see "
               "nflh:comment). Values <= -0.5 or >= 100 set to fill.")


def write_empty_band(out, p):
    """All-fill band for a product whose bin pass had no valid data."""
    if p not in EMPTY_BAND:
        raise RuntimeError(f"no empty-band layout for {p}")
    e = EMPTY_BAND[p]
    o = out.createVariable(p, e["dtype"], ("lat", "lon"), zlib=True,
                           complevel=4, shuffle=True, fill_value=e["fill"])
    o.setncatts(e["attrs"])
    o.comment = "No valid data on this day (empty l2bin pass)."
    o.set_auto_maskandscale(False)
    o[:] = e["fill"]


def copy_atomic(src, dst):
    tmp = dst + ".part"
    shutil.copyfile(src, tmp)
    if os.path.getsize(tmp) != os.path.getsize(src):
        os.remove(tmp)
        raise RuntimeError(f"size mismatch copying to {dst}")
    os.replace(tmp, dst)


def publish(src, name):
    """Best-effort copy to /srv/pgs; never fails the day."""
    try:
        if not C.pgs_ok():
            return False
        os.makedirs(P["pgs"], exist_ok=True)
        copy_atomic(src, f"{P['pgs']}/{name}")
        return True
    except OSError as e:
        log.warning("publish to pgs failed for %s: %s", name, e)
        return False


# ---------------------------------------------------------------- one day
def state_path(ymd):
    return f"{P['state']}/{P['letter']}{ymd}.json"


def needs_build(ymd, inputs, bad, force=False):
    if not inputs:
        return False, "no-inputs"
    if force:
        return True, "forced"
    try:
        with open(state_path(ymd)) as f:
            st = json.load(f)
    except (OSError, ValueError):
        return True, "new"
    names = [os.path.basename(f) for f in inputs]
    if st.get("inputs") != names or st.get("bad_inputs", []) != bad:
        return True, "inputs-changed"
    if st.get("status") == "ok" and not (
            os.path.exists(f"{P['master']}/{out_name(ymd)}") and
            os.path.exists(f"{P['fast']}/{out_name(ymd)}")):
        return True, "output-missing"
    if st.get("status") == "failed":
        return True, "retry-failed"
    return False, st.get("status", "?")


def build_day(ymd, force=False):
    t0 = time.time()
    inputs, bad = check_inputs(day_inputs(ymd))
    need, why = needs_build(ymd, inputs, bad, force)
    if not need:
        return dict(date=ymd, status="skip", reason=why)
    work = f"{C.SCRATCH_ROOT}/{P['letter']}{ymd}_{os.getpid()}"
    C.safe_rmtree(work)
    os.makedirs(work)
    st = dict(date=ymd, reason=why, inputs=[os.path.basename(f) for f in inputs],
              bad_inputs=bad, pipeline_version=C.PIPELINE_VERSION)
    try:
        flist = f"{work}/flist.txt"
        with open(flist, "w") as f:
            f.write("\n".join(inputs) + "\n")
        l3ms = {"main": bin_and_map(flist, work, "main", C.FLAGUSE,
                                    P["bin_groups"]["main"])}
        if "flh" in P["bin_groups"]:
            try:
                l3ms["flh"] = bin_and_map(flist, work, "flh", C.FLH_FLAGUSE,
                                          P["bin_groups"]["flh"])
            except EmptyDay:
                l3ms["flh"] = None
        if "par" in P["bin_groups"]:          # all-sky PAR (C.PAR_FLAGUSE)
            try:
                l3ms["par"] = bin_and_map(flist, work, "par", C.PAR_FLAGUSE,
                                          P["bin_groups"]["par"],
                                          aw=P.get("par_area_weighting"))
            except EmptyDay:
                l3ms["par"] = None
        try:
            strayl3m = bin_and_map(flist, work, "stray", C.FLAGUSE + ",STRAYLIGHT",
                                   [C.STRAY_PRODUCT])
        except EmptyDay:
            strayl3m = None                  # every valid cell had straylight
        with Dataset(l3ms["main"]) as ds:
            chl = read_var(ds, "chlor_a")
        if not P["abi"]:
            nflh = g = np.full_like(chl, np.nan)
        elif l3ms["flh"] is None:            # e.g. 2020-09-02: 1 edge granule
            log.warning("%s: flh pass empty; nflh/ABI written as fill", ymd)
            nflh = g = np.full_like(chl, np.nan)
        else:
            with Dataset(l3ms["flh"]) as ds:
                nflh, g = read_var(ds, "nflh"), read_var(ds, "Rrs_547")
        valid = np.isfinite(chl)
        if strayl3m:
            with Dataset(strayl3m) as ds:
                chl2 = read_var(ds, "chlor_a")
        else:
            chl2 = np.full_like(chl, np.nan)
        has_clean = np.isfinite(chl2)
        with np.errstate(invalid="ignore"):
            same = has_clean & (np.abs(chl2 - chl) <= 1e-5 * np.abs(chl))
        stray = np.full(chl.shape, C.STRAY_NODATA, "i1")
        stray[valid & ~has_clean] = C.STRAY_ONLY
        stray[valid & has_clean & ~same] = C.STRAY_MIXED
        stray[valid & same] = C.STRAY_CLEAN
        abi = calc_abi(nflh, g)

        name = out_name(ymd)
        fast = f"{P['fast']}/{name}"
        write_daily(fast, l3ms, stray, abi, ymd, inputs)
        copy_atomic(fast, f"{P['master']}/{name}")
        st["published"] = publish(fast, name)
        st.update(status="ok", n_valid_chl=int(valid.sum()),
                  n_stray_mixed=int((stray == C.STRAY_MIXED).sum()),
                  n_stray_only=int((stray == C.STRAY_ONLY).sum()),
                  empty_passes=[t for t, f in l3ms.items() if f is None])
        if "par" in P["bin_groups"]:
            st["par_pass"] = C.PAR_FLAGUSE
        if "flh" in P["bin_groups"]:
            st["flh_pass"] = C.FLH_PASS_ID
    except EmptyDay as e:
        st.update(status="empty", note=str(e))
    except Exception as e:  # noqa: BLE001 - recorded, retried next run
        st.update(status="failed", error=str(e)[-2000:])
        keep = f"{C.SCRATCH_ROOT}/failed_{P['letter']}{ymd}"
        C.safe_rmtree(keep)
        shutil.move(work, keep)              # keep logs for inspection
    finally:
        C.safe_rmtree(work)
    st["seconds"] = round(time.time() - t0, 1)
    st["finished"] = dt.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
    tmp = state_path(ymd) + ".part"
    with open(tmp, "w") as f:
        json.dump(st, f, indent=1)
    os.replace(tmp, state_path(ymd))
    return st


# ---------------------------------------------------------------- PAR-only update
def write_par_update(src_path, out_path, par_l3m):
    """Fresh copy of a daily file with par replaced by the all-sky pass
    (packed values copied unchanged); everything else copied as stored.
    par_l3m None = the par pass was empty: par written as all fill."""
    tmp = out_path + ".part"
    if os.path.exists(tmp):
        os.remove(tmp)
    with Dataset(src_path) as src, Dataset(tmp, "w", format="NETCDF4") as out:
        new = Dataset(par_l3m) if par_l3m else None
        for name, dim in src.dimensions.items():
            out.createDimension(name, len(dim))
        for name, v in src.variables.items():
            att = {k: v.getncattr(k) for k in v.ncattrs()}
            fill = att.pop("_FillValue", None)
            o = out.createVariable(name, v.dtype, v.dimensions, zlib=True,
                                   complevel=4, shuffle=True, fill_value=fill)
            v.set_auto_maskandscale(False)
            o.set_auto_maskandscale(False)
            if name != "par":
                o.setncatts(att)
                o[:] = v[:]
                continue
            att["comment"] = C.PAR_COMMENT
            o.setncatts(att)
            if new is None:
                o[:] = fill
                continue
            n = new["par"]
            for k in ("scale_factor", "add_offset", "_FillValue"):
                if not np.array_equal(n.getncattr(k), v.getncattr(k)):
                    raise RuntimeError(f"par packing differs ({k})")
            if (len(new.dimensions["lat"]), len(new.dimensions["lon"])) != v.shape:
                raise RuntimeError("par pass grid differs")
            n.set_auto_maskandscale(False)
            o[:] = n[:]
        g = {k: src.getncattr(k) for k in src.ncattrs()}
        g.update(l2bin_flaguse_par=C.PAR_FLAGUSE,
                 l2bin_pass_groups="; ".join(
                     f"{t}: {','.join(v)}" for t, v in P["bin_groups"].items()),
                 par_updated=dt.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
                 par_updated_note=(
                     "par replaced by the all-sky pass (make_daily_l3.py "
                     "--par-only); other bands unchanged. par_clim/par_anom "
                     "are recomputed by add_anomalies.py."))
        out.setncatts(g)
        if new is not None:
            new.close()
    with Dataset(tmp) as ds:                       # read-back check
        for name in ds.variables:
            ds[name][(0,) * ds[name].ndim]
    os.replace(tmp, out_path)


def patch_par(ymd, force=False):
    """Re-bin par only (C.PAR_FLAGUSE) and update an existing daily file.
    Only for days built OK from the same inputs; others need a normal build."""
    t0 = time.time()
    name = out_name(ymd)
    fast = f"{P['fast']}/{name}"
    try:
        with open(state_path(ymd)) as f:
            st = json.load(f)
    except (OSError, ValueError):
        return dict(date=ymd, status="skip", reason="no-state")
    if st.get("status") != "ok" or not os.path.exists(fast):
        return dict(date=ymd, status="skip", reason=f"status-{st.get('status')}")
    if st.get("par_pass") == C.PAR_FLAGUSE and not force:
        return dict(date=ymd, status="skip", reason="par-current")
    inputs, bad = check_inputs(day_inputs(ymd))
    if [os.path.basename(f) for f in inputs] != st.get("inputs"):
        return dict(date=ymd, status="skip", reason="inputs-changed (needs full build)")
    work = f"{C.SCRATCH_ROOT}/par_{P['letter']}{ymd}_{os.getpid()}"
    C.safe_rmtree(work)
    os.makedirs(work)
    res = dict(date=ymd)
    try:
        flist = f"{work}/flist.txt"
        with open(flist, "w") as f:
            f.write("\n".join(inputs) + "\n")
        try:
            l3m = bin_and_map(flist, work, "par", C.PAR_FLAGUSE, ["par"],
                              aw=P.get("par_area_weighting"))
        except EmptyDay:
            l3m = None
        write_par_update(fast, fast, l3m)          # fast.part -> rename (src closed first)
        copy_atomic(fast, f"{P['master']}/{name}")
        st["published"] = publish(fast, name)
        st.update(par_pass=C.PAR_FLAGUSE, par_empty=l3m is None,
                  par_updated=dt.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"))
        tmp = state_path(ymd) + ".part"
        with open(tmp, "w") as f:
            json.dump(st, f, indent=1)
        os.replace(tmp, state_path(ymd))
        res.update(status="ok", published=st["published"])
    except Exception as e:  # noqa: BLE001 - day left as it was
        res.update(status="failed", error=str(e)[-2000:])
    finally:
        C.safe_rmtree(work)
    res["seconds"] = round(time.time() - t0, 1)
    return res


# ---------------------------------------------------------------- nflh-only update
def write_flh_update(src_path, out_path, flh_l3m):
    """Fresh copy of a daily file with nflh (packed values copied from the
    flh pass) and ABI replaced; everything else copied as stored.
    flh_l3m None = the flh pass was empty: nflh and ABI written as fill."""
    tmp = out_path + ".part"
    if os.path.exists(tmp):
        os.remove(tmp)
    with Dataset(src_path) as src, Dataset(tmp, "w", format="NETCDF4") as out:
        new = Dataset(flh_l3m) if flh_l3m else None
        if new is not None:
            if (len(new.dimensions["lat"]), len(new.dimensions["lon"])) != src["nflh"].shape:
                raise RuntimeError("flh pass grid differs")
            abi = calc_abi(read_var(new, "nflh"), read_var(new, "Rrs_547"))
        for name, dim in src.dimensions.items():
            out.createDimension(name, len(dim))
        for name, v in src.variables.items():
            att = {k: v.getncattr(k) for k in v.ncattrs()}
            fill = att.pop("_FillValue", None)
            o = out.createVariable(name, v.dtype, v.dimensions, zlib=True,
                                   complevel=4, shuffle=True, fill_value=fill)
            v.set_auto_maskandscale(False)
            o.set_auto_maskandscale(False)
            if name == "nflh":
                att.update(comment=C.FLH_COMMENT, valid_min=np.int16(C.NFLH_VALID_MIN))
                o.setncatts(att)
                if new is None:
                    o[:] = fill
                    continue
                n = new["nflh"]
                for k in ("scale_factor", "add_offset", "_FillValue"):
                    if not np.array_equal(n.getncattr(k), v.getncattr(k)):
                        raise RuntimeError(f"nflh packing differs ({k})")
                n.set_auto_maskandscale(False)
                o[:] = n[:]
            elif name == "ABI":
                att["comment"] = ABI_COMMENT
                o.setncatts(att)
                if new is None:
                    o[:] = fill
                else:
                    o[:] = np.where(np.isfinite(abi), abi, fill).astype(v.dtype)
            else:
                o.setncatts(att)
                o[:] = v[:]
        g = {k: src.getncattr(k) for k in src.ncattrs()}
        g.update(l2bin_flaguse_flh=C.FLH_FLAGUSE, l2bin_range_flh=C.L2BIN_RANGE["nflh"],
                 flh_updated=dt.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
                 flh_updated_note=(
                     "nflh and ABI replaced by the flh pass with NASA's L3 FLH "
                     "mask (make_daily_l3.py --flh-only); other bands unchanged. "
                     "nflh/ABI _clim/_anom are recomputed by add_anomalies.py."))
        out.setncatts(g)
        if new is not None:
            new.close()
    with Dataset(tmp) as ds:                       # read-back check
        for name in ds.variables:
            ds[name][(0,) * ds[name].ndim]
    os.replace(tmp, out_path)


def patch_flh(ymd, force=False):
    """Re-bin the flh pass only (C.FLH_FLAGUSE) and update an existing daily
    file. Only for days built OK from the same inputs; others need a normal build."""
    t0 = time.time()
    name = out_name(ymd)
    fast = f"{P['fast']}/{name}"
    try:
        with open(state_path(ymd)) as f:
            st = json.load(f)
    except (OSError, ValueError):
        return dict(date=ymd, status="skip", reason="no-state")
    if st.get("status") != "ok" or not os.path.exists(fast):
        return dict(date=ymd, status="skip", reason=f"status-{st.get('status')}")
    if st.get("flh_pass") == C.FLH_PASS_ID and not force:
        return dict(date=ymd, status="skip", reason="flh-current")
    inputs, bad = check_inputs(day_inputs(ymd))
    if [os.path.basename(f) for f in inputs] != st.get("inputs"):
        return dict(date=ymd, status="skip", reason="inputs-changed (needs full build)")
    work = f"{C.SCRATCH_ROOT}/flh_{P['letter']}{ymd}_{os.getpid()}"
    C.safe_rmtree(work)
    os.makedirs(work)
    res = dict(date=ymd)
    try:
        flist = f"{work}/flist.txt"
        with open(flist, "w") as f:
            f.write("\n".join(inputs) + "\n")
        try:
            l3m = bin_and_map(flist, work, "flh", C.FLH_FLAGUSE, P["bin_groups"]["flh"])
        except EmptyDay:
            l3m = None
        write_flh_update(fast, fast, l3m)          # fast.part -> rename (src closed first)
        copy_atomic(fast, f"{P['master']}/{name}")
        st["published"] = publish(fast, name)
        st.update(flh_pass=C.FLH_PASS_ID, flh_empty=l3m is None,
                  flh_updated=dt.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"))
        tmp = state_path(ymd) + ".part"
        with open(tmp, "w") as f:
            json.dump(st, f, indent=1)
        os.replace(tmp, state_path(ymd))
        res.update(status="ok", published=st["published"])
    except Exception as e:  # noqa: BLE001 - day left as it was
        res.update(status="failed", error=str(e)[-2000:])
    finally:
        C.safe_rmtree(work)
    res["seconds"] = round(time.time() - t0, 1)
    return res


# ---------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dates", nargs="+", help="YYYY-MM-DD ...")
    ap.add_argument("--start")
    ap.add_argument("--end")
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--newest-first", action="store_true")
    ap.add_argument("--force", action="store_true", help="rebuild even if unchanged")
    ap.add_argument("--sensor", default="moda", choices=sorted(C.OC_DAILY))
    ap.add_argument("--par-only", action="store_true",
                    help="re-bin par only (all-sky) into existing daily files")
    ap.add_argument("--flh-only", action="store_true",
                    help="re-bin the flh pass (nflh, ABI) with NASA's FLH mask into existing daily files")
    args = ap.parse_args(argv)

    configure(args.sensor)
    if args.flh_only and "flh" not in P["bin_groups"]:
        ap.error(f"--flh-only: sensor {args.sensor} has no flh pass")
    C.check_mounts()
    for d in (P["master"], P["fast"], P["state"], C.SCRATCH_ROOT,
              C.LOG_DIR, C.LOCK_DIR):
        os.makedirs(d, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.StreamHandler(),
                  logging.FileHandler(f"{C.LOG_DIR}/daily_l3_"
                                      + ("" if args.sensor == "moda" else f"{args.sensor}_")
                                      + f"{dt.date.today():%Y%m%d}.log")])

    lock = open(f"{C.LOCK_DIR}/{P['lock']}", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log.error("another make_daily_l3 run holds the lock - exiting")
        return 2

    if args.dates:
        days = [d.replace("-", "") for d in args.dates]
    else:
        a = dt.date.fromisoformat(args.start)
        b = dt.date.fromisoformat(args.end)
        days = [(a + dt.timedelta(n)).strftime("%Y%m%d")
                for n in range((b - a).days + 1)]
    if args.newest_first:
        days.reverse()
    log.info("%d days, %d workers", len(days), args.workers)

    counts = {}
    with cf.ProcessPoolExecutor(max_workers=args.workers) as pool:
        fn = patch_par if args.par_only else (patch_flh if args.flh_only else build_day)
        futs = {pool.submit(fn, d, args.force): d for d in days}
        for fut in cf.as_completed(futs):
            try:
                st = fut.result()
            except Exception as e:  # noqa: BLE001
                st = dict(date=futs[fut], status="failed", error=str(e))
            counts[st["status"]] = counts.get(st["status"], 0) + 1
            if st["status"] == "skip" and (args.par_only or args.flh_only) and st.get("reason") not in (
                    "par-current", "flh-current", "no-state", "status-empty"):
                log.info("%s skip %s", st["date"], st["reason"])
            if st["status"] != "skip":
                log.info("%s %s %s", st["date"], st["status"],
                         {k: st[k] for k in ("reason", "n_valid_chl", "n_stray_mixed", "n_stray_only",
                                             "published", "bad_inputs",
                                             "seconds", "error", "note")
                          if st.get(k) not in (None, [])})
    log.info("done: %s", counts)
    return 1 if counts.get("failed") else 0


if __name__ == "__main__":
    sys.exit(main())
