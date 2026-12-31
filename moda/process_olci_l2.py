#!/usr/bin/env python3
"""
process_olci_l2.py - OLCI L2 for south_fl from NASA L1 EFR with our own
l2gen (DRAFT for review, 2026-12-31).

Why (user 2026-12-30): NASA's OLCI EFR L2 (R2022) ends 2026-04-14, the
user wants NASA's atmospheric correction kept (not ESA L2/SNAP) and all
dates processed the same way. Our l2gen (OCSSW 8.2.3, NASA's OLCI defaults
and vicarious gains) reproduces NASA's R2022 L2 exactly (test granule
2024-12-02 S3A) and makes nflh for OLCI on request.

Per L1 granule listed by CMR (provider OB_DAAC, OLCIS3[AB]_L1_EFR) over
the south_fl box:
  1. one granule per sensing start: NT (non-time-critical) over NR, then
     the latest creation time; a stored L2 made from an NR is redone when
     the NT appears;
  2. download the zip to the bay2 scratch disk (.part, zip check), unzip;
  3. getanc (MERRA2 met/ozone, CMC SST/ice, as NASA's R2022);
  4. l2gen: NASA OLCI defaults (suite OC), l2prod = OC suite + nflh,
     cropped to the box + 0.05 deg margin;
  5. the L2 is opened and every variable read once, then copied to
     <OLCI_L2_ROOT>/L2_OLCIS3<A|B>_l2gen/<name> on pgs (.part, size check);
     scratch removed (L1 is not kept).
Output name: S3A_OLCI_EFR.<sensing start>.L2.OC.nc (one per granule; the L1
name is recorded in the file's global attribute l1_source).

State: work/olci_l2/<s3a|s3b>.csv (key, L1 name, status, detail), so a
granule is not redone unless its L1 version changes; "no-overlap" (l2gen
found no pixels in the box) is recorded too.

Usage:
  /usr/bin/python3 moda/process_olci_l2.py --sensor s3a --start 2026-01-01 --end 2026-12-30 --workers 16 [--dry-run]
"""
import argparse
import concurrent.futures as cf
import csv
import datetime as dt
import fcntl
import logging
import os
import shutil
import subprocess
import sys
import time
import zipfile

import requests
from netCDF4 import Dataset

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C  # noqa: E402

log = logging.getLogger("olci_l2")
CMR = "https://cmr.earthdata.nasa.gov/search/granules.umm_json"
SHORT = {"s3a": "OLCIS3A_L1_EFR", "s3b": "OLCIS3B_L1_EFR"}
MARGIN = 0.05                                   # deg, l2gen crop margin
OCSSW_ENV = dict(os.environ, OCSSWROOT=C.OCSSWROOT, OCDATAROOT=f"{C.OCSSWROOT}/share",
                 LIB3_BIN=f"{C.OCSSWROOT}/opt/bin", OCVARROOT=f"{C.OCSSWROOT}/var",
                 PATH=f"{C.OCSSWROOT}/bin:{C.OCSSWROOT}/opt/bin:" + os.environ.get("PATH", ""))
FIELDS = ["key", "l1", "status", "detail", "finished"]
_session = None


# ---------------------------------------------------------------- CMR
def l1_parts(name):
    """S3A_OL_1_EFR____<start>_<stop>_<created>_..._<NR|NT>_<baseline>.zip"""
    p = name[16:].replace(".zip", "").split("_")
    return dict(start=p[0], created=p[2], timeliness=p[-2], baseline=p[-1])


