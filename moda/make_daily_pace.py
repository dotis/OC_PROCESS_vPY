#!/usr/bin/env python3
"""
make_daily_pace.py - PACE OCI daily L3 for the florida region (DRAFT for
review, 2026-12-25).

Inputs: the cut L2 granules in /srv/pgs/rois2/florida/L2_pace_v2/<AOP|BGC|IOP>
(fetch_l2_subset.py; V3.2; a final replaces its NRT). One day = the UTC
date of the granules (PACE crosses Florida ~16-20 UTC).

Grid (user 2026-12-25): the MODIS GOM 1/96 deg plate carree grid, cut to the
florida box 89-79.5W, 24-31N (rows 0-671, cols 864-1775 of the MODIS grid,
same cell centres). l2bin resolution=1 + l3mapgen 1km interp=area, as MODIS.

Masking (user 2026-12-25: same scheme as MODIS):
  - products: flaguse = config.FLAGUSE (LAND,CLDICE,HIGLINT), area_weighting=3;
  - nflh (and ABI): NASA's L3 FLH mask (config.FLH_FLAGUSE), negative nflh excluded at L2 (config.L2BIN_RANGE);
  - STRAYLIGHT_MASK 0/1/2: the reference product's pass re-binned with
    +STRAYLIGHT and compared, as for MODIS (reference: AOP Rrs at 547 nm,
    BGC chlor_a, IOP aph_442). Bands are NOT straylight-masked.
l2bin drops a pixel from every product of a pass when one product is
invalid, so each product gets its own pass (AOP: Rrs, all 172 bands, one
pass). Passes per file:
  AOP: Rrs (3-D, 172 wavelengths), avw (apparent visible wavelength),
       flh pass nflh + Rrs_547 -> nflh, ABI
  BGC: chlor_a, carbon_phyto (poc and pic dropped, user 2026-12-29)
  IOP: aph_442, adg_442, bbp_442, bbp_s (bbp spectral slope)
       (OCI band 442 nm; the user asked for "443")

Output: P<yyyymmdd>_FLORIDA_OC_<AOP|BGC|IOP>_1D.nc in /mnt/bay4/florida/
L3_1D_pace_v2/OC_<..> (master), copied to /srv/pgs/rois2/florida/
L3_1D_pace_v2/OC_<..> (same names as the earlier Python files there, which
are overwritten as days are rebuilt). Rrs is stored (wavelength, lat, lon).
Products are copied packed, as l3mapgen writes them.
A day is rebuilt only when its input granules change (state JSON per day).

Usage:
  /usr/bin/python3 moda/make_daily_pace.py --product aop --dates 2025-05-10
  /usr/bin/python3 moda/make_daily_pace.py --product bgc --start 2024-03-05 --end 2026-12-24 --workers 8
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
import sys
import time

import numpy as np
from netCDF4 import Dataset

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C  # noqa: E402
import make_daily_l3 as M  # noqa: E402  (ocssw, read_var, calc_abi, copy_atomic)

log = logging.getLogger("pace_daily")

# passes: tag -> (flaguse, l2bin products, products written to the file)
PROFILES = {
    "aop": dict(dir="AOP", ref=("main", "Rrs", 547.0), passes={
        "main": (C.FLAGUSE, ["Rrs"], ["Rrs"]),
        "avw": (C.FLAGUSE, ["avw"], ["avw"]),       # user 2026-12-26
        "flh": (C.FLH_FLAGUSE, ["nflh", "Rrs_547"], ["nflh"])}, abi=True),
    "bgc": dict(dir="BGC", ref=("main", "chlor_a", None), passes={
        "main": (C.FLAGUSE, ["chlor_a"], ["chlor_a"]),
        "carbon_phyto": (C.FLAGUSE, ["carbon_phyto"], ["carbon_phyto"])},
        abi=False),                                 # poc, pic dropped (user 2026-12-29)
    "iop": dict(dir="IOP", ref=("main", "aph_442", None), passes={
        "main": (C.FLAGUSE, ["aph_442"], ["aph_442"]),
        "adg_442": (C.FLAGUSE, ["adg_442"], ["adg_442"]),
        "bbp_442": (C.FLAGUSE, ["bbp_442"], ["bbp_442"]),
        "bbp_s": (C.FLAGUSE, ["bbp_s"], ["bbp_s"])}, abi=False),
}
P = None
KEY = None


def configure(product):
    global P, KEY
    KEY, P = product, PROFILES[product]
    P["master"] = f"{C.PACE_MASTER}/OC_{P['dir']}"
    P["pgs"] = f"{C.PACE_PGS}/OC_{P['dir']}"
    P["state"] = f"{C.PACE_STATE}/{product}"
    P["l2"] = f"{C.PACE_L2_ROOT}/{P['dir']}"


def out_name(ymd):
    return f"P{ymd}_FLORIDA_OC_{P['dir']}_1D.nc"


def day_inputs(ymd):
    """One file per granule: final over NRT."""
    best = {}
    for f in glob.glob(f"{P['l2']}/PACE_OCI.{ymd}T*.L2.OC_{P['dir']}.*.nc"):
        b = os.path.basename(f)
        key = b.split(".L2.")[0]
        rank = 0 if ".NRT." in b else 1
        if key not in best or rank > best[key][0]:
            best[key] = (rank, f)
    return sorted(f for _, f in best.values())


def bin_and_map(flist, work, tag, flaguse, prods):
    """As make_daily_l3.bin_and_map, on the florida box."""
    b = C.PACE_BOX
    l3b, l3m = f"{work}/{tag}_l3b.nc", f"{work}/{tag}_l3m.nc"
    with open(f"{work}/{tag}_l2bin.par", "w") as f:
        f.write(f"ifile={flist}\nofile={l3b}\nresolution=1\n"
                f"l3bprod={C.l3bprod(prods)}\nflaguse={flaguse}\n"
                f"area_weighting={C.PACE_AREA_WEIGHTING}\nprodtype=regional\n"
                f"latnorth={b['north']}\nlatsouth={b['south']}\n"
                f"loneast={b['east']}\nlonwest={b['west']}\n")
    rc, out = M.ocssw("l2bin", f"{tag}_l2bin.par", work)
    open(f"{work}/{tag}_l2bin.log", "w").write(out)
    if rc != 0 or not os.path.exists(l3b):
        if rc == 110 or "no valid" in out.lower() or "no bins" in out.lower():
            raise M.EmptyDay(f"{tag}: l2bin found no valid data (rc={rc})")
        raise RuntimeError(f"{tag} l2bin rc={rc}: {out[-1500:]}")
    with open(f"{work}/{tag}_l3mapgen.par", "w") as f:
        f.write(f"ifile={l3b}\nofile={l3m}\nprojection=platecarree\n"
                f"resolution={C.MAP_RESOLUTION}\ninterp=area\noformat=netcdf4\n"
                f"product={','.join(prods)}\n"
                f"north={b['north']}\nsouth={b['south']}\n"
                f"east={b['east']}\nwest={b['west']}\n")
    rc, out = M.ocssw("l3mapgen", f"{tag}_l3mapgen.par", work)
    open(f"{work}/{tag}_l3mapgen.log", "w").write(out)
    if rc != 0 or not os.path.exists(l3m):
        if rc == 110 or "no valid" in out.lower():
            raise M.EmptyDay(f"{tag}: l3mapgen found no valid data (rc={rc})")
        raise RuntimeError(f"{tag} l3mapgen rc={rc}: {out[-1500:]}")
    return l3m


def ref_values(path, var, wl):
    """Float 2-D field of the straylight reference product."""
    with Dataset(path) as ds:
        if wl is None:
            return M.read_var(ds, var)
        i = int(np.argmin(abs(ds["wavelength"][:] - wl)))
        return np.ma.filled(ds[var][:, :, i].astype("f8"), np.nan)


# ---------------------------------------------------------------- layouts
# Band layout (dtype, fill, attributes) recorded from the first good build, so
# a band whose pass is empty on some day is written with the same layout.
def layout_path():
    return f"{P['state']}/band_layouts.json"


def save_layout(name, v):
    path = layout_path()
    try:
        lay = json.load(open(path))
    except (OSError, ValueError):
        lay = {}
    if name in lay:
        return
    attrs = {k: (v.getncattr(k).item() if hasattr(v.getncattr(k), "item") else v.getncattr(k))
             for k in v.ncattrs() if k != "_FillValue"}
    lay[name] = dict(dtype=v.dtype.str, dims=list(v.dimensions),
                     fill=v.getncattr("_FillValue").item() if "_FillValue" in v.ncattrs() else None,
                     attrs=attrs)
    tmp = path + f".{os.getpid()}"
    json.dump(lay, open(tmp, "w"), indent=1, default=str)
    os.replace(tmp, path)


def write_empty(out, name):
    try:
        e = json.load(open(layout_path()))[name]
    except (OSError, ValueError, KeyError):
        raise RuntimeError(f"no band layout for {name} yet (build a full day first)")
    if name == "Rrs":
        raise M.EmptyDay("Rrs pass empty")
    dtype = np.dtype(e["dtype"])
    fill = dtype.type(e["fill"]) if e["fill"] is not None else None
    o = out.createVariable(name, dtype, ("lat", "lon"), zlib=True, complevel=4,
                           shuffle=True, fill_value=fill)
    o.setncatts(e["attrs"])
    o.comment = "No valid data on this day (empty l2bin pass)."
    o.set_auto_maskandscale(False)
    o[:] = fill if fill is not None else np.nan


# ---------------------------------------------------------------- write
def write_daily(path, l3ms, stray, abi, ymd, inputs):
    tmp = path + ".part"
    if os.path.exists(tmp):
        os.remove(tmp)
    srcs = {t: Dataset(f) for t, f in l3ms.items() if f is not None}
    with Dataset(tmp, "w", format="NETCDF4") as out:
        src = srcs["main"]
        ny, nx = len(src.dimensions["lat"]), len(src.dimensions["lon"])
        for t, d in srcs.items():
            if (len(d.dimensions["lat"]), len(d.dimensions["lon"])) != (ny, nx):
                raise RuntimeError(f"grid mismatch in pass {t}")
        out.createDimension("lat", ny)
        out.createDimension("lon", nx)
        for v in ("lat", "lon"):
            o = out.createVariable(v, "f4", (v,))
            o.setncatts({k: src[v].getncattr(k) for k in src[v].ncattrs() if k != "_FillValue"})
            o[:] = src[v][:]
        for tag, (_, _, prods) in P["passes"].items():
            for p in prods:
                if tag not in srcs:
                    write_empty(out, p)
                    continue
                s = srcs[tag][p]
                save_layout(p, s)
                fill = s.getncattr("_FillValue") if "_FillValue" in s.ncattrs() else None
                attrs = {k: s.getncattr(k) for k in s.ncattrs() if k != "_FillValue"}
                s.set_auto_maskandscale(False)
                if s.ndim == 3:                     # Rrs (lat, lon, wavelength)
                    if "wavelength" not in out.dimensions:
                        w = srcs[tag]["wavelength"]
                        out.createDimension("wavelength", len(w))
                        wo = out.createVariable("wavelength", "f4", ("wavelength",))
                        wo.setncatts({k: w.getncattr(k) for k in w.ncattrs() if k != "_FillValue"})
                        wo.units = getattr(w, "units", "nm")
                        wo.long_name = "wavelength (OCI band centre)"
                        wo[:] = w[:]
                    o = out.createVariable(p, s.dtype, ("wavelength", "lat", "lon"), zlib=True,
                                           complevel=4, shuffle=True, fill_value=fill,
                                           chunksizes=(1, ny, nx))
                    o.setncatts(attrs)
                    o.set_auto_maskandscale(False)
                    o[:] = np.moveaxis(s[:], 2, 0)
                    continue
                o = out.createVariable(p, s.dtype, ("lat", "lon"), zlib=True, complevel=4,
                                       shuffle=True, fill_value=fill)
                o.setncatts(attrs)
                o.set_auto_maskandscale(False)
                o[:] = s[:]
                if p == "nflh":
                    o.valid_min = np.int16(C.NFLH_VALID_MIN)
                    o.comment = C.FLH_COMMENT
        if P["abi"]:
            a = out.createVariable("ABI", "f4", ("lat", "lon"), zlib=True, complevel=4,
                                   shuffle=True, fill_value=np.float32(-32767.0))
            a.long_name = "Algal Bloom Index"
            a.units = "W m^-2 um^-1 sr^-1"
            a.comment = M.ABI_COMMENT.replace("Rrs_547", "Rrs_547 (OCI 547.4 nm)")
            a[:] = np.where(np.isfinite(abi), abi, -32767.0).astype("f4")
        rt, rv, rw = P["ref"]
        m = out.createVariable("STRAYLIGHT_MASK", "i1", ("lat", "lon"), zlib=True,
                               complevel=4, shuffle=True, fill_value=np.int8(-1))
        m.long_name = "Straylight contamination mask (IMaRS, non-standard)"
        m.flag_values = np.array([0, 1, 2], "i1")
        m.flag_meanings = "clean mixed straylight_only"
        m.valid_range = np.array([0, 2], "i1")
        m.comment = C.STRAY_DESCRIPTION
        m.method = C.STRAY_METHOD.replace("(chlor_a only)", f"({rv}{'' if rw is None else f' at {rw:g} nm'})")
        m.recommended_use = C.STRAY_USE
        m.source_flag = ("OBPG L2 l2_flags bit STRAYLIGHT (probable stray-light "
                         "contamination, typically pixels adjacent to clouds or bright targets)")
        m[:] = stray
        for d in srcs.values():
            d.close()
        day = dt.datetime.strptime(ymd, "%Y%m%d")
        out.setncatts(dict(
            title=f"PACE OCI daily L3 ocean color ({P['dir']}), florida",
            pipeline_version=C.PIPELINE_VERSION,
            date=day.strftime("%Y-%m-%d"),
            time_coverage_start=day.strftime("%Y-%m-%dT00:00:00Z"),
            time_coverage_end=day.strftime("%Y-%m-%dT23:59:59Z"),
            grid=("1/96 degree plate carree, 89-79.5W, 24-31N: the MODIS GOM grid "
                  "(98-78.5W, 18-31N) rows 0-671, cols 864-1775, same cell centres"),
            l2bin_flaguse=C.FLAGUSE,
            l2bin_flaguse_flh=C.FLH_FLAGUSE if P["abi"] else "",
            l2bin_area_weighting=np.int32(C.PACE_AREA_WEIGHTING),
            l2bin_passes="; ".join(f"{t}: {','.join(v[1])}" for t, v in P["passes"].items()),
            straylight_mask_note=("STRAYLIGHT_MASK is not a standard NASA/OBPG product. "
                                  "Product bands are NOT straylight-masked."),
            l3mapgen="platecarree 1km interp=area",
            ocssw_root=C.OCSSWROOT,
            input_granules="\n".join(os.path.basename(f) for f in inputs),
            n_input_granules=np.int32(len(inputs)),
            date_created=dt.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
            institution="USF IMaRS",
        ))
        empty = [t for t, f in l3ms.items() if f is None]
        if empty:
            out.empty_bin_passes = ", ".join(empty)
    with Dataset(tmp) as ds:                         # read-back check
        for v in ds.variables:
            ds[v][(0,) * ds[v].ndim]
    os.replace(tmp, path)


# ---------------------------------------------------------------- one day
def state_path(ymd):
    return f"{P['state']}/P{ymd}.json"


def needs_build(ymd, inputs, force):
    if not inputs:
        return False, "no-inputs"
    if force:
        return True, "forced"
    try:
        st = json.load(open(state_path(ymd)))
    except (OSError, ValueError):
        return True, "new"
    if st.get("inputs") != [os.path.basename(f) for f in inputs]:
        return True, "inputs-changed"
    if st.get("status") == "ok" and not os.path.exists(f"{P['master']}/{out_name(ymd)}"):
        return True, "output-missing"
    if st.get("status") == "failed":
        return True, "retry-failed"
    return False, st.get("status", "?")


def build_day(ymd, force=False):
    t0 = time.time()
    inputs = day_inputs(ymd)
    need, why = needs_build(ymd, inputs, force)
    if not need:
        return dict(date=ymd, status="skip", reason=why)
    work = f"{C.SCRATCH_ROOT}/pace_{KEY}_{ymd}_{os.getpid()}"
    C.safe_rmtree(work)
    os.makedirs(work)
    st = dict(date=ymd, reason=why, inputs=[os.path.basename(f) for f in inputs],
              pipeline_version=C.PIPELINE_VERSION)
    try:
        flist = f"{work}/flist.txt"
        open(flist, "w").write("\n".join(inputs) + "\n")
        l3ms = {}
        for tag, (flaguse, prods, _) in P["passes"].items():
            try:
                l3ms[tag] = bin_and_map(flist, work, tag, flaguse, prods)
            except M.EmptyDay:
                if tag == "main":
                    raise
                l3ms[tag] = None
        rt, rv, rw = P["ref"]
        ref = ref_values(l3ms[rt], rv, rw)
        try:
            s3m = bin_and_map(flist, work, "stray", C.FLAGUSE + ",STRAYLIGHT", P["passes"][rt][1])
            ref2 = ref_values(s3m, rv, rw)
        except M.EmptyDay:
            ref2 = np.full_like(ref, np.nan)
        valid, has_clean = np.isfinite(ref), np.isfinite(ref2)
        with np.errstate(invalid="ignore"):
            same = has_clean & (np.abs(ref2 - ref) <= 1e-5 * np.abs(ref))
        stray = np.full(ref.shape, C.STRAY_NODATA, "i1")
        stray[valid & ~has_clean] = C.STRAY_ONLY
        stray[valid & has_clean & ~same] = C.STRAY_MIXED
        stray[valid & same] = C.STRAY_CLEAN
        abi = None
        if P["abi"]:
            if l3ms.get("flh"):
                with Dataset(l3ms["flh"]) as ds:
                    abi = M.calc_abi(M.read_var(ds, "nflh"), M.read_var(ds, "Rrs_547"))
            else:
                abi = np.full(ref.shape, np.nan)
        name = out_name(ymd)
        os.makedirs(P["master"], exist_ok=True)
        write_daily(f"{P['master']}/{name}", l3ms, stray, abi, ymd, inputs)
        st["published"] = publish(f"{P['master']}/{name}", name)
        st.update(status="ok", n_valid_ref=int(valid.sum()),
                  n_stray_mixed=int((stray == C.STRAY_MIXED).sum()),
                  n_stray_only=int((stray == C.STRAY_ONLY).sum()),
                  empty_passes=[t for t, f in l3ms.items() if f is None])
    except M.EmptyDay as e:
        st.update(status="empty", note=str(e))
    except Exception as e:  # noqa: BLE001 - recorded, retried next run
        st.update(status="failed", error=str(e)[-2000:])
        keep = f"{C.SCRATCH_ROOT}/failed_pace_{KEY}_{ymd}"
        C.safe_rmtree(keep)
        shutil.move(work, keep)
    finally:
        C.safe_rmtree(work)
    st["seconds"] = round(time.time() - t0, 1)
    st["finished"] = dt.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
    tmp = state_path(ymd) + ".part"
    json.dump(st, open(tmp, "w"), indent=1)
    os.replace(tmp, state_path(ymd))
    return st


def publish(src, name):
    try:
        if not C.pgs_ok():
            return False
        os.makedirs(P["pgs"], exist_ok=True)
        M.copy_atomic(src, f"{P['pgs']}/{name}")
        return True
    except OSError as e:
        log.warning("publish to pgs failed for %s: %s", name, e)
        return False


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--product", required=True, choices=sorted(PROFILES))
    ap.add_argument("--dates", nargs="+")
    ap.add_argument("--start")
    ap.add_argument("--end")
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--newest-first", action="store_true")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    configure(a.product)
    C.check_mounts()
    if not C.pgs_ok():
        print("/srv/pgs not reachable (PACE L2 lives there) - exiting")
        return 2
    for d in (P["master"], P["state"], C.SCRATCH_ROOT, C.LOG_DIR, C.LOCK_DIR):
        os.makedirs(d, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(), logging.FileHandler(
                            f"{C.LOG_DIR}/daily_pace_{a.product}_{dt.date.today():%Y%m%d}.log")])
    lock = open(f"{C.LOCK_DIR}/daily_pace_{a.product}.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log.error("another make_daily_pace run (%s) holds the lock - exiting", a.product)
        return 2
    if a.dates:
        days = [d.replace("-", "") for d in a.dates]
    else:
        s, e = dt.date.fromisoformat(a.start), dt.date.fromisoformat(a.end)
        days = [(s + dt.timedelta(n)).strftime("%Y%m%d") for n in range((e - s).days + 1)]
    if a.newest_first:
        days.reverse()
    log.info("pace %s: %d days, %d workers", a.product, len(days), a.workers)
    counts = {}
    with cf.ProcessPoolExecutor(max_workers=a.workers) as pool:
        futs = {pool.submit(build_day, d, a.force): d for d in days}
        for fut in cf.as_completed(futs):
            try:
                st = fut.result()
            except Exception as e:  # noqa: BLE001
                st = dict(date=futs[fut], status="failed", error=str(e))
            counts[st["status"]] = counts.get(st["status"], 0) + 1
            if st["status"] != "skip":
                log.info("%s %s %s", st["date"], st["status"],
                         {k: st[k] for k in ("reason", "n_valid_ref", "n_stray_mixed", "n_stray_only",
                                             "empty_passes", "published", "seconds", "error", "note")
                          if st.get(k) not in (None, [])})
    log.info("done: %s", counts)
    return 1 if counts.get("failed") else 0


if __name__ == "__main__":
    sys.exit(main())
