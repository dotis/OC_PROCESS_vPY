#!/usr/bin/env python3
"""
check_pipeline.py - Daily pipeline health diagnostics (cron-friendly).

For each configured stream, checks:
  - L2 archive: newest granule (from filename dates) age vs limit; count of
    granules in the last 2 days
  - daily L3: newest daily file age vs limit; missing days among the last 5
  - regional subsets: newest file age (same rule)
  - climatology set: expected clim_<y0>_<y1> dir exists
  - composites: newest 8D and MO file ages (informational)
  - ERDDAP (optional --erddap BASE_URL): served dataset reaches 200
  - nightly log: WARN/failed lines since the last "finished" marker
  - disk space on /srv/pgs and /tmp

The email report is a status table with green/yellow/red markers
(emoji, robust across mail clients); a plain-text fallback is attached.

Static streams (SNPP) are reported but never age-alarmed. Streams whose
dirs do not exist yet are INFO ("not set up") and never fail the run.

Output: one line per check [ OK | WARN | FAIL | INFO ], plus a summary.
Exit code: 0 all OK/INFO, 1 any WARN, 2 any FAIL.
Optional: --json PATH writes the result table (for dashboards).

Usage:
  python3 scripts/check_pipeline.py --email dotis@usf.edu \
      --json work/status/pipeline_status.json
  python3 scripts/check_pipeline.py --erddap http://seashell.marine.usf.edu:8080
"""
import argparse
import glob
import json
import os
import re
import shutil
import sys
import time
from datetime import date, datetime, timedelta, timezone

DATA_ROOT = "/srv/pgs/rois2"
CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOGDIR = os.path.join(CODE, "work", "logs")
NIGHTLY_LOG = os.path.join(LOGDIR, "nightly.log")
NIGHTLY_STATUS = os.path.join(CODE, "work", "status", "nightly_last.json")   # moda/nightly.py

# date-coded filename patterns, parsed as YYYYMMDD
DATE_RES = {
    "l2": re.compile(r"\.(\d{8})T"),
    "l3": re.compile(r"(\d{8})_"),
    "comp8d": re.compile(r"(\d{8})_\d{8}_GOM_\w+_8D\.nc$"),     # new pipeline names
    "compmo": re.compile(r"(\d{8})_\d{8}_GOM_\w+_MO\.nc$"),
}

