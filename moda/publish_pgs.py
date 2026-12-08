#!/usr/bin/env python3
"""
publish_pgs.py - Copy new/changed _v2 outputs from the local master
(/mnt/bay4/gom) to /srv/pgs/rois2/gom. Catches up after /srv/pgs outages.

rsync without --delete (never removes anything on /srv/pgs); rsync writes to
a temporary name and renames, so readers never see partial files.
Exit 3 if /srv/pgs is unreachable (try again later).

Usage:  /usr/bin/python3 moda/publish_pgs.py
"""
import datetime as dt
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C  # noqa: E402

PRODUCTS = ["L3_1D_moda_v2/OC"]          # extend as stages are added


def main():
    C.check_mounts()
    if not C.pgs_ok():
        print(f"{dt.datetime.utcnow():%F %T} /srv/pgs unreachable - publish skipped")
        return 3
    rc_all = 0
    for rel in PRODUCTS:
        src, dst = f"{C.MASTER_ROOT}/{rel}", f"{C.PGS_ROOT}/{rel}"
        if not os.path.isdir(src):
            continue
        os.makedirs(dst, exist_ok=True)
        cmd = ["ionice", "-c3", "rsync", "-rt", "--stats", "--exclude", "*.part",
               f"{src}/", f"{dst}/"]
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=6 * 3600)
            rc = p.returncode
            n = [l for l in p.stdout.splitlines()
                 if l.startswith("Number of regular files transferred")]
            print(f"{dt.datetime.utcnow():%F %T} {rel}: rc={rc} {n[0] if n else ''}")
            if rc:
                print(p.stderr[-1000:])
        except subprocess.TimeoutExpired:
            rc = 124
            print(f"{rel}: rsync timed out")
        rc_all = rc_all or rc
    return rc_all


if __name__ == "__main__":
    sys.exit(main())
