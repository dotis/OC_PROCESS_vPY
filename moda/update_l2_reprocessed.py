#!/usr/bin/env python3
"""
update_l2_reprocessed.py - Replace outdated MODIS-Aqua L2 OC granules with
NASA's current processing (e.g. the R2022.0.3 reprocessing of mid-2021+,
produced 2026-07).

Scope: the archive folder L2_MODA_r2022/OC (shared, on /srv/pgs) and its
local mirror (/mnt/bay3/.../L2_moda_local/r2022_OC). The MATLAB subscription
folder L2_MODA_sub is not touched. The user approved overwriting the old files
(2026-12-11).

For each day in the range:
  1. CMR lists the MODISA_L2_OC granules over the GOM box. A granule can
     have several CMR entries (old and reprocessed); the one with the latest
     ProductionDateTime is NASA's current version.
  2. A local granule (.x.nc, .nc or .NRT.nc for the same start time) is
     OUTDATED if its date_created is more than 90 days older than that
     production time, or if it is NRT and a final exists. After download,
     a final whose processing_version equals the local one is discarded
     (no change; recorded as "same-version").
  3. The current granule is downloaded to the local mirror as
     <PREFIX>.<time>.L2.<product>.nc (.part, then validated: HDF5
     signature, opens, has chlor_a / sst4, processing_version recorded).
  4. The superseded local file(s) are MOVED to /mnt/bay4/gom/L2_superseded/
     (a backup; nothing is deleted locally), then the new file is put in
     place.
  5. With --pgs: the new file is copied to /srv/pgs (.part + rename) and
     the superseded files there are removed only after their backup copy on
     bay4 exists with the same size. If /srv/pgs is down, those steps are
     queued in the state file and done on the next --pgs run.

With --fill-missing, granules NASA has that we have no copy of are
downloaded too (gap fill; recorded as "filled"): daytime for OC, night for
SST4.

With --nrt, the NRT collection is searched instead and only granules we hold
in no version (in any local folder) are downloaded: the NRT tail for days
NASA has not finalised yet (finals lag a few weeks). A later normal run
replaces them with finals (NRT counts as outdated once a final exists).

Every action is appended to work/l2_update/actions.csv. The superseded
names are listed in work/l2_update/superseded.txt, which sync_l2_local.py
excludes so the add-only mirror does not bring them back.

Affected days must be rebuilt afterwards (make_daily_l3.py --force over the
listed dates; work/l2_update/changed_days.txt).

Usage:
  /usr/bin/python3 moda/update_l2_reprocessed.py --start 2021-01-01 --end 2025-12-31 --dry-run
  /usr/bin/python3 moda/update_l2_reprocessed.py --dates 2023-08-13           # local only
  /usr/bin/python3 moda/update_l2_reprocessed.py --start ... --end ... --pgs --workers 4
  /usr/bin/python3 moda/update_l2_reprocessed.py --sensor vsnpp ...           # VIIRS-SNPP
  /usr/bin/python3 moda/update_l2_reprocessed.py --sensor moda_sst4 ...       # MODIS-Aqua SST4
"""
import argparse
import concurrent.futures as cf
import csv
import datetime as dt
import fcntl
import glob
import json
import logging
import os
import shutil
import sys
import time

import requests
from netCDF4 import Dataset

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C  # noqa: E402

CMR = "https://cmr.earthdata.nasa.gov/search/granules.umm_json"
WORK = os.path.join(C.CODE_DIR, "work", "l2_update")


def configure(sensor, nrt=False):
    """Set the per-sensor globals (before worker processes are forked).
    MODIS-Aqua keeps the original file names; other sensors get a suffix.
    nrt=True: NRT collection, gap fill only (see --nrt)."""
    global SENSOR, PREFIX, COLLECTION, LOCAL, SHARED, BACKUP, KEY, NRT
    global PRODUCT, CHECK_VAR, FILL_SKIP, LOCAL_DIRS
    global ACTIONS, SUPERSEDED, CHANGED, PENDING
    S = C.SENSORS[sensor]
    SENSOR, PREFIX, NRT = sensor, S["prefix"], nrt
    COLLECTION = S["nrt_collection"] if nrt else S["collection"]
    LOCAL_DIRS = [f"{S['local_root']}/{k}" for k in S["shared"]]
    KEY, PRODUCT, CHECK_VAR = S["archive"], S["product"], S["check_var"]
    FILL_SKIP = S["fill_skip"]
    LOCAL = f"{S['local_root']}/{KEY}"
    SHARED = S["shared"][KEY]
    BACKUP = (f"{C.MASTER_ROOT}/L2_superseded/{KEY}" if sensor == "moda"
              else f"{C.MASTER_ROOT}/L2_superseded_{sensor}/{KEY}")
    sfx = "" if sensor == "moda" else f"_{sensor}"
    ACTIONS = f"{WORK}/actions{sfx}.csv"
    SUPERSEDED = f"{WORK}/superseded{sfx}.txt"
    CHANGED = f"{WORK}/changed_days{sfx}.txt"
    PENDING = f"{WORK}/pgs_pending{sfx}.json"


