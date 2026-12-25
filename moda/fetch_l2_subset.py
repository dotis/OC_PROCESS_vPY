#!/usr/bin/env python3
"""
fetch_l2_subset.py - fetch NASA L2 granules over a region box, cut them to
the box (OCSSW lonlat2pixline + l2extract) and store only the cut files on
/srv/pgs (the L2 store; user 2026-12-19/21).

Per granule listed by CMR for the box and date range:
  1. skip if the cut file is already there (same name = same version), or
     the granule is recorded as not reaching the box;
  2. download the full granule to the bay2 scratch disk (.part, HDF5 check);
  3. lonlat2pixline -> pixel/line range of the box; none -> "no-overlap"
     (recorded, not fetched again);
  4. l2extract to that range (all variables, all wavelengths); the cut is
     opened and every geophysical variable read once;
  5. copied to <dest>/<NASA name> on pgs (.part, size check, rename); the
     scratch files are removed.
Finals replace NRT: when a final cut is stored, the NRT cut of the same
granule is removed. A file whose version differs from CMR's current one is
replaced the same way (the old file is removed after the new one is in place).

Products (--product): pace_aop (all Rrs bands), pace_bgc, pace_iop,
olci_s3a, olci_s3b (NASA EFR full-resolution L2 OC), noaa20_oc,
noaa21_oc (VIIRS L2 OC; use --region gom). --nrt uses the NRT
collection (for the days the finals do not cover yet).

Usage:
  /usr/bin/python3 moda/fetch_l2_subset.py --product pace_aop --region florida \\
      --start 2024-03-05 --end 2026-12-20 --workers 4 [--nrt] [--dry-run]
State/log: work/l2_subset/<region>_<product>.{csv,no_overlap.txt}
"""
import argparse
import concurrent.futures as cf
import csv
import datetime as dt
import fcntl
import logging
import os
import re
import shutil
import subprocess
import sys
import time

import requests
from netCDF4 import Dataset

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C  # noqa: E402

log = logging.getLogger("l2subset")
CMR = "https://cmr.earthdata.nasa.gov/search/granules.umm_json"

# region boxes: west, south, east, north (user 2026-12-21: florida)
# gom = the GOM product box (config.BOX), for NOAA-20/21 (user 2026-12-24)
REGIONS = {"florida": (-89.0, 24.0, -79.5, 31.0),
           "gom": (C.BOX["west"], C.BOX["south"], C.BOX["east"], C.BOX["north"])}
REGION_ROOT = {"florida": "/srv/pgs/rois2/florida", "gom": C.PGS_ROOT}

PRODUCTS = {
    "pace_aop": dict(final="PACE_OCI_L2_AOP", nrt="PACE_OCI_L2_AOP_NRT", dir="L2_pace_v2/AOP"),
    "pace_bgc": dict(final="PACE_OCI_L2_BGC", nrt="PACE_OCI_L2_BGC_NRT", dir="L2_pace_v2/BGC"),
    "pace_iop": dict(final="PACE_OCI_L2_IOP", nrt="PACE_OCI_L2_IOP_NRT", dir="L2_pace_v2/IOP"),
    # OLCI: fill in the existing florida folders (user 2026-12-21; they hold
    # full granules from the legacy MATLAB fetch, now stopped; new ones are cut)
    "olci_s3a": dict(final="OLCIS3A_L2_EFR_OC", nrt="OLCIS3A_L2_EFR_OC_NRT", dir="L2_OLCIS3A_R2022_0/OC"),
    "olci_s3b": dict(final="OLCIS3B_L2_EFR_OC", nrt="OLCIS3B_L2_EFR_OC_NRT", dir="L2_OLCIS3B_R2022_0/OC"),
    # VIIRS NOAA-20 (JPSS1, R2022.0, from 2017-11-29) and NOAA-21 (JPSS2,
    # R2025.0, from 2022-11-10) L2 OC, region gom (user 2026-12-24). No L2 SST
    # from OB.DAAC for these two (J1 final SST has no granules in CMR, its NRT
    # ended 2026-02-12; J2 has none).
    "noaa20_oc": dict(final="VIIRSJ1_L2_OC", nrt="VIIRSJ1_L2_OC_NRT", dir="L2_VJ1_r2022/OC"),
    "noaa21_oc": dict(final="VIIRSJ2_L2_OC", nrt="VIIRSJ2_L2_OC_NRT", dir="L2_VJ2_r2025/OC"),
}
OCSSW_ENV = dict(os.environ, OCSSWROOT=C.OCSSWROOT,
                 OCDATAROOT=os.path.join(C.OCSSWROOT, "share"))
_session = None                     # one login session per worker process


