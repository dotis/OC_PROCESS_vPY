#!/usr/bin/env python3
"""
nightly.py - Nightly fetch from NASA CMR and update of the GOM products.

Replaces the MATLAB/OBPG subscription folders (L2_MODA_sub): new L2 granules
are found by a CMR search over the GOM box and downloaded straight into the
local L2 mirror by update_l2_reprocessed.py. Nothing is read from /srv/pgs;
new granules are copied there (--pgs, the L2 store; queued if pgs is down).

Steps (each a subprocess; a failed step is logged and later steps still run
where they make sense):
  1. L2 finals   update_l2_reprocessed.py --fill-missing over the finals
                 window: downloads new finals, replaces NRT/outdated copies
                 (old files kept in /mnt/bay4/gom/L2_superseded*).
  2. L2 NRT      update_l2_reprocessed.py --nrt over the NRT window: granules
                 we have in no version (finals replace them later).
  3. dailies     make_daily_l3.py (OC) and make_daily_sst4.py (SST4) over the
                 finals window; a day is rebuilt only when its inputs changed.
  4. clim/anom   add_anomalies.py over the same window (rebuilt days only;
                 others already carry the layers and are skipped). SST4 too,
                 once its climatology exists.
  5. composites  make_composite.py, 8-day and monthly, MODIS OC and SST4,
                 over the same windows: a window is rebuilt only when one of
                 its daily files changed (or a new day arrived).
  6. ERDDAP      erddap/push_seashell.sh (rsync -u: changed files only).
  7. PACE/OLCI   fetch_l2_subset.py, PACE OCI AOP/BGC/IOP and OLCI S3A/S3B EFR
     L2          OC cut to the florida box, stored on pgs (finals over the
                 record, then NRT).
  8. PACE daily  make_daily_pace.py aop/bgc/iop (florida, changed days only).
  9. NOAA-20/21  fetch_l2_subset.py VIIRS L2 OC, GOM box, on pgs.
A summary goes to work/status/nightly_last.json (read by the status email).

Windows (config, NIGHTLY_*): NASA's MODIS OC finals run ~6-7 months behind
(2026-12: newest final 2026-05-31), SST4 finals ~2 weeks, NRT ~1 day.
VIIRS-SNPP is not included: its record ends 2026-11-02 (user, 2026-12-16).

Usage:
  /usr/bin/python3 moda/nightly.py                 # normal run (cron)
  /usr/bin/python3 moda/nightly.py --dry-run       # print the commands only
  /usr/bin/python3 moda/nightly.py --no-push       # skip the ERDDAP push
"""
import argparse
import datetime as dt
import fcntl
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C  # noqa: E402

PY = "/usr/bin/python3"
M = os.path.join(C.CODE_DIR, "moda")


def steps(today):
    d = lambda n: (today - dt.timedelta(n)).isoformat()   # noqa: E731
    end = d(1)                                   # yesterday (UTC)
    oc0, sst0, nrt0 = (d(C.NIGHTLY_FINAL_DAYS_OC), d(C.NIGHTLY_FINAL_DAYS_SST4),
                       d(C.NIGHTLY_NRT_DAYS))
    w = str(C.NIGHTLY_WORKERS)
    return [
        ("l2_final_moda", [PY, f"{M}/update_l2_reprocessed.py", "--sensor", "moda",
                           "--start", oc0, "--end", end, "--fill-missing", "--pgs", "--workers", "4"]),
        ("l2_final_sst4", [PY, f"{M}/update_l2_reprocessed.py", "--sensor", "moda_sst4",
                           "--start", sst0, "--end", end, "--fill-missing", "--pgs", "--workers", "4"]),
        ("l2_nrt_moda", [PY, f"{M}/update_l2_reprocessed.py", "--sensor", "moda",
                         "--start", nrt0, "--end", end, "--nrt", "--pgs", "--workers", "4"]),
        ("l2_nrt_sst4", [PY, f"{M}/update_l2_reprocessed.py", "--sensor", "moda_sst4",
                         "--start", nrt0, "--end", end, "--nrt", "--pgs", "--workers", "4"]),
        ("daily_oc", [PY, f"{M}/make_daily_l3.py", "--start", oc0, "--end", end,
                      "--workers", w, "--newest-first"]),
        ("daily_sst4", [PY, f"{M}/make_daily_sst4.py", "--start", sst0, "--end", end,
                        "--workers", w, "--newest-first"]),
        ("anomalies", [PY, f"{M}/add_anomalies.py", "--start", oc0, "--end", end,
                       "--workers", w]),
    ] + ([("anomalies_sst4", [PY, f"{M}/add_anomalies.py", "--sensor", "moda_sst4",
                              "--start", sst0, "--end", end, "--workers", w])]
         if sst4_clim_ready() else []) + [
        # composites: windows whose daily files changed (others are current)
        (f"composite_{sen}_{per}", [PY, f"{M}/make_composite.py", "--sensor", sen,
                                    "--period", per, "--start", start, "--end", end,
                                    "--workers", w])
        for sen, start in (("moda", oc0), ("moda_sst4", sst0)) for per in ("8D", "MO")
    ] + [
        ("push", [os.path.join(C.CODE_DIR, "erddap", "push_seashell.sh")]),
    ] + [
        # PACE OCI L2 (florida box, cut files on pgs; user 2026-12-21). Finals
        # over the whole record (CMR listing + skip of stored files is cheap;
        # catches reprocessing and earlier failures), then NRT for the days
        # the finals do not cover yet. After the push: PACE is L2 only so far.
        (f"l2_{prod}{'_nrt' if nrt else ''}",
         [PY, f"{M}/fetch_l2_subset.py", "--product", prod, "--region", "florida",
          "--start", C.PACE_START if not nrt else d(C.NIGHTLY_PACE_NRT_DAYS),
          "--end", end, "--workers", "4"] + (["--nrt"] if nrt else []))
        for prod in ("pace_aop", "pace_bgc", "pace_iop") for nrt in (False, True)
    ] + [
        # OLCI S3A/S3B EFR L2 OC, same scheme, into the existing florida folders
        (f"l2_{prod}{'_nrt' if nrt else ''}",
         [PY, f"{M}/fetch_l2_subset.py", "--product", prod, "--region", "florida",
          "--start", C.OLCI_START if not nrt else d(C.NIGHTLY_PACE_NRT_DAYS),
          "--end", end, "--workers", "4"] + (["--nrt"] if nrt else []))
        for prod in ("olci_s3a", "olci_s3b") for nrt in (False, True)
    ] + [
        # PACE daily L3, florida (user 2026-12-25): whole record; a day is
        # rebuilt only when its input granules changed (new day, NRT -> final)
        (f"daily_pace_{prod}", [PY, f"{M}/make_daily_pace.py", "--product", prod,
                                "--start", C.PACE_START, "--end", end,
                                "--workers", w, "--newest-first"])
        for prod in ("aop", "bgc", "iop")
    ] + [
        # NOAA-20 / NOAA-21 VIIRS L2 OC, GOM box, cut files on pgs (user 2026-12-24)
        (f"l2_{prod}{'_nrt' if nrt else ''}",
         [PY, f"{M}/fetch_l2_subset.py", "--product", prod, "--region", "gom",
          "--start", start if not nrt else d(C.NIGHTLY_PACE_NRT_DAYS),
          "--end", end, "--workers", "4"] + (["--nrt"] if nrt else []))
        for prod, start in (("noaa20_oc", "2017-11-29"), ("noaa21_oc", "2022-11-10"))
        for nrt in (False, True)
    ]