configure("moda")
# CMR ProductionDateTime also moves when files are re-ingested without a new
# version (e.g. the 2022 move to OB_CLOUD: +7 weeks). A real reprocessing is
# months newer; the downloaded file's processing_version is checked as well.
SLACK = dt.timedelta(days=90)

log = logging.getLogger("l2update")


# ---------------------------------------------------------------- CMR
def cmr_current(day):
    """{granule time 'YYYYMMDDTHHMMSS': (production datetime, url, name, day/night)}"""
    params = dict(collection_concept_id=COLLECTION, page_size=200,
                  temporal=f"{day:%Y-%m-%d}T00:00:00Z,{day:%Y-%m-%d}T23:59:59Z",
                  bounding_box=f"{C.BOX['west']},{C.BOX['south']},"
                               f"{C.BOX['east']},{C.BOX['north']}")
    for attempt in range(4):
        try:
            r = requests.get(CMR, params=params, timeout=120)
            r.raise_for_status()
            items = r.json()["items"]
            break
        except (requests.RequestException, ValueError):
            if attempt == 3:
                raise
            time.sleep(30 * (attempt + 1))
    out = {}
    for it in items:
        u = it["umm"]
        prod = u.get("DataGranule", {}).get("ProductionDateTime")
        url = next((x["URL"] for x in u.get("RelatedUrls", [])
                    if x.get("Type") == "GET DATA" and x["URL"].startswith("https")
                    and x["URL"].endswith(".nc")), None)
        if not prod or not url:
            continue
        name = os.path.basename(url)
        if not name.startswith(PREFIX + ".") or f".L2.{PRODUCT}." not in name:
            continue
        t = name.split(".")[1]
        p = dt.datetime.fromisoformat(prod.replace("Z", "+00:00"))
        # CMR DayNightFlag is wrong for many SST granules Dec 2023 - 2024
        # (night passes labelled Day; found 2026-12-18), so classify by the
        # granule start time instead (config.gom_day_night).
        dn = C.gom_day_night(t)
        if t not in out or p > out[t][0]:
            out[t] = (p, url, name, dn)
    return out


# ---------------------------------------------------------------- local
def local_versions(day):
    """{granule time: [(path, date_created datetime or None, kind)]}"""
    res = {}
    vers = {}
    for f in glob.glob(f"{LOCAL}/{PREFIX}.{day:%Y%m%d}T*.L2.{PRODUCT}.*nc"):
        b = os.path.basename(f)
        kind = "nrt" if ".NRT." in b else ("x" if ".x." in b else "final")
        try:
            with Dataset(f) as d:
                created = dt.datetime.fromisoformat(
                    d.getncattr("date_created").replace("Z", "+00:00"))
                vers[f] = d.getncattr("processing_version")
        except Exception:  # noqa: BLE001 - unreadable counts as outdated
            created = None
        res.setdefault(b.split(".")[1], []).append((f, created, kind))
    return res, vers


def outdated(local, current):
    """Granule times whose local copies should be replaced."""
    todo = {}
    for t, files in local.items():
        if t not in current:
            continue                       # night/outside box: leave alone
        prod = current[t][0]
        stale = [f for f, created, kind in files
                 if kind == "nrt" or created is None or created < prod - SLACK]
        fresh = [f for f, created, kind in files
                 if kind != "nrt" and created is not None and created >= prod - SLACK]
        if stale and not fresh:
            todo[t] = stale
        elif stale and fresh:
            todo[t] = stale                # final already current: just retire the rest
    return todo


