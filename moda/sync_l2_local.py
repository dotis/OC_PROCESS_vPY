#!/usr/bin/env python3
"""
sync_l2_local.py - Mirror the shared L2 folders on /srv/pgs to the local SSD.

Add/update only (rsync without --delete): a file removed from the shared
folder stays in the local mirror, and nothing on /srv/pgs is ever changed.
Granules retired by update_l2_reprocessed.py (work/l2_update/superseded.txt)
are excluded so they are not copied back.
If /srv/pgs is unreachable the sync is skipped (exit 3) and processing
continues on the existing local copy.

Usage:  /usr/bin/python3 moda/sync_l2_local.py                  # MODIS-Aqua
        /usr/bin/python3 moda/sync_l2_local.py --sensor vsnpp   # VIIRS-SNPP (OC only)
        /usr/bin/python3 moda/sync_l2_local.py --sensor moda_sst4  # *.L2.SST4* only
"""
import datetime as dt
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C  # noqa: E402


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--sensor", default="moda", choices=sorted(C.SENSORS))
    args = ap.parse_args()
    S = C.SENSORS[args.sensor]
    C.check_mounts()
    if not C.pgs_ok():
        print(f"{dt.datetime.utcnow():%F %T} /srv/pgs unreachable - sync skipped")
        return 3
    rc_all = 0
    for key, src in S["shared"].items():
        dst = f"{S['local_root']}/{key}"
        os.makedirs(dst, exist_ok=True)
        cmd = ["ionice", "-c3", "nice", "-n", "15", "rsync", "-rt", "--stats",
               "--exclude", "*.part", "--exclude", "*.1"]
        # granules retired by update_l2_reprocessed.py must not come back
        sup = os.path.join(C.CODE_DIR, "work", "l2_update",
                           "superseded.txt" if args.sensor == "moda"
                           else f"superseded_{args.sensor}.txt")
        if key == S["archive"] and os.path.exists(sup):
            cmd += ["--exclude-from", sup]
        if S["product"] == "OC":
            cmd += ["--exclude", "SSTN/", "--exclude", "*.SST*"]
        else:                               # only this product's L2 files
            cmd += ["--include", f"*.L2.{S['product']}.*nc", "--exclude", "*"]
        cmd += [f"{src}/", f"{dst}/"]
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=6 * 3600)
            rc = p.returncode
            n = [l for l in p.stdout.splitlines()
                 if l.startswith("Number of regular files transferred")]
            print(f"{dt.datetime.utcnow():%F %T} {key}: rc={rc} {n[0] if n else ''}")
            if rc:
                print(p.stderr[-1000:])
        except subprocess.TimeoutExpired:
            rc = 124
            print(f"{key}: rsync timed out")
        rc_all = rc_all or rc
    return rc_all


if __name__ == "__main__":
    sys.exit(main())