# ---------------------------------------------------------------- CMR
def cmr_granules(short_name, box, start, end):
    """[(name, url)] for every granule intersecting the box."""
    out, page = [], 1
    w, s, e, n = box
    while True:
        for attempt in range(4):
            try:
                r = requests.get(CMR, params={
                    "short_name": short_name, "provider": "OB_CLOUD",
                    "bounding_box": f"{w},{s},{e},{n}",
                    "temporal": f"{start}T00:00:00Z,{end}T23:59:59Z",
                    "page_size": 2000, "page_num": page,
                    "sort_key": "start_date"}, timeout=120)
                r.raise_for_status()
                items = r.json()["items"]
                break
            except (requests.RequestException, ValueError):
                if attempt == 3:
                    raise
                time.sleep(20 * (attempt + 1))
        for it in items:
            urls = [u["URL"] for u in it["umm"].get("RelatedUrls", [])
                    if u.get("Type") == "GET DATA" and u["URL"].endswith(".nc")]
            if urls:            # file name from the link (OLCI GranuleURs differ:
                out.append((os.path.basename(urls[0]), urls[0]))   # OLCIS3A_L2_EFR_OC_<file>_2022.0)
        if len(items) < 2000:
            return out
        page += 1


def granule_key(name):
    """PACE_OCI.20240305T180543.L2.OC_AOP.V3_2.NRT.nc -> PACE_OCI.20240305T180543"""
    return ".".join(name.split(".")[:2])


# ---------------------------------------------------------------- one granule
def session():
    """Per-process session: the Earthdata login cookie is reused, so each
    download does not go through the login redirect again (502s seen when
    every download logged in)."""
    global _session
    if _session is None:
        _session = requests.Session()
    return _session


GETFILE = "https://oceandata.sci.gsfc.nasa.gov/getfile/"


def _get(url, tmp, tries, wait):
    for attempt in range(tries):
        try:
            with session().get(url, stream=True, timeout=(30, 600)) as r:
                r.raise_for_status()
                with open(tmp, "wb") as fh:
                    for chunk in r.iter_content(1 << 20):
                        fh.write(chunk)
            return
        except requests.RequestException:
            if attempt == tries - 1:
                raise
            time.sleep(wait * (attempt + 1))


def download(url, dest):
    """Cloud (CMR) link first; some granules return 502 there every time
    (2026-12-21, e.g. PACE_OCI.20240408T181326) while OB.DAAC's getfile
    server delivers them, so getfile is the fallback."""
    tmp = dest + ".part"
    try:
        _get(url, tmp, 2, 30)
    except requests.RequestException:
        _get(GETFILE + os.path.basename(dest), tmp, 4, 60)
    with open(tmp, "rb") as fh:
        if fh.read(8) != b"\x89HDF\r\n\x1a\n":
            os.remove(tmp)
            raise RuntimeError("not a netCDF4/HDF5 file")
    os.replace(tmp, dest)


def pixline(path, box):
    w, s, e, n = box
    p = subprocess.run([f"{C.OCSSWROOT}/bin/lonlat2pixline", path, str(w), str(s), str(e), str(n)],
                       capture_output=True, text=True, env=OCSSW_ENV, timeout=600)
    vals = dict(re.findall(r"^(sline|eline|spixl|epixl)=(\d+)$", p.stdout, re.M))
    if p.returncode == 100:           # lonlat2pixline: box not in the granule
        return None
    if len(vals) < 4:
        # anything else is an error, not "no overlap" (2026-12-25: NOAA-21
        # crashed, rc=134, missing share/viirs/j2, and all 4,781 granules
        # were recorded as no-overlap)
        raise RuntimeError(f"lonlat2pixline rc={p.returncode}: {(p.stdout + p.stderr)[-300:]}")
    return {k: int(v) for k, v in vals.items()}


def check_file(path):
    """Opens; every geophysical variable readable; returns (lines, pixels)."""
    with Dataset(path) as d:
        g = d["geophysical_data"]
        if not g.variables:
            raise RuntimeError("no geophysical variables")
        for v in g.variables.values():
            v[(0,) * v.ndim]
        return len(d.dimensions["number_of_lines"]), len(d.dimensions["pixels_per_line"])