# stream table: age limits in days; static streams never age-alarm
STREAMS = [
    dict(label="gom moda oc",
         l2="/mnt/bay3/gom/L2_moda_local/r2022_OC",       # nightly.py CMR downloads
         l2pat="AQUA_MODIS.*.L2.OC*.nc",
         l3=f"{DATA_ROOT}/gom/L3_1D_moda_v2/OC",
         subsets=[f"{DATA_ROOT}/florida/L3_1D_moda_v2/OC",
                  f"{DATA_ROOT}/nwgom/L3_1D_moda_v2/OC"],
         comp8d="/mnt/bay4/gom/L3_8D_moda_v2/OC",        # local master
         compmo="/mnt/bay4/gom/L3_MO_moda_v2/OC",
         clim=f"{DATA_ROOT}/gom/L3_CLIM_moda_v2/OC",
         active=True, max_age=4),
    dict(label="gom moda sst4",
         l2="/mnt/bay3/gom/L2_moda_sst4_local/r2022_SST4",  # nightly.py CMR downloads
         l2pat="AQUA_MODIS.*.L2.SST4*.nc",
         l3=f"{DATA_ROOT}/gom/L3_1D_moda_v2/SST4",
         subsets=[],
         comp8d="/mnt/bay4/gom/L3_8D_moda_v2/SST4",
         compmo="/mnt/bay4/gom/L3_MO_moda_v2/SST4",
         clim=f"{DATA_ROOT}/gom/L3_CLIM_moda_v2/SST4",
         active=True, max_age=4),
    dict(label="florida pace aop",
         l2=f"{DATA_ROOT}/florida/L2_pace_v2/AOP",          # cut granules (fetch_l2_subset.py)
         l2pat="PACE_OCI.*.OC_AOP*.nc",
         l3=f"{DATA_ROOT}/florida/L3_1D_pace_v2/OC_AOP",
         subsets=[], active=False,
         note="PACE latency is high - no freshness gate for now"),
    dict(label="florida pace bgc",
         l2=f"{DATA_ROOT}/florida/L2_pace_v2/BGC",
         l2pat="PACE_OCI.*.OC_BGC*.nc",
         l3=f"{DATA_ROOT}/florida/L3_1D_pace_v2/OC_BGC",
         subsets=[], active=False,
         note="PACE latency is high - no freshness gate for now"),
    dict(label="florida pace iop",
         l2=f"{DATA_ROOT}/florida/L2_pace_v2/IOP",
         l2pat="PACE_OCI.*.OC_IOP*.nc",
         l3=f"{DATA_ROOT}/florida/L3_1D_pace_v2/OC_IOP",
         subsets=[], active=False,
         note="PACE latency is high - no freshness gate for now"),
    dict(label="sfl s3a",
         l2=f"{DATA_ROOT}/sfl/L2_s3a_r2022/OC",
         l2pat="S3A_OLCI_EFRNT.*.L2.OC*.nc",
         l3=f"{DATA_ROOT}/sfl/L3_1D_s3a_v2/OC",
         subsets=[], active=False,
         note="S3 flows ESA->NASA first - high latency, no gate for now"),
    dict(label="sfl s3b",
         l2=f"{DATA_ROOT}/sfl/L2_s3b_r2022/OC",
         l2pat="S3B_OLCI_EFRNT.*.L2.OC*.nc",
         l3=f"{DATA_ROOT}/sfl/L3_1D_s3b_v2/OC",
         subsets=[], active=False,
         note="S3 flows ESA->NASA first - high latency, no gate for now"),
    dict(label="gom snpp (static)",
         l2=f"{DATA_ROOT}/gom/L2_snpp_r2022/OC",
         l2pat="SNPP_VIIRS.*.L2.OC*.nc",
         l3=f"{DATA_ROOT}/gom/L3_1D_snpp_v2/OC",
         subsets=[], active=False),
    dict(label="gom japs1",
         l2=f"{DATA_ROOT}/gom/L2_japs1_r2022/OC",
         l2pat="JPSS1_VIIRS.*.L2.OC*.nc",
         l3=f"{DATA_ROOT}/gom/L3_1D_japs1_v2/OC",
         subsets=[], active=True, max_age=4),
    dict(label="seus moda",
         l2=f"{DATA_ROOT}/seus/L2_MODA_r2022/OC",
         l2pat="AQUA_MODIS.*.L2.OC*.nc",
         l3=f"{DATA_ROOT}/seus/L3_1D_moda_v2/OC",
         subsets=[], active=True, max_age=4),
    dict(label="seus japs1",
         l2=f"{DATA_ROOT}/seus/L2_JPSS1_r2022/OC",
         l2pat="JPSS1_VIIRS.*.L2.OC*.nc",
         l3=f"{DATA_ROOT}/seus/L3_1D_japs1_v2/OC",
         subsets=[], active=True, max_age=4),
]

# ERDDAP datasetIDs expected once serving is set up (extend as datasets go live)
ERDDAP_DATASETS = ["moda_oc_1d_gom", "moda_sst4_1d_gom", "vsnpp_sstn_1d_gom",
                   "vsnpp_oc_1d_gom",
                   "moda_oc_8d_gom", "moda_oc_mon_gom", "moda_sst4_8d_gom",
                   "moda_sst4_mon_gom", "vsnpp_oc_8d_gom", "vsnpp_oc_mon_gom",
                   "vsnpp_sstn_8d_gom", "vsnpp_sstn_mon_gom"]

# Status semantics (user):
#   green  = healthy
#   red    = data not arriving from upstream (NASA-side, or the feed is off)
#   yellow = OUR processing has an issue
# L2 staleness propagates: if L2 is stale, a stale L3 is also red (it is
# merely the consequence); if L2 is fresh, a stale L3 is our problem.

DOT = {"OK": "🟢", "YELLOW": "🟡", "RED": "🔴", "INFO": "⚪"}


