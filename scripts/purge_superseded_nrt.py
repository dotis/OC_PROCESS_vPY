#!/usr/bin/env python3
"""
purge_superseded_nrt.py - Delete NRT L2 files for which the corresponding
final (science-quality) file now exists in the same directory.

OB.DAAC naming: final   AQUA_MODIS.20251121T100000.L2.SST4.nc
                NRT     AQUA_MODIS.20251121T100000.L2.SST4.NRT.nc
The NRT file is superseded once the final version of the SAME granule
(same base name) is present.

Usage:
  python3 scripts/purge_superseded_nrt.py --dirs DIR [DIR ...] [--dry-run]
"""
import argparse
import os
import re

NRT_RE = re.compile(r"^(?P<base>.+\.L2\..+)\.NRT\.nc$")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dirs", nargs="+", required=True)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    total_removed = 0
    for d in args.dirs:
        files = os.listdir(d)
        finals = {f.replace(".V3_2", "") for f in files
                  if not f.endswith(".NRT.nc") and not f.endswith(".V3_2.NRT.nc")}
        nrt = [f for f in files if ".NRT." in f]
        removed = kept = 0
        for f in nrt:
            m = NRT_RE.match(f)
            base = (m.group("base") + ".nc") if m else \
                (f.replace(".V3_2", "").replace(".NRT.nc", ".nc"))
            if base in finals:
                if not args.dry_run:
                    os.remove(os.path.join(d, f))
                removed += 1
            else:
                kept += 1
        print(f"{d}: {removed} NRT file(s) superseded "
              f"{'(dry run, not deleted)' if args.dry_run else 'DELETED'}, "
              f"{kept} NRT file(s) kept (no final counterpart yet)")
        total_removed += removed
    print(f"total superseded NRT removed: {total_removed}")


if __name__ == "__main__":
    main()
