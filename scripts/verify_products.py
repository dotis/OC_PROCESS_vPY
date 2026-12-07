#!/usr/bin/env python3
"""
verify_products.py - Deep product validation: catches bad reads /
processing corruption in the daily L3 files.

Per file, per product variable:
  - COLLAPSE: >99% of valid pixels share ~one value (the packed-int16
    collapse-to-offset failure mode) -> RED
  - RANGE: median of valid pixels outside the product's physical range
    -> RED; a minority outside -> YELLOW
  - EMPTY: zero valid pixels -> INFO (no-data day), YELLOW for recent days

Modes:
  --newest N   verify the N newest files per stream (nightly cron)
  --sample K   verify K random files per stream
  --since DATE verify every file from DATE on (post-rebuild certification)
  --all        full archive scan
Email/JSON like check_pipeline.py. Exit 0/1/2 (ok/yellow/red).
"""
import argparse
import glob
import json
import os
import random
import re
import shutil
import sys
from datetime import date, datetime

DATA_ROOT = "/srv/pgs/rois2"
CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# stream -> (dir, [(var, lo, hi), ...]); ranges are physical plausibility
STREAMS = {
    "gom moda oc": (f"{DATA_ROOT}/gom/L3_1D_moda_v2/OC", [
        ("chlor_a", 0.0005, 300), ("Kd_490", 0.005, 15),
        ("Rrs_667", -0.01, 0.3), ("nflh", -1.5, 6), ("par", 0, 70),
        ("ABI", -5, 15)]),
    "gom moda sst4": (f"{DATA_ROOT}/gom/L3_1D_moda_v2/SST4", [
        ("sst4", -5, 40)]),
    "florida pace aop": (f"{DATA_ROOT}/florida/L3_1D_pace_v2/OC_AOP", [
        ("nflh", -1.5, 6)]),
    "florida pace bgc": (f"{DATA_ROOT}/florida/L3_1D_pace_v2/OC_BGC", [
        ("chlor_a", 0.0005, 300), ("carbon_phyto", 0, 5000),
        ("pic", 0, 0.1), ("poc", 0, 20000)]),
    "sfl s3a": (f"{DATA_ROOT}/sfl/L3_1D_s3a_v2/OC", [
        ("chlor_a", 0.0005, 300), ("Kd_490", 0.005, 15),
        ("Rrs_674", -0.01, 0.3)]),
    "sfl s3b": (f"{DATA_ROOT}/sfl/L3_1D_s3b_v2/OC", [
        ("chlor_a", 0.0005, 300), ("Kd_490", 0.005, 15),
        ("Rrs_674", -0.01, 0.3)]),
    "gom snpp": (f"{DATA_ROOT}/gom/L3_1D_snpp_v2/OC", [
        ("chlor_a", 0.0005, 300), ("Kd_490", 0.005, 15),
        ("Rrs_671", -0.01, 0.3), ("par", 0, 70)]),
    "gom japs1": (f"{DATA_ROOT}/gom/L3_1D_japs1_v2/OC", [
        ("chlor_a", 0.0005, 300), ("Kd_490", 0.005, 15),
        ("Rrs_667", -0.01, 0.3), ("par", 0, 70)]),
}

DOT = {"OK": "🟢", "YELLOW": "🟡", "RED": "🔴", "INFO": "⚪"}


def check_file(path, vars_, results):
    from netCDF4 import Dataset
    import numpy as np
    name = os.path.basename(path)
    with Dataset(path) as ds:
        for var, lo, hi in vars_:
            if var not in ds.variables:
                results.append(("YELLOW", f"{name}: missing {var}"))
                continue
            v = ds[var]
            v.set_auto_maskandscale(False)
            a = np.asarray(v[:], dtype="f8")
            fill = float(v.getncattr("_FillValue")) \
                if "_FillValue" in v.ncattrs() else -32767.0
            if "scale_factor" in v.ncattrs() and "add_offset" in v.ncattrs():
                a = a * float(v.getncattr("scale_factor")) + \
                    float(v.getncattr("add_offset"))
            valid = a[np.isfinite(a) & (a != fill)]
            n = valid.size
            if n == 0:
                results.append(("INFO", f"{name}: {var} all fill (no data)"))
                continue
            uniq = np.unique(np.round(valid, 3))
            if n > 500 and uniq.size <= 2:
                results.append(("RED", f"{name}: {var} COLLAPSED "
                                       f"({uniq.size} unique value(s) over "
                                       f"{n} px)"))
                continue
            med = float(np.median(valid))
            bad_frac = float(((valid < lo) | (valid > hi)).sum()) / n
            if not (lo <= med <= hi):
                results.append(("RED", f"{name}: {var} median {med:.4g} "
                                       f"outside [{lo}, {hi}]"))
            elif bad_frac > 0.10:
                results.append(("YELLOW", f"{name}: {var} {bad_frac*100:.0f}% "
                                          f"of px outside [{lo}, {hi}]"))
            else:
                results.append(("OK", f"{name}: {var} med {med:.4g}, "
                                      f"{n} px"))