def newest_date(d, pattern, rx):
    """(newest date, count in last 2 days) from date-coded filenames."""
    today = date.today()
    newest = None
    recent = 0
    for fp in glob.glob(os.path.join(d, pattern)):
        m = rx.search(os.path.basename(fp))
        if not m:
            continue
        try:
            ymd = m.group(1)
            dt = datetime.strptime(ymd[:8], "%Y%m%d").date()
        except ValueError:
            continue
        if newest is None or dt > newest:
            newest = dt
        if (today - dt).days <= 2:
            recent += 1
    return newest, recent


def pgs_mount_alive(timeout=20):
    """Probe the CIFS mount in a subprocess with a timeout: a dead server
    makes I/O hang indefinitely, so never touch the mount inline."""
    import subprocess
    try:
        r = subprocess.run(
            ["python3", "-c",
             "import os; os.listdir('/srv/pgs/rois2')[:1]"],
            timeout=timeout, capture_output=True, text=True)
        return r.returncode == 0
    except subprocess.TimeoutExpired:
        return False


def check_disk(results):
    for name, path in (("/srv/pgs", "/srv/pgs"), ("/tmp", "/tmp")):
        try:
            u = shutil.disk_usage(path)
            pct = u.used / u.total * 100
            if pct >= 95:
                results.append(("YELLOW", f"disk {name}: {pct:.0f}% full"))
            elif pct >= 85:
                results.append(("YELLOW", f"disk {name}: {pct:.0f}% full"))
            else:
                results.append(("OK", f"disk {name}: {pct:.0f}% full "
                                      f"({u.free / 1e12:.2f} TB free)"))
        except OSError as exc:
            results.append(("YELLOW", f"disk {name}: cannot stat ({exc}) - "
                                      "disk may be down"))


def check_nightly_log(results):
    if not os.path.exists(NIGHTLY_LOG):
        results.append(("INFO", "nightly log absent (automation not active)"))
        return
    text = open(NIGHTLY_LOG, errors="replace").read()
    tail = text.split("nightly update finished")[-1]
    bad = [ln.strip() for ln in tail.splitlines()
           if "WARN" in ln or "Traceback" in ln or "failed" in ln.lower()]
    if bad:
        results.append(("YELLOW", f"nightly log: {len(bad)} problem line(s); "
                                  f"last: {bad[-1][:100]}"))
    else:
        results.append(("OK", "nightly log clean"))


def check_nightly_status(results):
    """moda/nightly.py summary: ran in the last ~30 h and every step rc=0."""
    if not os.path.exists(NIGHTLY_STATUS):
        results.append(("INFO", "nightly (CMR fetch): no run recorded yet"))
        return
    try:
        st = json.load(open(NIGHTLY_STATUS))
        fin = datetime.strptime(st["finished"], "%Y-%m-%dT%H:%M:%SZ")
    except (OSError, ValueError, KeyError) as exc:
        results.append(("YELLOW", f"nightly status unreadable: {exc}"))
        return
    age_h = (datetime.utcnow() - fin).total_seconds() / 3600
    bad = [f"{r['step']} rc={r['rc']}" for r in st.get("steps", []) if r["rc"]]
    newest = f"newest OC {st.get('newest_oc')}, SST4 {st.get('newest_sst4')}"
    if age_h > 30:
        results.append(("YELLOW", f"nightly (CMR fetch): last run {age_h:.0f} h ago "
                                  f"- not running? ({newest})"))
    elif bad:
        results.append(("YELLOW", f"nightly (CMR fetch): {', '.join(bad)}; "
                                  f"log {st.get('log')}"))
    else:
        results.append(("OK", f"nightly (CMR fetch) OK {st['finished']}; {newest}"))