def cmr_l1(short, start, end):
    """{sensing start: (name, url)} - best version per granule."""
    b = C.OLCI_BOX
    best, page = {}, 1
    while True:
        for attempt in range(4):
            try:
                r = requests.get(CMR, params={
                    "short_name": short, "provider": "OB_DAAC",
                    "bounding_box": f"{b['west']},{b['south']},{b['east']},{b['north']}",
                    "temporal": f"{start}T00:00:00Z,{end}T23:59:59Z",
                    "page_size": 2000, "page_num": page, "sort_key": "start_date"}, timeout=120)
                r.raise_for_status()
                items = r.json()["items"]
                break
            except (requests.RequestException, ValueError):
                if attempt == 3:
                    raise
                time.sleep(20 * (attempt + 1))
        for it in items:
            urls = [u["URL"] for u in it["umm"].get("RelatedUrls", [])
                    if u.get("Type") == "GET DATA" and u["URL"].endswith(".zip")]
            if not urls:
                continue
            name = os.path.basename(urls[0])
            q = l1_parts(name)
            rank = (q["timeliness"] == "NT", q["created"], q["baseline"])
            if q["start"] not in best or rank > best[q["start"]][0]:
                best[q["start"]] = (rank, name, urls[0])
        if len(items) < 2000:
            return {k: (v[1], v[2]) for k, v in best.items()}
        page += 1


# ---------------------------------------------------------------- one granule
def session():
    global _session
    if _session is None:
        _session = requests.Session()
    return _session


def download(url, dest):
    tmp = dest + ".part"
    for attempt in range(4):
        try:
            with session().get(url, stream=True, timeout=(30, 600)) as r:
                r.raise_for_status()
                with open(tmp, "wb") as fh:
                    for chunk in r.iter_content(1 << 20):
                        fh.write(chunk)
            if not zipfile.is_zipfile(tmp):
                raise RuntimeError("not a zip file")
            os.replace(tmp, dest)
            return
        except (requests.RequestException, RuntimeError):
            if attempt == 3:
                raise
            time.sleep(60 * (attempt + 1))


def run(cmd, cwd, timeout):
    p = subprocess.run(cmd, cwd=cwd, env=OCSSW_ENV, capture_output=True, text=True,
                       timeout=timeout)
    return p.returncode, p.stdout + p.stderr


def out_name(sensor, key):
    return f"{sensor.upper()}_OLCI_EFR.{key}.L2.OC.nc"


def process(sensor, key, l1name, url, dest_dir):
    """Returns (status, detail)."""
    work = f"{C.SCRATCH_ROOT}/olci_l2_{sensor}_{key}"
    C.safe_rmtree(work)
    os.makedirs(work)
    t0 = time.time()
    try:
        z = f"{work}/{l1name}"
        download(url, z)
        with zipfile.ZipFile(z) as zf:
            zf.extractall(work)
        os.remove(z)
        safe = [d for d in os.listdir(work) if d.endswith(".SEN3")]
        if len(safe) != 1:
            raise RuntimeError(f"unzip: {safe}")
        manifest = f"{work}/{safe[0]}/xfdumanifest.xml"
        rc, out = run(["getanc", manifest], work, 1800)
        anc = f"{work}/xfdumanifest.xml.anc"
        if rc != 0 or not os.path.exists(anc):
            raise RuntimeError(f"getanc rc={rc}: {out[-500:]}")
        b = C.OLCI_BOX
        l2 = f"{work}/l2.nc"
        with open(f"{work}/l2gen.par", "w") as f:
            f.write(f"ifile={manifest}\nofile={l2}\npar={anc}\nsuite=OC\n"
                    f"l2prod={C.OLCI_L2PROD}\n"
                    f"north={b['north'] + MARGIN}\nsouth={b['south'] - MARGIN}\n"
                    f"east={b['east'] + MARGIN}\nwest={b['west'] - MARGIN}\n")
        rc, out = run(["l2gen", "par=l2gen.par"], work, 7200)
        open(f"{work}/l2gen.log", "w").write(out)
        if rc != 0 or not os.path.exists(l2):
            low = out.lower()
            if "no pixels" in low or "outside" in low or "no valid" in low or "not in" in low:
                return "no-overlap", out.strip().splitlines()[-1][:200] if out.strip() else ""
            raise RuntimeError(f"l2gen rc={rc}: {out[-800:]}")
        with Dataset(l2, "a") as d:                       # provenance + read check
            d.l1_source = l1name
            d.l2gen_par = open(f"{work}/l2gen.par").read()
            d.processed_by = (f"USF IMaRS DB_vpy process_olci_l2.py, OCSSW {C.OCSSWROOT} "
                              f"(l2gen, NASA OLCI defaults, suite OC + nflh)")
        with Dataset(l2) as d:
            for v in d["geophysical_data"].variables.values():
                v[(0,) * v.ndim]
            shape = d["navigation_data"]["latitude"].shape
        dst = f"{dest_dir}/{out_name(sensor, key)}"
        shutil.copyfile(l2, dst + ".part")
        if os.path.getsize(dst + ".part") != os.path.getsize(l2):
            raise RuntimeError("size mismatch on pgs")
        os.replace(dst + ".part", dst)
        return "stored", (f"{shape[0]}x{shape[1]}, {os.path.getsize(dst) / 1e6:.1f} MB, "
                          f"{time.time() - t0:.0f} s")
    finally:
        C.safe_rmtree(work)


