#!/usr/bin/env python3
"""
make_daily_olci.py - OLCI daily L3 for south_fl, S3A and S3B separately
(DRAFT for review, 2026-12-31).

Inputs: our own l2gen L2 (process_olci_l2.py) in
/srv/pgs/rois2/south_fl/L2_OLCIS3<A|B>_l2gen. One day = the UTC date of the
granules (OLCI crosses south Florida ~15-16 UTC; 1-2 consecutive granules
= one scene).

Grid (user 2026-12-22/29): 1/384 deg plate carree, 83.25-79.75W, 24-26.25N
(l2bin resolution=Q, l3mapgen qkm interp=area), nested 4x4 in the MODIS
GOM 1/96 grid (rows 456-671, cols 1416-1751): 864 x 1344 cells.

Masking: same scheme as MODIS/PACE (user 2026-12-29):
  - products: flaguse = config.FLAGUSE (LAND,CLDICE,HIGLINT), area_weighting=1
    (pixel box; MODIS/PACE use 3 = pixel polygon, which takes 330 s per pass
    for one granule at 250 m vs 12 s, with chlor_a identical to median 0.0000,
    90% within +-0.25%, 0.2% of cells > 5%, test 2024-12-02; rowgroup=900 =
    the whole box in one sweep),
    each product group in its own l2bin pass (l2bin drops a pixel from every
    product of a pass when one product is invalid);
  - FLH: NASA's L3 FLH mask (config.FLH_FLAGUSE);
  - STRAYLIGHT_MASK 0/1/2 from chlor_a re-binned with +STRAYLIGHT.
Passes:
  main: chlor_a          kd: Kd_490
  rrs:  Rrs 400-681 (10 visible bands; no 709, user 2026-12-29), one pass
  flh:  nflh (FLH mask)
  flhraw: Rrs_665, Rrs_681, Rrs_709, chlor_a (FLH mask without PRODWARN,
        which l2gen sets where it clamps a negative nflh) -> nflh_adj
Products written:
  chlor_a, Kd_490, Rrs_<band> (packed as l3mapgen writes them);
  nflh: l2gen's nflh (NASA definition for OLCI: nLw681 - linear baseline
        665/709). l2gen clamps negatives to 0 and sets PRODWARN, which NASA's
        FLH mask excludes, so negative-FLH pixels drop out (as for MODIS);
  nflh_adj: EXPERIMENTAL scene-corrected FLH (OLCI FLH pilot 2026-12-30):
        FLH from the binned Rrs 665/681/709 x F0 (flhraw pass, negatives
        kept), minus the scene's clear-water median (chlor_a < OLCI_CLEAR_CHL,
        >= OLCI_MIN_CLEAR x 16 cells), plus OLCI_FLH_TARGET[month] (PACE
        clear-water nflh by calendar month). All-fill when too little clear water.
ABI (user 2027-01-01): Hu and Feng (2016) with nflh and Rrs_547, as for MODIS/
PACE, from the flh pass (nflh + Rrs_560). OLCI has no 547 nm band, so
Rrs_547 is estimated from Rrs_560 by a linear fit to PACE OCI south_fl
(config.OLCI_ABI_547_FROM_560; 2024-2026, 2.0 M pixels): ABI within -0.3%
median (p5/p95 -2.5%/+3.2%) of ABI with the true 547 band, vs +2.6% using
Rrs_560 unchanged.

Output: <S3A|S3B><yyyymmdd>_SOUTHFL_OC_1D.nc in /mnt/bay4/south_fl/
L3_1D_olci_v2/<S3A|S3B> (master), copy on pgs. Rebuilt only when the input
granules change (state JSON per day).

Usage:
  /usr/bin/python3 moda/make_daily_olci.py --sensor s3a --dates 2026-03-10
  /usr/bin/python3 moda/make_daily_olci.py --sensor s3b --start 2026-01-01 --end 2026-12-30 --workers 8
"""
import argparse
import concurrent.futures as cf
import datetime as dt
import fcntl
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
import make_daily_l3 as M  # noqa: E402  (ocssw, read_var, copy_atomic, EmptyDay)