def check_backup(results):
    """Weekly pgs -> bay4 backup (scripts/backup_pgs.sh): age of LAST_OK."""
    ok = "/mnt/bay4/pgs_backup/LAST_OK"
    if not os.path.exists(ok):
        results.append(("INFO", "pgs backup (bay4): no completed run yet"))
        return
    with open(ok) as f:
        when = f.read().strip()
    age_d = (datetime.now(timezone.utc) - datetime.strptime(
        when, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)).total_seconds() / 86400
    if age_d > 8:
        results.append(("YELLOW", f"pgs backup (bay4): last good run {when} "
                        f"({age_d:.0f} days ago); see work/logs/backup_pgs_*.log"))
    else:
        results.append(("OK", f"pgs backup (bay4): last good run {when}"))


def check_erddap(base, results):
    import urllib.request
    if not base:
        results.append(("INFO", "ERDDAP not configured (--erddap)"))
        return
    if not ERDDAP_DATASETS:
        results.append(("INFO", "ERDDAP: no datasets registered yet"))
        return
    for dsid in ERDDAP_DATASETS:
        try:
            with urllib.request.urlopen(
                    f"{base.rstrip('/')}/erddap/info/{dsid}/index.json",
                    timeout=30) as r:
                results.append(("OK", f"ERDDAP {dsid}: HTTP {r.status}"))
        except Exception as exc:
            results.append(("RED", f"ERDDAP {dsid}: {exc}"))


def run_checks(args, results):
    """All stream + infra checks appended to results as (level, msg)."""
    today = date.today()
    for st in STREAMS:
        label = st["label"]
        if not os.path.isdir(st["l2"]):
            results.append(("INFO", f"{label}: not set up yet"))
            continue
        l2_red = False
        if st.get("l2pat"):
            nd, recent = newest_date(st["l2"], st["l2pat"], DATE_RES["l2"])
            if nd is None:
                n_any = len(os.listdir(st["l2"]))
                if n_any == 0:
                    results.append(("YELLOW", f"{label}: L2 dir empty "
                                              "(backfill pending)"))
                else:
                    results.append(("RED", f"{label}: L2 dir has "
                                           f"{n_any} files but none "
                                           "date-named (naming problem)"))
                l2_red = True
            elif st["active"] and (today - nd).days > st["max_age"]:
                results.append(("RED", f"{label}: L2 newest granule "
                                       f"{nd} ({(today - nd).days}d old, "
                                       f"limit {st['max_age']}d), "
                                       f"{recent} granules/2d - data not "
                                       "arriving"))
                l2_red = True
            else:
                results.append(("OK", f"{label}: L2 newest {nd}, "
                                      f"{recent} granules/2d"))

        l3 = st.get("l3")
        if l3 and os.path.isdir(l3):
            nd, _ = newest_date(l3, "*_1D.nc", DATE_RES["l3"])
            if nd is None:
                results.append(("YELLOW",
                                f"{label}: L3 dir has no daily files"))
            elif st["active"] and (today - nd).days > st["max_age"]:
                lvl = "RED" if l2_red else "YELLOW"
                cause = ("upstream data not arriving"
                         if l2_red else "our processing has not built it")
                results.append((lvl, f"{label}: L3 newest {nd} "
                                     f"({(today - nd).days}d old; {cause})"))
            else:
                have = set()
                for fp in glob.glob(os.path.join(l3, "*_1D.nc")):
                    m = DATE_RES["l3"].search(os.path.basename(fp))
                    if m:
                        try:
                            have.add(datetime.strptime(m.group(1)[:8],
                                                       "%Y%m%d").date())
                        except ValueError:
                            pass
                missing = [str(today - timedelta(days=i))
                           for i in range(1, 6) if today - timedelta(days=i) not in have]
                lvl = "OK" if not missing else "YELLOW"
                results.append((lvl, f"{label}: L3 newest {nd}"
                                     + (f"; missing recent: {', '.join(missing)}"
                                        if missing else "")))
        else:
            results.append(("INFO", f"{label}: L3 not built yet"))

        for sd in st.get("subsets", []):
            if os.path.isdir(sd):
                nd, _ = newest_date(sd, "*_1D.nc", DATE_RES["l3"])
                lvl = ("OK" if nd and (today - nd).days <= st["max_age"]
                       else "YELLOW")
                results.append((lvl, f"{label} subset "
                                     f"{os.path.basename(os.path.dirname(os.path.dirname(sd)))}: "
                                     f"newest {nd}"))
            else:
                results.append(("INFO", f"{label} subset missing: {sd}"))

        cd = st.get("clim")
        if cd:
            subs = (glob.glob(os.path.join(cd, "clim_*")) or
                    sorted(glob.glob(os.path.join(cd, "*_CLIM_*.nc"))))
            if subs:
                results.append(("OK", f"{label}: climatology set "
                                      f"{os.path.basename(subs[-1])}"))
            elif os.path.isdir(cd):
                results.append(("YELLOW", f"{label}: climatology dir exists "
                                          f"but no clim_* set inside"))
            else:
                results.append(("INFO", f"{label}: climatology not built"))

        for key, rx in (("comp8d", DATE_RES["comp8d"]),
                        ("compmo", DATE_RES["compmo"])):
            cd = st.get(key)
            if cd and os.path.isdir(cd):
                pats = "*_8D.nc" if key == "comp8d" else "*_MO.nc"
                newest = None
                for fp in glob.glob(os.path.join(cd, pats)):
                    m = rx.search(os.path.basename(fp))
                    if m:
                        try:
                            dt = datetime.strptime(m.group(1), "%Y%m%d").date()
                        except ValueError:
                            continue
                        newest = max(newest or dt, dt)
                results.append(("INFO", f"{label}: {key} newest "
                                        f"{newest or 'none'}"))