def download(url, dest):
    tmp = dest + ".part"
    for attempt in range(4):
        try:
            with requests.get(url, stream=True, timeout=(30, 600)) as r:
                r.raise_for_status()
                with open(tmp, "wb") as fh:
                    for chunk in r.iter_content(1 << 20):
                        fh.write(chunk)
            break
        except requests.RequestException:
            if attempt == 3:
                raise
            time.sleep(30 * (attempt + 1))
    with open(tmp, "rb") as fh:
        if fh.read(8) != b"\x89HDF\r\n\x1a\n":
            os.remove(tmp)
            raise RuntimeError(f"not a netCDF4/HDF5 file: {url}")
    with Dataset(tmp) as d:
        ver = d.getncattr("processing_version")
        d["geophysical_data"][CHECK_VAR][0, 0]
    return tmp, ver


# ---------------------------------------------------------------- bookkeeping
def record(rows):
    new = not os.path.exists(ACTIONS)
    with open(ACTIONS, "a", newline="") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(["utc", "day", "granule", "action", "file", "detail"])
        w.writerows(rows)


def append_lines(path, lines):
    with open(path, "a") as fh:
        fh.writelines(l + "\n" for l in lines)


def load_pending():
    try:
        with open(PENDING) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return []


def save_pending(p):
    with open(PENDING + ".part", "w") as fh:
        json.dump(p, fh, indent=1)
    os.replace(PENDING + ".part", PENDING)


# ---------------------------------------------------------------- one day
def have_any(day):
    """Granule times present in ANY local folder of the sensor (any version)."""
    return {os.path.basename(f).split(".")[1]
            for d in LOCAL_DIRS
            for f in glob.glob(f"{d}/{PREFIX}.{day:%Y%m%d}T*.L2.{PRODUCT}.*nc")}


def update_day(day, dry_run, fill=False):
    now = dt.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
    current = cmr_current(day)
    local, vers = local_versions(day)
    if NRT:   # NRT tail: only granules we have in no version at all
        have = have_any(day)
        todo = {}
        local = {t: None for t in have}
    else:
        todo = outdated(local, current)
    # granules NASA has that we have no copy of at all (OC: daytime only;
    # SST4: night only - see config.SENSORS fill_skip)
    missing = sorted(t for t, c in current.items()
                     if t not in local and c[3] not in FILL_SKIP) if fill else []
    if dry_run or not (todo or missing):
        return dict(day=f"{day:%Y%m%d}", n=len(todo), n_missing=len(missing),
                    rows=[], pgs=[],
                    names=[f"{os.path.basename(f)}({vers.get(f, '?')})"
                           for v in todo.values() for f in v] +
                          [f"{t}(missing)" for t in missing])
    rows, pgs, retired = [], [], []
    for t, stale in sorted(todo.items()):
        prod, url, name, _ = current[t]
        dest = f"{LOCAL}/{name}"
        have_current = os.path.exists(dest) and dest not in stale
        if not have_current:
            tmp, ver = download(url, dest)
            finals = [f for f in stale if ".NRT." not in f]
            if finals and len(finals) == len(stale) and \
                    all(vers.get(f) == ver for f in finals):
                os.remove(tmp)             # same version: nothing to replace
                rows.append([now, f"{day:%Y%m%d}", t, "same-version", name, ver])
                continue
        for f in stale:                    # back up, then retire
            b = os.path.basename(f)
            os.makedirs(BACKUP, exist_ok=True)
            shutil.move(f, f"{BACKUP}/{b}")
            retired.append(b)
            rows.append([now, f"{day:%Y%m%d}", t, "retired", b, BACKUP])
        if not have_current:
            os.replace(tmp, dest)
            rows.append([now, f"{day:%Y%m%d}", t, "downloaded", name,
                         f"{ver} produced {prod:%Y-%m-%d}"])
        pgs.append(dict(new=name, old=[b for b in map(os.path.basename, stale)
                                       if b != name]))
    for t in missing:
        prod, url, name, _ = current[t]
        tmp, ver = download(url, f"{LOCAL}/{name}")
        os.replace(tmp, f"{LOCAL}/{name}")
        rows.append([now, f"{day:%Y%m%d}", t, "filled", name,
                     f"{ver} produced {prod:%Y-%m-%d}"])
        pgs.append(dict(new=name, old=[]))
    return dict(day=f"{day:%Y%m%d}", n=len(todo), n_missing=len(missing),
                rows=rows, pgs=pgs, names=retired)


