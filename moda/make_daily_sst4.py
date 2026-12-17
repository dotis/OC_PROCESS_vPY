#!/usr/bin/env python3
"""
make_daily_sst4.py - GOM daily L3 night SST (new scheme): MODIS-Aqua SST4
(--sensor moda_sst4, default) and VIIRS-SNPP SST (--sensor vsnpp_sstn).

Decided 2026-12-15 (README 3.6): night 4-um SST only, quality 0-1.
VIIRS-SNPP (2026-12-16, README 3.6c): same method on NASA L2 SST (11 um),
night granules, qual_sst 0-1; output V<yyyymmdd>_GOM_SSTN_1D.nc, var sst.
Settings per sensor: config.SST_DAILY.

Per UTC day:
  1. inputs   one L2 SST4 file per granule (final > OBPG-cut .x > NRT) from
              the local mirror (/mnt/bay4/gom/L2_moda_sst4_local, see
              sync_l2_local.py --sensor moda_sst4). Daytime granules and
              granules outside the box are left out; unreadable files are
              skipped and recorded.
  2. bin      l2bin l3bprod=sst4, night=1, qual_prod=qual_sst4, qual_max=1,
              flaguse=LAND, area_weighting=2, 1 km  ->  l3mapgen 1-km plate
              carree, interp=area: the same grid as the OC daily files.
  3. output   A<yyyymmdd>_GOM_SST4_1D.nc on the SSD working copy (/mnt/bay3)
              and the local master (/mnt/bay4), each via .part + rename;
              best-effort copy to /srv/pgs (a failure there does not fail
              the day; publish_pgs.py catches up).

A day = the UTC date of its granules (Gulf night passes are ~06-10 UTC: the
local night ending on that date), as in the legacy L3_1D_MODA/SST4 files.
A day is rebuilt only when its input list changes (NRT -> final, late
granules); days with no valid pixels are recorded as "empty".

Clim/anom layers are added later, the same way as for OC (add_anomalies).

Usage:
  /usr/bin/python3 moda/make_daily_sst4.py --dates 2026-12-10
  /usr/bin/python3 moda/make_daily_sst4.py --start 2025-01-01 --end 2026-12-14 \\
      --workers 6 --newest-first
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
from make_daily_l3 import EmptyDay, copy_atomic, ocssw  # noqa: E402

log = logging.getLogger("daily_sst4")
P = C.SST_DAILY["moda_sst4"]      # set by configure()
PROD = P["var"]


def configure(sensor):
    global P, PROD
    P = C.SST_DAILY[sensor]
    PROD = P["var"]


# ---------------------------------------------------------------- inputs
def day_inputs(ymd):
    """One file per granule: standard final > OBPG-cut .x > NRT."""
    best = {}
    for d in P["l2_dirs"]:
        for f in glob.glob(f"{d}/{P['prefix']}.{ymd}T*.L2.{P['product']}.*nc"):
            b = os.path.basename(f)
            key = b.split(".L2.")[0]
            rank = 0 if ".NRT." in b else (1 if b.endswith(".x.nc") else 2)
            if key not in best or rank > best[key][0]:
                best[key] = (rank, f)
    return sorted(f for _, f in best.values())


def in_box(ds):
    """False for granules whose footprint misses the box, e.g. dateline-
    crossing Pacific swaths (lon_min > lon_max) that a 2026-11 download
    put in the shared SST4 folder."""
    try:
        la0, la1 = ds.geospatial_lat_min, ds.geospatial_lat_max
        lo0, lo1 = ds.geospatial_lon_min, ds.geospatial_lon_max
    except AttributeError:
        return True                          # no bounds: let l2bin decide
    if lo0 > lo1:
        return False
    return not (la1 < C.BOX["south"] or la0 > C.BOX["north"] or
                lo1 < C.BOX["west"] or lo0 > C.BOX["east"])


def check_inputs(files):
    """(night/mixed readable in-box files, bad files, n left out as daytime,
    outside the box, or degenerate). Degenerate = a 1-line (or 1-pixel)
    OBPG-cut .x subset: l2bin segfaults (rc=-11) on these; they hold at most
    a few pixels (2003-2020, 7 MODIS SST4 days found 2026-12-17)."""
    good, bad, nskip = [], [], 0
    for f in files:
        try:
            with Dataset(f) as ds:
                shape = ds["geophysical_data"][PROD].shape
                dn = ds.getncattr("day_night_flag") if "day_night_flag" in ds.ncattrs() else "?"
                inside = in_box(ds)
        except Exception:  # noqa: BLE001
            bad.append(f"{os.path.basename(f)}:{os.path.getsize(f)}")
            continue
        if dn == "Day" or not inside or min(shape) < 2:
            nskip += 1
        else:
            good.append(f)
    return good, bad, nskip


# ---------------------------------------------------------------- OCSSW
def bin_and_map(flist, work):
    l3b, l3m = f"{work}/sst_l3b.nc", f"{work}/sst_l3m.nc"
    with open(f"{work}/l2bin.par", "w") as f:
        f.write(f"ifile={flist}\nofile={l3b}\nresolution=1\n"
                f"l3bprod={PROD}\nflaguse={C.SST4_FLAGUSE}\n"
                f"qual_prod={P['qual']}\nqual_max={C.SST4_QUAL_MAX}\nnight=1\n"
                f"area_weighting={P['area_weighting']}\nprodtype=regional\n"
                f"latnorth={C.BOX['north']}\nlatsouth={C.BOX['south']}\n"
                f"loneast={C.BOX['east']}\nlonwest={C.BOX['west']}\n")
    rc, out = ocssw("l2bin", "l2bin.par", work)
    with open(f"{work}/l2bin.log", "w") as f:
        f.write(out)
    if rc != 0 or not os.path.exists(l3b):
        if rc == 110 or "no valid" in out.lower() or "no bins" in out.lower():
            raise EmptyDay(f"l2bin found no valid data (rc={rc})")
        raise RuntimeError(f"l2bin rc={rc}: {out[-1500:]}")
    with open(f"{work}/l3mapgen.par", "w") as f:
        f.write(f"ifile={l3b}\nofile={l3m}\nprojection=platecarree\n"
                f"resolution={C.MAP_RESOLUTION}\ninterp=area\noformat=netcdf4\n"
                f"product={PROD}\n"
                f"north={C.BOX['north']}\nsouth={C.BOX['south']}\n"
                f"east={C.BOX['east']}\nwest={C.BOX['west']}\n")
    rc, out = ocssw("l3mapgen", "l3mapgen.par", work)
    with open(f"{work}/l3mapgen.log", "w") as f:
        f.write(out)
    if rc != 0 or not os.path.exists(l3m):
        if rc == 110 or "no valid" in out.lower():
            raise EmptyDay(f"l3mapgen found no valid data (rc={rc})")
        raise RuntimeError(f"l3mapgen rc={rc}: {out[-1500:]}")
    return l3m


# ---------------------------------------------------------------- output
def write_daily(path, l3m, ymd, inputs):
    tmp = path + ".part"
    if os.path.exists(tmp):
        os.remove(tmp)
    with Dataset(l3m) as src, Dataset(tmp, "w", format="NETCDF4") as out:
        ny, nx = len(src.dimensions["lat"]), len(src.dimensions["lon"])
        out.createDimension("lat", ny)
        out.createDimension("lon", nx)
        for v in ("lat", "lon"):
            o = out.createVariable(v, "f4", (v,))
            o.setncatts({k: src[v].getncattr(k) for k in src[v].ncattrs()
                         if k != "_FillValue"})
            o[:] = src[v][:]
        s = src[PROD]
        fill = s.getncattr("_FillValue") if "_FillValue" in s.ncattrs() else None
        o = out.createVariable(PROD, s.dtype, ("lat", "lon"), zlib=True,
                               complevel=4, shuffle=True, fill_value=fill)
        o.setncatts({k: s.getncattr(k) for k in s.ncattrs() if k != "_FillValue"})
        o.comment = (f"Night granules only; L2 pixels with {P['qual']} <= "
                     f"{C.SST4_QUAL_MAX} (0 best, 1 good) and not LAND.")
        s.set_auto_maskandscale(False)
        o.set_auto_maskandscale(False)
        o[:] = s[:]                          # packed values unchanged
        day = dt.datetime.strptime(ymd, "%Y%m%d")
        out.setncatts(dict(
            title=f"{P['title']}, {C.REGION}",
            pipeline_version=C.PIPELINE_VERSION,
            date=day.strftime("%Y-%m-%d"),
            time_coverage_start=day.strftime("%Y-%m-%dT00:00:00Z"),
            time_coverage_end=day.strftime("%Y-%m-%dT23:59:59Z"),
            day_definition=("UTC date of the night granules (Gulf of Mexico "
                            "night passes are ~06-10 UTC)"),
            l2bin_flaguse=C.SST4_FLAGUSE,
            l2bin_quality=f"{P['qual']} <= {C.SST4_QUAL_MAX}",
            l2bin_night=np.int32(1),
            l2bin_area_weighting=np.int32(P["area_weighting"]),
            l3mapgen="platecarree 1km interp=area",
            ocssw_root=C.OCSSWROOT,
            input_granules="\n".join(os.path.basename(f) for f in inputs),
            n_input_granules=np.int32(len(inputs)),
            date_created=dt.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
            institution="USF IMaRS",
        ))
    with Dataset(tmp) as ds:                 # read-back check
        ds[PROD][0, 0]
    os.replace(tmp, path)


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
def out_name(ymd):
    return f"{P['letter']}{ymd}_GOM_{P['tag']}_1D.nc"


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
    if st.get("inputs") != [os.path.basename(f) for f in inputs] or \
            st.get("bad_inputs", []) != bad:
        return True, "inputs-changed"
    if st.get("status") == "ok" and not (
            os.path.exists(f"{P['master']}/{out_name(ymd)}") and
            os.path.exists(f"{P['fast']}/{out_name(ymd)}")):
        return True, "output-missing"
    if st.get("status") == "failed":
        return True, "retry-failed"
    return False, st.get("status", "?")


def build_day(ymd, force=False, sensor="moda_sst4"):
    configure(sensor)                        # worker processes
    t0 = time.time()
    inputs, bad, nskip = check_inputs(day_inputs(ymd))
    need, why = needs_build(ymd, inputs, bad, force)
    if not need:
        return dict(date=ymd, status="skip", reason=why)
    work = f"{C.SCRATCH_ROOT}/{P['tag']}_{P['letter']}{ymd}_{os.getpid()}"
    C.safe_rmtree(work)
    os.makedirs(work)
    st = dict(date=ymd, reason=why, inputs=[os.path.basename(f) for f in inputs],
              bad_inputs=bad, n_skipped=nskip, pipeline_version=C.PIPELINE_VERSION)
    try:
        flist = f"{work}/flist.txt"
        with open(flist, "w") as f:
            f.write("\n".join(inputs) + "\n")
        l3m = bin_and_map(flist, work)
        with Dataset(l3m) as ds:
            sst = np.ma.filled(ds[PROD][:].astype("f8"), np.nan)
        name = out_name(ymd)
        fast = f"{P['fast']}/{name}"
        write_daily(fast, l3m, ymd, inputs)
        copy_atomic(fast, f"{P['master']}/{name}")
        st["published"] = publish(fast, name)
        st.update(status="ok", n_valid=int(np.isfinite(sst).sum()),
                  sst_median=round(float(np.nanmedian(sst)), 2))
    except EmptyDay as e:
        st.update(status="empty", note=str(e))
    except Exception as e:  # noqa: BLE001 - recorded, retried next run
        st.update(status="failed", error=str(e)[-2000:])
        keep = f"{C.SCRATCH_ROOT}/failed_{P['tag']}_{P['letter']}{ymd}"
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


# ---------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sensor", default="moda_sst4", choices=sorted(C.SST_DAILY))
    ap.add_argument("--dates", nargs="+", help="YYYY-MM-DD ...")
    ap.add_argument("--start")
    ap.add_argument("--end")
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--newest-first", action="store_true")
    ap.add_argument("--force", action="store_true", help="rebuild even if unchanged")
    args = ap.parse_args(argv)

    configure(args.sensor)
    C.check_mounts()
    stem = "daily_sst4" if args.sensor == "moda_sst4" else f"daily_{args.sensor}"
    for d in (P["master"], P["fast"], P["state"],
              C.SCRATCH_ROOT, C.LOG_DIR, C.LOCK_DIR):
        os.makedirs(d, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.StreamHandler(),
                  logging.FileHandler(f"{C.LOG_DIR}/{stem}_{dt.date.today():%Y%m%d}.log")])
    lock = open(f"{C.LOCK_DIR}/{P['lock']}", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log.error("another make_daily_sst4 run holds the lock - exiting")
        return 2

    if args.dates:
        days = [d.replace("-", "") for d in args.dates]
    else:
        a = dt.date.fromisoformat(args.start)
        b = dt.date.fromisoformat(args.end)
        days = [(a + dt.timedelta(n)).strftime("%Y%m%d")
                for n in range((b - a).days + 1)]
    if args.newest_first:
        days.sort(reverse=True)
    log.info("%d days, %d workers", len(days), args.workers)

    counts = {}
    with cf.ProcessPoolExecutor(max_workers=args.workers) as pool:
        futs = {pool.submit(build_day, d, args.force, args.sensor): d for d in days}
        for fut in cf.as_completed(futs):
            try:
                st = fut.result()
            except Exception as e:  # noqa: BLE001
                st = dict(date=futs[fut], status="failed", error=str(e))
            counts[st["status"]] = counts.get(st["status"], 0) + 1
            if st["status"] != "skip":
                log.info("%s %s %s", st["date"], st["status"],
                         {k: st[k] for k in ("reason", "n_valid", "sst_median",
                                             "n_skipped", "published",
                                             "bad_inputs", "seconds", "error", "note")
                          if st.get(k) not in (None, [])})
    log.info("done: %s", counts)
    return 1 if counts.get("failed") else 0


if __name__ == "__main__":
    sys.exit(main())