log = logging.getLogger("olci_daily")
RRS = [f"Rrs_{w}" for w in C.OLCI_RRS_BANDS]
FLH_BANDS = (665, 681, 709)
FLH_RAW_FLAGUSE = ",".join(f for f in C.FLH_FLAGUSE.split(",") if f != "PRODWARN")
PASSES = {                       # tag -> (flaguse, l2bin products, written as-is)
    "main": (C.FLAGUSE, ["chlor_a"], ["chlor_a"]),
    "kd": (C.FLAGUSE, ["Kd_490"], ["Kd_490"]),
    "rrs": (C.FLAGUSE, RRS, RRS),
    "flh": (C.FLH_FLAGUSE, ["nflh", "Rrs_560"], ["nflh"]),   # Rrs_560 only feeds ABI
    # nflh_adj: FLH mask without PRODWARN. l2gen sets PRODWARN exactly where it
    # clamps a negative nflh (test 2026-01-08: 150,718 of 151,176 PRODWARN pixels),
    # so the full mask would drop every negative-FLH pixel and bias the scene's
    # clear-water anchor high; the pilot (NASA L2 without nflh) had no such cut.
    "flhraw": (FLH_RAW_FLAGUSE, ["Rrs_665", "Rrs_681", "Rrs_709", "chlor_a"], []),
}
GRID_NOTE = ("1/384 degree plate carree, 83.25-79.75W, 24-26.25N (864 x 1344 cells), "
             "nested 4x4 in the MODIS GOM 1/96 degree grid (rows 456-671, cols 1416-1751)")
SENSOR = None


def paths(sensor):
    S = sensor.upper()
    return dict(S=S, l2=f"{C.OLCI_L2_ROOT}/L2_OLCI{S}_l2gen", master=f"{C.OLCI_MASTER}/{S}",
                pgs=f"{C.OLCI_PGS}/{S}", state=f"{C.OLCI_STATE}/{sensor}")


def out_name(ymd):
    return f"{SENSOR['S']}{ymd}_SOUTHFL_OC_1D.nc"


def day_inputs(ymd):
    pre = f"{SENSOR['S']}_OLCI_EFR.{ymd}T"
    try:
        names = os.listdir(SENSOR["l2"])
    except OSError:
        return []
    return sorted(f"{SENSOR['l2']}/{n}" for n in names if n.startswith(pre) and n.endswith(".L2.OC.nc"))