def sst4_clim_ready():
    """SST4 anomaly layers only once its 8-day climatology is built."""
    d = C.CLIM_SENSORS["moda_sst4"]["FAST_CLIM_DIR"]
    try:
        return sum(n.endswith(".nc") and "_8D_" in n for n in os.listdir(d)) == 46
    except OSError:
        return False


def run(name, cmd, logf):
    t0 = time.time()
    logf.write(f"\n===== {name} {dt.datetime.utcnow():%F %T} UTC\n$ {' '.join(cmd)}\n")
    logf.flush()
    try:
        p = subprocess.run(cmd, stdout=logf, stderr=subprocess.STDOUT,
                           timeout=C.NIGHTLY_STEP_TIMEOUT, cwd=C.CODE_DIR)
        rc = p.returncode
    except subprocess.TimeoutExpired:
        rc = 124
        logf.write(f"!!! {name} timed out after {C.NIGHTLY_STEP_TIMEOUT} s\n")
    secs = round(time.time() - t0)
    logf.write(f"===== {name} rc={rc} ({secs} s)\n")
    logf.flush()
    return dict(step=name, rc=rc, seconds=secs)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-push", action="store_true")
    ap.add_argument("--only", nargs="+", help="run only these steps")
    args = ap.parse_args()

    today = dt.datetime.utcnow().date()
    todo = [(n, c) for n, c in steps(today)
            if not (args.no_push and n == "push") and (not args.only or n in args.only)]
    if args.dry_run:
        for n, c in todo:
            print(f"{n}: {' '.join(c)}")
        return 0

    C.check_mounts()
    for d in (C.LOG_DIR, C.LOCK_DIR, os.path.dirname(C.NIGHTLY_STATUS)):
        os.makedirs(d, exist_ok=True)
    lock = open(os.path.join(C.LOCK_DIR, "nightly.lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("another nightly run is active - exiting")
        return 2

    logpath = os.path.join(C.LOG_DIR, f"nightly_{today:%Y%m%d}.log")
    t0 = time.time()
    results = []
    with open(logpath, "a") as logf:
        for n, c in todo:
            results.append(run(n, c, logf))
    status = dict(started=dt.datetime.utcfromtimestamp(t0).strftime("%Y-%m-%dT%H:%M:%SZ"),
                  finished=dt.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
                  log=logpath, steps=results,
                  ok=all(r["rc"] == 0 for r in results),
                  newest_oc=newest(C.MASTER_DAILY_DIR),
                  newest_sst4=newest(C.SST4_MASTER_DIR))
    tmp = C.NIGHTLY_STATUS + ".part"
    with open(tmp, "w") as f:
        json.dump(status, f, indent=1)
    os.replace(tmp, C.NIGHTLY_STATUS)
    print(json.dumps(status, indent=1))
    return 0 if status["ok"] else 1


def newest(folder):
    try:
        names = sorted(n for n in os.listdir(folder) if n.endswith(".nc"))
        return names[-1] if names else None
    except OSError:
        return None


if __name__ == "__main__":
    sys.exit(main())