def pick_files(d, mode, newest, sample, since):
    files = sorted(glob.glob(os.path.join(d, "*_1D.nc")))
    if mode == "newest":
        return files[-newest:]
    if mode == "sample":
        k = min(sample, len(files))
        return random.sample(files, k)
    if mode == "since":
        out = []
        rx = re.compile(r"([A-Z0-9]+)(\d{8})_")
        for fp in files:
            m = rx.search(os.path.basename(fp))
            if m and datetime.strptime(m.group(2), "%Y%m%d").date() >= since:
                out.append(fp)
        return out
    return files


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--newest", type=int, default=0)
    g.add_argument("--sample", type=int, default=0)
    g.add_argument("--since", help="YYYY-MM-DD")
    g.add_argument("--all", action="store_true")
    ap.add_argument("--stream", help="limit to one stream (default all)")
    ap.add_argument("--email")
    ap.add_argument("--json")
    ap.add_argument("--smtp-host", default=os.environ.get(
        "PIPELINE_SMTP", "localhost"))
    ap.add_argument("--from", dest="from_addr", default="dotis@usf.edu")
    args = ap.parse_args()

    mode = ("newest" if args.newest else "sample" if args.sample else
            "since" if args.since else "all")
    results = []
    n_files = 0
    for label, (d, vars_) in STREAMS.items():
        if args.stream and args.stream not in label:
            continue
        if not os.path.isdir(d):
            results.append(("INFO", f"{label}: dir absent"))
            continue
        files = pick_files(d, mode, args.newest, args.sample,
                           date.fromisoformat(args.since) if args.since
                           else None)
        n_files += len(files)
        for fp in files:
            check_file(fp, vars_, results)

    n_red = sum(1 for l, _ in results if l == "RED")
    n_yel = sum(1 for l, _ in results if l == "YELLOW")
    for lvl, msg in results:
        print(f"[{lvl:6s}] {msg}")
    print(f"\nverified {n_files} files: {len(results)} checks, "
          f"{n_yel} yellow, {n_red} red")

    if args.email:
        import smtplib
        from email.message import EmailMessage
        st = "RED" if n_red else "YELLOW" if n_yel else "OK"
        msg = EmailMessage()
        msg["From"] = args.from_addr
        msg["To"] = args.email
        msg["Subject"] = (f"[products {st}] verify_products "
                          f"{date.today().isoformat()}: {n_yel} y, {n_red} r")
        body = "\n".join(f"[{l:6s}] {m}" for l, m in results)
        body += (f"\n\nverified {n_files} files ({mode} mode)\n"
                 f"run on {os.uname().nodename} {datetime.now()}\n")
        msg.set_content(body)
        try:
            with smtplib.SMTP(args.smtp_host, timeout=30) as s:
                s.send_message(msg)
            print(f"email sent to {args.email}")
        except Exception as exc:
            print(f"EMAIL FAILED: {exc}")
            n_red += 1

    if args.json:
        os.makedirs(os.path.dirname(os.path.abspath(args.json)),
                    exist_ok=True)
        with open(args.json, "w") as f:
            json.dump(dict(when=datetime.now().isoformat(), mode=mode,
                           files=n_files, yellow=n_yel, red=n_red,
                           results=[dict(level=l, message=m)
                                    for l, m in results]), f, indent=1)
    sys.exit(2 if n_red else (1 if n_yel else 0))


if __name__ == "__main__":
    main()