def bin_and_map(flist, work, tag, flaguse, prods):
    b = C.OLCI_BOX
    l3b, l3m = f"{work}/{tag}_l3b.nc", f"{work}/{tag}_l3m.nc"
    with open(f"{work}/{tag}_l2bin.par", "w") as f:
        f.write(f"ifile={flist}\nofile={l3b}\nresolution=Q\n"
                f"l3bprod={C.l3bprod(prods)}\nflaguse={flaguse}\n"
                f"area_weighting={C.OLCI_AREA_WEIGHTING}\nrowgroup=900\nprodtype=regional\n"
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
                f"resolution=qkm\ninterp=area\noformat=netcdf4\n"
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


def f0_of(path):
    with Dataset(path) as d:
        g = d["geophysical_data"]
        return {w: float(g[f"Rrs_{w}"].solar_irradiance) for w in FLH_BANDS}


def nflh_adj(l3m_flh, f0, month):
    """Scene-corrected FLH (experimental). Returns (field, info dict)."""
    with Dataset(l3m_flh) as d:
        r = {w: M.read_var(d, f"Rrs_{w}") for w in FLH_BANDS}
        chl = M.read_var(d, "chlor_a")
    n = {w: r[w] * f0[w] for w in FLH_BANDS}
    flh = n[681] - (n[665] + (n[709] - n[665]) * (681 - 665) / (709 - 665))
    clear = np.isfinite(flh) & (chl < C.OLCI_CLEAR_CHL)
    need = C.OLCI_MIN_CLEAR * 16
    if clear.sum() < need:
        return np.full(flh.shape, np.nan), dict(n_clear=int(clear.sum()), anchor=None,
                                                target=C.OLCI_FLH_TARGET[month])
    anchor = float(np.median(flh[clear]))
    target = C.OLCI_FLH_TARGET[month]
    return flh - anchor + target, dict(n_clear=int(clear.sum()), anchor=anchor, target=target)


def copy_var(out, s, name=None):
    fill = s.getncattr("_FillValue") if "_FillValue" in s.ncattrs() else None
    o = out.createVariable(name or s.name, s.dtype, ("lat", "lon"), zlib=True, complevel=4,
                           shuffle=True, fill_value=fill)
    o.setncatts({k: s.getncattr(k) for k in s.ncattrs() if k != "_FillValue"})
    s.set_auto_maskandscale(False)
    o.set_auto_maskandscale(False)
    o[:] = s[:]
    return o


def write_daily(path, l3ms, stray, adj, adj_info, abi, ymd, inputs):
    tmp = path + ".part"
    if os.path.exists(tmp):
        os.remove(tmp)
    srcs = {t: Dataset(f) for t, f in l3ms.items() if f is not None}
    try:
        with Dataset(tmp, "w", format="NETCDF4") as out:
            src = srcs["main"]
            ny, nx = len(src.dimensions["lat"]), len(src.dimensions["lon"])
            if (ny, nx) != (864, 1344):
                raise RuntimeError(f"unexpected grid {ny}x{nx}")
            out.createDimension("lat", ny)
            out.createDimension("lon", nx)
            for v in ("lat", "lon"):
                o = out.createVariable(v, "f4", (v,))
                o.setncatts({k: src[v].getncattr(k) for k in src[v].ncattrs() if k != "_FillValue"})
                o[:] = src[v][:]
            for tag, (_, _, prods) in PASSES.items():
                for p in prods:
                    if tag not in srcs:
                        o = out.createVariable(p, "f4", ("lat", "lon"), zlib=True,
                                               fill_value=np.float32(-32767.0))
                        o.comment = "No valid data on this day (empty l2bin pass)."
                        continue
                    d = srcs[tag]
                    alias = p if p in d.variables else p.replace("_", "")   # OLCI product_alias.json: Kd_490 -> Kd490
                    o = copy_var(out, d[alias], name=p)
                    if p == "nflh":
                        o.comment = ("l2gen nflh (NASA definition for OLCI: nLw681 minus the linear "
                                     "baseline between nLw665 and nLw709; negatives clamped to 0 by "
                                     "l2gen and flagged PRODWARN, so they drop out under the FLH mask, as for MODIS "
                                     "and PACE nflh). Binned in its own l2bin pass "
                                     "with NASA's L3 FLH mask, flaguse=" + C.FLH_FLAGUSE + ".")
            a = out.createVariable("ABI", "f4", ("lat", "lon"), zlib=True, complevel=4,
                                   shuffle=True, fill_value=np.float32(-32767.0))
            a.long_name = "Algal Bloom Index"
            a.units = "W m^-2 um^-1 sr^-1"
            s, i = C.OLCI_ABI_547_FROM_560
            a.comment = (M.ABI_COMMENT + f" OLCI has no 547 nm band: Rrs_547 = {s} * Rrs_560 "
                         f"{i:+.5f} (linear fit, PACE OCI Rrs_547.4 vs Rrs_560.1, south_fl 2024-2026), "
                         "Rrs_560 from the flh pass.")
            a[:] = np.where(np.isfinite(abi), abi, -32767.0).astype("f4")
            a = out.createVariable("nflh_adj", "f4", ("lat", "lon"), zlib=True, complevel=4,
                                   shuffle=True, fill_value=np.float32(-32767.0))
            a.long_name = "Normalized Fluorescence Line Height, scene-corrected (EXPERIMENTAL)"
            a.units = "W m^-2 um^-1 sr^-1"
            a.comment = (
                "IMaRS, not a NASA product. FLH computed from the binned Rrs_665, Rrs_681, "
                "Rrs_709 (own l2bin pass: NASA's FLH mask without PRODWARN) x F0 (nLw681 minus the 665/709 linear baseline; negatives "
                "kept), then shifted so that the scene's clear-water median (same-pass chlor_a < "
                f"{C.OLCI_CLEAR_CHL} mg m-3) equals the PACE OCI clear-water nflh for the calendar "
                "month (south_fl, 2024-2026; this scene: attribute scene_target). Removes the per-scene offset from the atmospheric-"
                "correction residual at 709 nm (OLCI FLH pilot, 2026-12-30). All fill when the "
                f"scene has fewer than {C.OLCI_MIN_CLEAR * 16} clear-water cells.")
            a.scene_clear_cells = np.int32(adj_info["n_clear"])
            a.scene_target = np.float32(adj_info["target"])
            a.scene_anchor = np.float32(adj_info["anchor"]) if adj_info["anchor"] is not None else np.float32(np.nan)
            a[:] = np.where(np.isfinite(adj), adj, -32767.0).astype("f4")
            m = out.createVariable("STRAYLIGHT_MASK", "i1", ("lat", "lon"), zlib=True,
                                   complevel=4, shuffle=True, fill_value=np.int8(-1))
            m.long_name = "Straylight contamination mask (IMaRS, non-standard)"
            m.flag_values = np.array([0, 1, 2], "i1")
            m.flag_meanings = "clean mixed straylight_only"
            m.valid_range = np.array([0, 2], "i1")
            m.comment = C.STRAY_DESCRIPTION
            m.method = C.STRAY_METHOD
            m.recommended_use = C.STRAY_USE
            m[:] = stray
            day = dt.datetime.strptime(ymd, "%Y%m%d")
            out.setncatts(dict(
                title=f"Sentinel-3{SENSOR['S'][-1]} OLCI daily L3 ocean color, south Florida, 300 m",
                pipeline_version=C.PIPELINE_VERSION,
                date=day.strftime("%Y-%m-%d"),
                time_coverage_start=day.strftime("%Y-%m-%dT00:00:00Z"),
                time_coverage_end=day.strftime("%Y-%m-%dT23:59:59Z"),
                grid=GRID_NOTE,
                l2_source=("IMaRS l2gen (OCSSW 8.2.3, NASA OLCI defaults and vicarious gains, "
                           "suite OC + nflh) from NASA OB.DAAC OLCI L1 EFR"),
                l2bin_flaguse=C.FLAGUSE,
                l2bin_flaguse_flh=C.FLH_FLAGUSE,
                l2bin_flaguse_flhraw=FLH_RAW_FLAGUSE,
                l2bin_area_weighting=np.int32(C.OLCI_AREA_WEIGHTING),
                l2bin_resolution="Q",
                l2bin_passes="; ".join(f"{t}: {','.join(v[1])}" for t, v in PASSES.items()),
                straylight_mask_note=("STRAYLIGHT_MASK is not a standard NASA/OBPG product. "
                                      "Product bands are NOT straylight-masked."),
                l3mapgen="platecarree qkm interp=area",
                input_granules="\n".join(os.path.basename(f) for f in inputs),
                n_input_granules=np.int32(len(inputs)),
                date_created=dt.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
                institution="USF IMaRS",
            ))
            empty = [t for t, f in l3ms.items() if f is None]
            if empty:
                out.empty_bin_passes = ", ".join(empty)
    finally:
        for d in srcs.values():
            d.close()
    with Dataset(tmp) as ds:
        for v in ds.variables:
            ds[v][(0,) * ds[v].ndim]
    os.replace(tmp, path)


def state_path(ymd):
    return f"{SENSOR['state']}/{SENSOR['S']}{ymd}.json"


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
    if st.get("status") == "ok" and not os.path.exists(f"{SENSOR['master']}/{out_name(ymd)}"):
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
    work = f"{C.SCRATCH_ROOT}/olci_{SENSOR['S']}_{ymd}_{os.getpid()}"
    C.safe_rmtree(work)
    os.makedirs(work)
    st = dict(date=ymd, reason=why, inputs=[os.path.basename(f) for f in inputs],
              pipeline_version=C.PIPELINE_VERSION)
    try:
        flist = f"{work}/flist.txt"
        open(flist, "w").write("\n".join(inputs) + "\n")
        l3ms = {}
        for tag, (flaguse, prods, _) in PASSES.items():
            try:
                l3ms[tag] = bin_and_map(flist, work, tag, flaguse, prods)
            except M.EmptyDay:
                if tag == "main":
                    raise
                l3ms[tag] = None
        with Dataset(l3ms["main"]) as d:
            ref = M.read_var(d, "chlor_a")
        try:
            with Dataset(bin_and_map(flist, work, "stray", C.FLAGUSE + ",STRAYLIGHT", ["chlor_a"])) as d:
                ref2 = M.read_var(d, "chlor_a")
        except M.EmptyDay:
            ref2 = np.full_like(ref, np.nan)
        valid, has_clean = np.isfinite(ref), np.isfinite(ref2)
        with np.errstate(invalid="ignore"):
            same = has_clean & (np.abs(ref2 - ref) <= 1e-5 * np.abs(ref))
        stray = np.full(ref.shape, C.STRAY_NODATA, "i1")
        stray[valid & ~has_clean] = C.STRAY_ONLY
        stray[valid & has_clean & ~same] = C.STRAY_MIXED
        stray[valid & same] = C.STRAY_CLEAN
        if l3ms.get("flh"):
            with Dataset(l3ms["flh"]) as d:
                s, i = C.OLCI_ABI_547_FROM_560
                abi = M.calc_abi(M.read_var(d, "nflh"), s * M.read_var(d, "Rrs_560") + i)
        else:
            abi = np.full(ref.shape, np.nan)
        if l3ms.get("flhraw"):
            adj, info = nflh_adj(l3ms["flhraw"], f0_of(inputs[0]), int(ymd[4:6]))
        else:
            adj, info = np.full(ref.shape, np.nan), dict(n_clear=0, anchor=None,
                                                         target=C.OLCI_FLH_TARGET[int(ymd[4:6])])
        name = out_name(ymd)
        os.makedirs(SENSOR["master"], exist_ok=True)
        write_daily(f"{SENSOR['master']}/{name}", l3ms, stray, adj, info, abi, ymd, inputs)
        st["published"] = publish(f"{SENSOR['master']}/{name}", name)
        st.update(status="ok", n_valid_chl=int(valid.sum()), flh_clear_cells=info["n_clear"],
                  flh_anchor=info["anchor"], empty_passes=[t for t, f in l3ms.items() if f is None])
    except M.EmptyDay as e:
        st.update(status="empty", note=str(e))
    except Exception as e:  # noqa: BLE001 - recorded, retried next run
        st.update(status="failed", error=str(e)[-2000:])
        keep = f"{C.SCRATCH_ROOT}/failed_olci_{SENSOR['S']}_{ymd}"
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
        os.makedirs(SENSOR["pgs"], exist_ok=True)
        M.copy_atomic(src, f"{SENSOR['pgs']}/{name}")
        return True
    except OSError as e:
        log.warning("publish to pgs failed for %s: %s", name, e)
        return False


def main(argv=None):
    global SENSOR
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sensor", required=True, choices=("s3a", "s3b"))
    ap.add_argument("--dates", nargs="+")
    ap.add_argument("--start")
    ap.add_argument("--end")
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    SENSOR = paths(a.sensor)
    C.check_mounts()
    if not C.pgs_ok():
        print("/srv/pgs not reachable (OLCI L2 lives there) - exiting")
        return 2
    for d in (SENSOR["master"], SENSOR["state"], C.SCRATCH_ROOT, C.LOG_DIR, C.LOCK_DIR):
        os.makedirs(d, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(), logging.FileHandler(
                            f"{C.LOG_DIR}/daily_olci_{a.sensor}_{dt.date.today():%Y%m%d}.log")])
    lock = open(f"{C.LOCK_DIR}/daily_olci_{a.sensor}.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log.error("another make_daily_olci run (%s) holds the lock - exiting", a.sensor)
        return 2
    if a.dates:
        days = [d.replace("-", "") for d in a.dates]
    else:
        s, e = dt.date.fromisoformat(a.start), dt.date.fromisoformat(a.end)
        days = [(s + dt.timedelta(n)).strftime("%Y%m%d") for n in range((e - s).days + 1)]
    log.info("olci %s: %d days, %d workers", a.sensor, len(days), a.workers)
    counts = {}
    with cf.ProcessPoolExecutor(max_workers=a.workers, initializer=_init, initargs=(a.sensor,)) as pool:
        futs = {pool.submit(build_day, d, a.force): d for d in days}
        for fut in cf.as_completed(futs):
            try:
                st = fut.result()
            except Exception as e:  # noqa: BLE001
                st = dict(date=futs[fut], status="failed", error=str(e))
            counts[st["status"]] = counts.get(st["status"], 0) + 1
            if st["status"] != "skip":
                log.info("%s %s %s", st["date"], st["status"],
                         {k: st[k] for k in ("reason", "n_valid_chl", "flh_clear_cells", "flh_anchor",
                                             "empty_passes", "published", "seconds", "error", "note")
                          if st.get(k) not in (None, [])})
    log.info("done: %s", counts)
    return 1 if counts.get("failed") else 0


def _init(sensor):
    global SENSOR
    SENSOR = paths(sensor)


if __name__ == "__main__":
    sys.exit(main())