def job(sensor, key, l1name, url, dest_dir):
    try:
        st, det = process(sensor, key, l1name, url, dest_dir)
    except Exception as e:  # noqa: BLE001 - recorded, retried next run
        st, det = "failed", str(e)[-500:].replace("\n", " ")
    return dict(key=key, l1=l1name, status=st, detail=det,
                finished=dt.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"))


# ---------------------------------------------------------------- main
def load_state(path):
    try:
        with open(path) as f:
            return {r["key"]: r for r in csv.DictReader(f)}
    except OSError:
        return {}


def save_state(path, state):
    tmp = path + ".part"
    with open(tmp, "w", newline="") as f:
        w = csv.DictWriter(f, FIELDS)
        w.writeheader()
        for k in sorted(state):
            w.writerow({x: state[k].get(x, "") for x in FIELDS})
    os.replace(tmp, path)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sensor", required=True, choices=sorted(SHORT))
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--retry-failed", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    if a.workers > 24:
        ap.error("at most 24 workers (machine has 40 cores, shared)")
    C.check_mounts()
    if not C.pgs_ok():
        print("/srv/pgs not reachable - exiting")
        return 2
    dest = f"{C.OLCI_L2_ROOT}/L2_OLCI{a.sensor.upper()}_l2gen"
    state_dir = os.path.join(C.CODE_DIR, "work", "olci_l2")
    for d in (dest, state_dir, C.SCRATCH_ROOT, C.LOG_DIR, C.LOCK_DIR):
        os.makedirs(d, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(), logging.FileHandler(
                            f"{C.LOG_DIR}/olci_l2_{a.sensor}_{dt.date.today():%Y%m%d}.log")])
    lock = open(f"{C.LOCK_DIR}/olci_l2_{a.sensor}.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log.error("another process_olci_l2 run (%s) holds the lock - exiting", a.sensor)
        return 2
    spath = f"{state_dir}/{a.sensor}.csv"
    state = load_state(spath)
    cands = cmr_l1(SHORT[a.sensor], a.start, a.end)
    todo = []
    for key, (name, url) in sorted(cands.items()):
        s = state.get(key)
        if s and s["l1"] == name and (s["status"] in ("stored", "no-overlap")
                                      or (s["status"] == "failed" and not a.retry_failed)):
            if not (s["status"] == "stored" and not os.path.exists(f"{dest}/{out_name(a.sensor, key)}")):
                continue
        todo.append((key, name, url))
    log.info("%s %s..%s: %d L1 granules at CMR (best versions), %d to process -> %s",
             a.sensor, a.start, a.end, len(cands), len(todo), dest)
    if a.dry_run:
        for t in todo[:20]:
            log.info("  would process %s %s", t[0], t[1])
        return 0
    counts = {}
    with cf.ProcessPoolExecutor(max_workers=a.workers) as pool:
        futs = [pool.submit(job, a.sensor, k, n, u, dest) for k, n, u in todo]
        for fut in cf.as_completed(futs):
            r = fut.result()
            state[r["key"]] = r
            save_state(spath, state)
            counts[r["status"]] = counts.get(r["status"], 0) + 1
            log.info("%s %s %s", r["key"], r["status"], r["detail"])
    log.info("done: %s", counts)
    return 1 if counts.get("failed") else 0


if __name__ == "__main__":
    sys.exit(main())