def html_report(results):
    """Group the flat check list into a per-stream HTML table with
    green/yellow/red markers."""
    def esc(s):
        return (s.replace("&", "&amp;").replace("<", "&lt;")
                .replace(">", "&gt;"))

    rows = {}
    extra = []
    for lvl, msg in results:
        parts = msg.split(":", 1)
        if lvl in ("OK", "WARN", "FAIL") and len(parts) == 2 and \
                parts[0] in {s["label"] for s in STREAMS}:
            label, rest = parts
            rows.setdefault(label, []).append((lvl, rest.strip()))
        else:
            extra.append((lvl, msg))
    cols = ["L2", "L3", "Subsets", "Clim", "Composites"]
    h = ["<html><body style='font-family:Menlo,Consolas,monospace;font-size:13px'>",
         "<h3 style='margin-bottom:4px'>Ocean-color pipeline status "
         f"&mdash; {date.today().isoformat()}</h3>",
         "<table border='1' cellpadding='4' cellspacing='0' "
         "style='border-collapse:collapse'>",
         "<tr style='background:#e8eaf0'><th align='left'>Stream</th>"
         + "".join(f"<th align='left'>{c}</th>" for c in cols) + "</tr>"]
    for label in [s["label"] for s in STREAMS]:
        cells = rows.get(label, [])
        h.append(f"<tr><td><b>{esc(label)}</b></td>")
        if not cells:
            h.append("<td colspan='5'>&#9898; not set up</td></tr>")
            continue
        for i in range(len(cols)):
            if i < len(cells):
                lvl, msg = cells[i]
                color = {"OK": "#e6f4e6", "YELLOW": "#fff3cd",
                         "RED": "#f8d7da", "INFO": "#f0f0f0"}[lvl]
                h.append(f"<td bgcolor='{color}'>{DOT[lvl]} {esc(msg)}</td>")
            else:
                h.append("<td>&mdash;</td>")
        h.append("</tr>")
    h.append("</table>")
    h.append("<p>")
    for lvl, msg in extra:
        h.append(f"<div>{DOT[lvl]} {esc(msg)}</div>")
    h.append("</p></body></html>")
    return "\n".join(h)