# ---------------------------------------------------------------- pgs
def push_pgs(pending):
    """Copy new files to the shared folder, then remove superseded ones there
    (only once a same-size backup exists on bay4). Returns what is left."""
    if not C.pgs_ok():
        log.warning("/srv/pgs unreachable - %d replacements stay queued", len(pending))
        return pending
    left = []
    now = dt.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
    for i, job in enumerate(pending):
        if i and i % 50 == 0:          # progress survives an interrupted run
            save_pending(left + pending[i:])
            log.info("pgs: %d of %d done", i, len(pending))
        try:
            src = f"{LOCAL}/{job['new']}"
            dst = f"{SHARED}/{job['new']}"
            shutil.copyfile(src, dst + ".part")
            if os.path.getsize(dst + ".part") != os.path.getsize(src):
                raise RuntimeError("size mismatch")
            os.replace(dst + ".part", dst)
            rows = [[now, "", job["new"].split(".")[1], "pgs-copied", job["new"], SHARED]]
            for b in job["old"]:
                p, bk = f"{SHARED}/{b}", f"{BACKUP}/{b}"
                if os.path.exists(p):
                    if not os.path.exists(bk) or os.path.getsize(bk) != os.path.getsize(p):
                        raise RuntimeError(f"no matching backup for {b}; not removed")
                    os.remove(p)
                    rows.append([now, "", b.split(".")[1], "pgs-removed", b, SHARED])
            record(rows)
        except (OSError, RuntimeError) as e:
            log.warning("pgs step failed for %s: %s", job["new"], e)
            left.append(job)
    return left


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dates", nargs="+", help="YYYY-MM-DD ...")
    ap.add_argument("--start")
    ap.add_argument("--end")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--dry-run", action="store_true", help="only list what would change")
    ap.add_argument("--pgs", action="store_true", help="also update /srv/pgs")
    ap.add_argument("--sensor", default="moda", choices=sorted(C.SENSORS))
    ap.add_argument("--nrt", action="store_true",
                    help="search the NRT collection and download only granules "
                         "we have in no version (implies --fill-missing). Run "
                         "after the final pass; finals replace these later.")
    ap.add_argument("--fill-missing", action="store_true",
                    help="also download granules we have no copy of "
                         "(OC: day, SST4: night)")
    args = ap.parse_args()

    configure(args.sensor, args.nrt)
    if args.nrt:
        args.fill_missing = True
    C.check_mounts()
    os.makedirs(WORK, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(),
                                  logging.FileHandler(f"{WORK}/update_{args.sensor}.log")])
    lock = open(os.path.join(C.LOCK_DIR, f"l2_update_{args.sensor}.lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise SystemExit("another update_l2_reprocessed run is active")

    if args.dates:
        days = [dt.date.fromisoformat(d) for d in args.dates]
    elif args.start and args.end:
        a, b = dt.date.fromisoformat(args.start), dt.date.fromisoformat(args.end)
        days = [a + dt.timedelta(i) for i in range((b - a).days + 1)]
    else:
        days = []

    pending = load_pending()
    total = nmiss = nfail = 0
    with cf.ProcessPoolExecutor(args.workers) as ex:   # HDF5 is not thread-safe
        futs = {ex.submit(update_day, d, args.dry_run, args.fill_missing): d
                for d in days}
        for fu in cf.as_completed(futs):
            d = futs[fu]
            try:
                r = fu.result()
            except Exception as e:  # noqa: BLE001 - logged, day retried next run
                log.error("%s failed: %s", d, e)
                nfail += 1
                continue
            total += r["n"]
            nmiss += r["n_missing"]
            if args.dry_run:
                if r["n"] or r["n_missing"]:
                    log.info("%s: %d outdated, %d missing %s", r["day"], r["n"],
                             r["n_missing"], " ".join(r["names"]))
                continue
            if r["rows"]:
                record(r["rows"])
                append_lines(SUPERSEDED, r["names"])
                append_lines(CHANGED, [r["day"]])
                pending += r["pgs"]
                save_pending(pending)
                log.info("%s: %d granules updated, %d filled", r["day"], r["n"],
                         r["n_missing"])
    log.info("%s: %d outdated + %d missing granules in %d days",
             "dry run" if args.dry_run else "done", total, nmiss, len(days))
    if args.pgs and not args.dry_run and pending:
        pending = push_pgs(pending)
        save_pending(pending)
        log.info("pgs: %d replacements still queued", len(pending))
    if nfail:
        log.error("%d days failed (retried next run)", nfail)
    return 1 if nfail else 0


if __name__ == "__main__":
    sys.exit(main())