def process(name, url, dest_dir, box, scratch):
    """Download, cut, store. Returns (status, detail)."""
    work = f"{scratch}/{name}.d"
    C.safe_rmtree(work)
    os.makedirs(work)
    try:
        full = f"{work}/{name}"
        download(url, full)
        pl = pixline(full, box)
        if pl is None:
            return "no-overlap", ""
        if pl["epixl"] <= pl["spixl"] or pl["eline"] <= pl["sline"]:
            # box touches only the last pixel column/line of the swath:
            # l2extract cannot cut a 1-pixel strip (2026-12-22, 4 PACE granules)
            return "no-overlap", f"1-pixel edge sliver {pl}"
        cut = f"{work}/cut.nc"
        p = subprocess.run([f"{C.OCSSWROOT}/bin/l2extract", f"ifile={full}", f"ofile={cut}",
                            f"spix={pl['spixl']}", f"epix={pl['epixl']}",
                            f"sline={pl['sline']}", f"eline={pl['eline']}"],
                           capture_output=True, text=True, env=OCSSW_ENV, timeout=1800)
        if p.returncode != 0 or not os.path.exists(cut):
            raise RuntimeError(f"l2extract rc={p.returncode}: {p.stdout[-500:]} {p.stderr[-500:]}")
        nl, npx = check_file(cut)
        dst = f"{dest_dir}/{name}"
        shutil.copyfile(cut, dst + ".part")
        if os.path.getsize(dst + ".part") != os.path.getsize(cut):
            raise RuntimeError("size mismatch on pgs")
        os.replace(dst + ".part", dst)
        return "stored", f"{nl}x{npx} lines x pixels, {os.path.getsize(dst) / 1e6:.1f} MB " \
                         f"(full {os.path.getsize(full) / 1e6:.0f} MB)"
    finally:
        C.safe_rmtree(work)


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--product", required=True, choices=sorted(PRODUCTS))
    ap.add_argument("--region", default="florida", choices=sorted(REGIONS))
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--nrt", action="store_true", help="use the NRT collection")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    P = PRODUCTS[args.product]
    box = REGIONS[args.region]
    dest = f"{REGION_ROOT[args.region]}/{P['dir']}"
    state_dir = os.path.join(C.CODE_DIR, "work", "l2_subset")
    os.makedirs(state_dir, exist_ok=True)
    os.makedirs(C.LOG_DIR, exist_ok=True)
    stem = f"{state_dir}/{args.region}_{args.product}"
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(),
                                  logging.FileHandler(f"{C.LOG_DIR}/l2_subset_{args.region}_"
                                                      f"{args.product}_{dt.date.today():%Y%m%d}.log")])
    lockf = open(f"{C.LOCK_DIR}/l2_subset_{args.region}_{args.product}.lock", "w")
    try:
        fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise SystemExit("another run for this region/product is active")
    if not os.path.ismount("/mnt/bay2"):
        raise SystemExit("/mnt/bay2 (scratch) not mounted")
    if not C.pgs_ok():
        raise SystemExit("/srv/pgs not reachable")
    os.makedirs(dest, exist_ok=True)
    scratch = f"{C.SCRATCH_ROOT}/l2_subset_{args.region}_{args.product}"
    os.makedirs(scratch, exist_ok=True)

    granules = cmr_granules(P["nrt"] if args.nrt else P["final"], box, args.start, args.end)
    have = {f for f in os.listdir(dest) if f.endswith(".nc")}
    by_key = {}
    for f in have:
        by_key.setdefault(granule_key(f), []).append(f)
    no_overlap = set()
    if os.path.exists(f"{stem}.no_overlap.txt"):
        with open(f"{stem}.no_overlap.txt") as fh:
            no_overlap = {ln.strip() for ln in fh if ln.strip()}

    todo = []
    for name, url in granules:
        if name in have or name in no_overlap:
            continue
        others = by_key.get(granule_key(name), [])
        if args.nrt and any(".NRT." not in o for o in others):
            continue                      # a final is already stored
        todo.append((name, url, others))
    log.info("%s %s %s..%s: %d granules at CMR, %d to fetch -> %s", args.product,
             "NRT" if args.nrt else "final", args.start, args.end, len(granules), len(todo), dest)
    if args.dry_run:
        for name, _, others in todo[:20]:
            log.info("  would fetch %s%s", name, f" (replaces {others})" if others else "")
        return 0

    new = not os.path.exists(f"{stem}.csv")
    counts = {}
    with open(f"{stem}.csv", "a", newline="") as fh, cf.ProcessPoolExecutor(args.workers) as ex:   # HDF5 is not thread-safe
        w = csv.writer(fh)
        if new:
            w.writerow(["utc", "granule", "status", "detail", "removed"])
        futs = {ex.submit(process, n, u, dest, box, scratch): (n, o) for n, u, o in todo}
        for fu in cf.as_completed(futs):
            name, others = futs[fu]
            removed = []
            try:
                status, detail = fu.result()
            except Exception as e:  # noqa: BLE001 - logged; retried next run
                status, detail = "failed", str(e)[-300:]
            if status == "stored":
                for o in others:          # NRT or an older version of the same granule
                    if o != name and os.path.exists(f"{dest}/{o}"):
                        os.remove(f"{dest}/{o}")
                        removed.append(o)
            elif status == "no-overlap":
                with open(f"{stem}.no_overlap.txt", "a") as nf:
                    nf.write(name + "\n")
            counts[status] = counts.get(status, 0) + 1
            w.writerow([dt.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"), name, status,
                        detail, " ".join(removed)])
            fh.flush()
            if status != "stored" or sum(counts.values()) % 50 == 0:
                log.info("%s %s %s %s | %s", name, status, detail, removed or "", counts)
    log.info("done: %s", counts)
    return 1 if counts.get("failed") else 0


if __name__ == "__main__":
    sys.exit(main())