def send_email(recipients, subject, body_plain, body_html, smtp_host,
               from_addr):
    """Send the report; tries SMTP relay first, then the local sendmail."""
    import smtplib
    from email.message import EmailMessage
    msg = EmailMessage()
    msg["From"] = from_addr
    msg["To"] = ", ".join(recipients)
    msg["Subject"] = subject
    msg.set_content(body_plain)
    if body_html:
        msg.add_alternative(body_html, subtype="html")
    try:
        with smtplib.SMTP(smtp_host, timeout=30) as s:
            s.send_message(msg)
        return "smtp:" + smtp_host
    except Exception:
        sendmail = shutil.which("sendmail") or "/usr/sbin/sendmail"
        if os.path.exists(sendmail):
            import subprocess
            raw = (f"From: {from_addr}\nTo: {', '.join(recipients)}\n"
                   f"Subject: {subject}\n\n{body_plain}").encode()
            subprocess.run([sendmail, "-t"], input=raw, check=True)
            return "sendmail"
        raise


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json", help="write results to this JSON path")
    ap.add_argument("--erddap", help="ERDDAP base URL to probe")
    ap.add_argument("--email", help="comma list of recipients; sends the "
                                    "report each run (for a daily morning "
                                    "cron)")
    ap.add_argument("--smtp-host", default=os.environ.get(
        "PIPELINE_SMTP", "localhost"), help="SMTP relay (default "
        "$PIPELINE_SMTP or localhost; falls back to local sendmail)")
    ap.add_argument("--from", dest="from_addr",
                    default="dotis@usf.edu", help="From address")
    args = ap.parse_args()

    results = []   # (level, msg)

    # the /srv/pgs CIFS mount is maintained by others and does go down;
    # a dead mount hangs every check, so probe it first and bail out fast
    if not pgs_mount_alive():
        body = ("[YELLOW] /srv/pgs mount is DOWN or hung - all pipeline "
                "data is unreachable (contact sysadmin)\n"
                f"check run on {os.uname().nodename} {datetime.now()}\n")
        print(body.splitlines()[0])
        print("summary: 1 check, 1 yellow, 0 red")
        if args.email:
            try:
                send_email(args.email.split(","),
                           f"[pipeline YELLOW] ocean-color check "
                           f"{date.today().isoformat()}: /srv/pgs DOWN",
                           body, None, args.smtp_host, args.from_addr)
                print(f"email sent to {args.email} (mount-down alert)")
            except Exception as exc:
                print(f"EMAIL FAILED: {exc}")
        if args.json:
            with open(args.json, "w") as f:
                json.dump(dict(when=datetime.now().isoformat(),
                               warn=1, fail=0,
                               results=[dict(
                                   level="YELLOW",
                                   message="/srv/pgs mount down")]), f)
        sys.exit(2)

    run_checks(args, results)
    check_disk(results)
    check_nightly_log(results)
    check_nightly_status(results)
    check_backup(results)
    check_erddap(args.erddap, results)

    n_fail = sum(1 for l, _ in results if l == "RED")
    n_warn = sum(1 for l, _ in results if l == "YELLOW")
    for lvl, msg in results:
        print(f"[{lvl:6s}] {msg}")
    print(f"\nsummary: {len(results)} checks, {n_warn} yellow, {n_fail} red")

    if args.email:
        status = ("RED" if n_fail else
                  "YELLOW" if n_warn else "OK")
        subject = (f"[pipeline {status}] ocean-color check "
                   f"{date.today().isoformat()}: {n_warn} warn, {n_fail} fail")
        body_plain = "\n".join(f"[{l:6s}] {m}" for l, m in results)
        body_plain += (f"\n\nsummary: {len(results)} checks, {n_warn} yellow "
                       f"(our processing), {n_fail} red (data not arriving)\n"
                       f"run on {os.uname().nodename} {datetime.now()}\n")
        body_html = html_report(results)
        try:
            how = send_email(args.email.split(","), subject, body_plain,
                             body_html, args.smtp_host, args.from_addr)
            print(f"email sent to {args.email} via {how}")
        except Exception as exc:
            print(f"EMAIL FAILED: {exc}")
            n_fail += 1

    if args.json:
        os.makedirs(os.path.dirname(os.path.abspath(args.json)),
                    exist_ok=True)
        with open(args.json, "w") as f:
            json.dump(dict(when=datetime.now().isoformat(),
                           warn=n_warn, fail=n_fail,
                           results=[dict(level=l, message=m)
                                    for l, m in results]), f, indent=1)
    sys.exit(2 if n_fail else (1 if n_warn else 0))


if __name__ == "__main__":
    main()
