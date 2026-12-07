#!/usr/bin/env python3
"""
fetch_l2_cmr.py - Fetch NASA Level-2 ocean color / SST granules via CMR.

Step 1 of the OC_PROCESS_vPY scheme (see DB_vpy_notes.md, Prompt #1).
Code lives in /srv/yin/dotis/DB_files/DB_vpy (github.com/dotis/OC_PROCESS_vPY).

Notes on CMR:
  - OB_CLOUD collections (current MODIS-Aqua L2 OC v2022.0) do NOT support the
    spatial `bbox` search parameter, so we search by time and then filter
    client-side using each granule's polygon footprint.
  - L2 OC file download links on obdaac-tea.earthdatacloud.nasa.gov redirect to
    a signed CloudFront URL and are publicly accessible (no Earthdata login
    required for these links, but credentials from ~/.netrc are used if needed).

Examples:
  # Dry run: list/count MODIS-Aqua L2 OC granules over the GOM, June 2025
  python3 scripts/fetch_l2_cmr.py --region gom --sensor moda --product oc \
      --start 2025-06-01 --end 2025-06-30 --dry-run

  # Download to the default directory (region/sensor aware)
  python3 scripts/fetch_l2_cmr.py --region gom --sensor moda --product oc \
      --start 2025-06-01 --end 2025-06-30

  # Restrict to daytime granules only, 8 parallel downloads
  python3 scripts/fetch_l2_cmr.py --region gom --sensor moda --product oc \
      --start 2025-06-01 --end 2025-06-30 --day-night day --workers 8
"""
import argparse
import concurrent.futures as cf
import csv
import http.cookiejar
import json
import logging
import os
import re
import sys
import time
from datetime import datetime, timedelta
from urllib.parse import urlparse

import requests
from requests.adapters import HTTPAdapter, Retry

CMR_GRANULES = "https://cmr.earthdata.nasa.gov/search/granules.json"
PAGE_SIZE = 2000

# ---------------------------------------------------------------------------
# Regions (west, south, east, north)  [from DB_vpy_notes.md Prompt #1]
# ---------------------------------------------------------------------------
REGIONS = {
    "florida": (-89, 24, -79.0, 31),
    "gom":     (-98, 18, -78.5, 31),
    "seus":    (-82, 29, -73, 40.5),
    "safr":    (15, -36, 35, -29),
    "nwgom":   (-97.8, 26, -88.0, 30.8),   # subset used for ERDDAP daily files
    "sfl":     (-89, 24, -78.5, 31),       # south florida (new python S3 AOI;
                                           # same extent as florida for now)
}

# ---------------------------------------------------------------------------
# Product registry: sensor -> product -> collection info
# (concept_id pinned so a CMR re-ingest/rename can't silently break us)
# ---------------------------------------------------------------------------
PRODUCTS = {
    "moda": {  # MODIS-Aqua
        "oc":  {"short_name": "MODISA_L2_OC",
                "concept_id": "C3380708980-OB_CLOUD",
                "suffix": "L2.OC",
                "note": "science-quality v2022.0"},
        "sst": {"short_name": "MODISA_L2_SST",
                "concept_id": "C1615905765-OB_DAAC",
                "suffix": "L2.SST",
                "note": "R2019.0, OB_DAAC (auth may be required)"},
        "sst4": {"short_name": "MODISA_L2_SST4",
                 "concept_id": "C1615905764-OB_DAAC",
                 "suffix": "L2.SST4",
                 "note": "R2019.0, OB_DAAC (auth may be required)"},
        "oc_nrt": {"short_name": "MODISA_L2_OC_NRT",
                   "concept_id": "C3380708978-OB_CLOUD",
                   "suffix": "L2.OC.NRT",
                   "note": "NRT stream; replaced by final after reprocessing"},
        "sst4_nrt": {"short_name": "MODISA_L2_SST4_NRT",
                     "concept_id": "C1641945453-OB_DAAC",
                     "suffix": "L2.SST4.NRT",
                     "note": "NRT stream; replaced by final after reprocessing"},
    },
    "s3a": {  # Sentinel-3A OLCI (OB.DAAC reprocessing, EFR full-res 300m)
        "oc":  {"short_name": "OLCIS3A_L2_EFR_OC",
                "concept_id": "C3406446219-OB_CLOUD",
                "suffix": "L2.OC",
                "note": "OBPG reprocessing 2022.0 final"},
        "oc_nrt": {"short_name": "OLCIS3A_L2_EFR_OC_NRT",
                   "concept_id": "C3406446207-OB_CLOUD",
                   "suffix": "L2.OC.NRT",
                   "note": "NRT stream; replaced by final after reprocessing"},
    },
    "s3b": {  # Sentinel-3B OLCI
        "oc":  {"short_name": "OLCIS3B_L2_EFR_OC",
                "concept_id": "C3407754974-OB_CLOUD",
                "suffix": "L2.OC",
                "note": "OBPG reprocessing 2022.0 final"},
        "oc_nrt": {"short_name": "OLCIS3B_L2_EFR_OC_NRT",
                   "concept_id": "C3407754966-OB_CLOUD",
                   "suffix": "L2.OC.NRT",
                   "note": "NRT stream; replaced by final after reprocessing"},
    },
    # NOTE: no OLCI S3C collections exist on CMR/OB.DAAC yet (checked 2026-11-18);
    # add "s3c" with EFR_OC concept ids when OB.DAAC starts distributing them.
    "snpp": {  # VIIRS Suomi-NPP (defunct -> static archive, finals only)
        "oc":  {"short_name": "VIIRSN_L2_OC",
                "concept_id": "C3388381264-OB_CLOUD",
                "suffix": "L2.OC",
                "note": "v2022.0 final; SNPP decommissioned, no updates"},
        "oc_nrt": {"short_name": "VIIRSN_L2_OC_NRT",
                   "concept_id": "C3388381281-OB_CLOUD",
                   "suffix": "L2.OC.NRT",
                   "note": "NRT; historical gap-fill only (static)"},
    },
    "japs1": {  # VIIRS NOAA-20 (active; regular updates)
        "oc":  {"short_name": "VIIRSJ1_L2_OC",
                "concept_id": "C3396928899-OB_CLOUD",
                "suffix": "L2.OC",
                "note": "v2022.0 final"},
        "oc_nrt": {"short_name": "VIIRSJ1_L2_OC_NRT",
                   "concept_id": "C3396928895-OB_CLOUD",
                   "suffix": "L2.OC.NRT",
                   "note": "NRT stream; replaced by final after reprocessing"},
    },
    # VIIRSJ2 (NOAA-21) exists on OB.DAAC (C3779578213 final / C3779578158
    # NRT, v2025.0) - add "japs2" when the user wants it.
    # Placeholder entries for sensors to be added later
    # "snpp":  {"oc": {"short_name": "VIIRSN_L2_OC",  "concept_id": "..."}},
    # "japs1": {"oc": {"short_name": "VIIRSJ1_L2_OC", "concept_id": "..."}},
    "pace": {
        "aop": {"short_name": "PACE_OCI_L2_AOP",
                "concept_id": "C4124887023-OB_CLOUD",
                "suffix": "L2.OC_AOP",
                "note": "v3.2 final"},
        "bgc": {"short_name": "PACE_OCI_L2_BGC",
                "concept_id": "C4124887072-OB_CLOUD",
                "suffix": "L2.OC_BGC",
                "note": "v3.2 final"},
        "aop_nrt": {"short_name": "PACE_OCI_L2_AOP_NRT",
                    "concept_id": "C4124887001-OB_CLOUD",
                    "suffix": "L2.OC_AOP.NRT",
                    "note": "NRT stream; replaced by final after reprocessing"},
        "bgc_nrt": {"short_name": "PACE_OCI_L2_BGC_NRT",
                    "concept_id": "C4124887054-OB_CLOUD",
                    "suffix": "L2.OC_BGC.NRT",
                    "note": "NRT stream; replaced by final after reprocessing"},
    },
    # "pace":  {"oc": {"short_name": "PACE_OCI_L2",   "concept_id": "..."}},
}

DEFAULT_ROOT = "/srv/pgs/rois2"
DATETIME_FMT = "%Y-%m-%dT%H:%M:%SZ"

log = logging.getLogger("fetch_l2")


# ---------------------------------------------------------------------------
# CMR search + client-side spatial filter
# ---------------------------------------------------------------------------
def cmr_search(concept_id, start, end, day_night=None):
    """Page through CMR granule search results for a time window.

    Returns a list of granule dicts (as returned by the CMR JSON feed).
    """
    params = {
        "concept_id": concept_id,
        "temporal": f"{start}T00:00:00Z,{end}T23:59:59Z",
        "page_size": PAGE_SIZE,
    }
    if day_night == "day":
        params["day_night_flag"] = "day"
    elif day_night == "night":
        params["day_night_flag"] = "night"

    s = make_session()
    granules = []
    page_num = 1
    while True:
        params["page_num"] = page_num
        r = s.get(CMR_GRANULES, params=params, timeout=120)
        r.raise_for_status()
        feed = r.json()["feed"]
        entries = feed.get("entry", [])
        granules.extend(entries)
        hits = int(r.headers.get("cmr-hits", len(granules)))
        if len(granules) >= hits or not entries:
            break
        page_num += 1
        time.sleep(0.5)  # be polite to CMR
    log.info("CMR: %d granules in collection for %s..%s (day_night=%s)",
             len(granules), start, end, day_night or "any")
    return granules


def parse_polygon(poly_str):
    """Parse a CMR polygon string into (lat, lon) vertices.

    The OB_CLOUD/OB_DAAC granule polygons come as space-separated pairs of
    "lat lon" (checked against file naming/geometry). Raises nothing; returns
    None if it can't be interpreted.
    """
    try:
        vals = [float(v) for v in poly_str.split()]
    except (ValueError, AttributeError):
        return None
    if len(vals) < 6 or len(vals) % 2 != 0:
        return None
    for first_is_lat in (True, False):  # (lat lon) or (lon lat) ordering
        pts = [(vals[i] if first_is_lat else vals[i + 1],
                vals[i + 1] if first_is_lat else vals[i]) for i in range(0, len(vals), 2)]
        lats = [p[0] for p in pts]
        lons = [p[1] for p in pts]
        if (all(-90 <= v <= 90 for v in lats) and all(-180 <= v <= 180 for v in lons)):
            return pts
    return None


def point_in_poly(lat, lon, poly):
    """Ray-casting point-in-polygon test on (lat, lon) vertices."""
    inside = False
    n = len(poly)
    for i in range(n):
        lat1, lon1 = poly[i]
        lat2, lon2 = poly[(i + 1) % n]
        if (lat1 > lat) != (lat2 > lat):
            cross = (lon2 - lon1) * (lat - lat1) / (lat2 - lat1) + lon1
            if lon < cross:
                inside = not inside
    return inside


def dedupe_by_filename(granules):
    """OB_CLOUD can list the same file under two CMR granule records; keep the newest."""
    by_name = {}
    for g in granules:
        name = g.get("producer_granule_id", "")
        if not name:
            continue
        cur = by_name.get(name)
        if cur is None or (g.get("updated", "") or "") > (cur.get("updated", "") or ""):
            by_name[name] = g
    if len(by_name) < len(granules):
        log.info("dedupe: %d -> %d unique filenames", len(granules), len(by_name))
    return list(by_name.values())


def granule_hits_region(granule, region):
    """True if the granule polygon overlaps (contains any ROI corner of) the region box."""
    w, s_, e, n = region
    polys = granule.get("polygons") or []
    # corners as (lat, lon)
    corners = [(s_, w), (s_, e), (n, w), (n, e), ((s_ + n) / 2, (w + e) / 2)]
    for plist in polys:
        pts = parse_polygon(plist[0] if isinstance(plist, list) else plist)
        if pts is None:
            continue
        for (lat, lon) in corners:
            if point_in_poly(lat, lon, pts):
                return True
    return False


def granule_download_url(granule):
    """Pick the best https download link from a CMR granule entry.

    OB_CLOUD (e.g. MODISA_L2_OC): per-granule "Download <file>" TEA links
    (signed redirect, no login needed).
    OB_DAAC (e.g. MODISA_L2_SST4): oceandata.sci.gsfc.nasa.gov/cmr/getfile/<file>
    links (Earthdata login via ~/.netrc + ~/.urs_cookies).
    """
    best = None
    for link in granule.get("links", []):
        rel = link.get("rel", "")
        href = link.get("href", "")
        if not href.startswith("http") or "inherited" in link:
            continue
        if "data#" in rel:
            title = link.get("title", "")
            # prefer the per-granule "Download <file>" TEA/oceandata links
            if title.startswith("Download"):
                if "obdaac-tea" in href or "oceandata" in href:
                    return href
                best = best or href
            elif "oceandata" in href or "/cmr/getfile/" in href or "/getfile/" in href:
                return href
    return best


def granule_day_flag(granule, filename):
    """Rough day/night call: CMR flag if informative, else local solar time heuristic."""
    flag = granule.get("day_night_flag", "")
    if flag in ("DAY", "NIGHT"):
        return flag.lower()
    m = re.match(r".*\.(\d{8}T\d{6})\.", filename)
    if m:
        t = datetime.strptime(m.group(1), "%Y%m%dT%H%M%S")
        hour_utc = t.hour + t.minute / 60
        # Aqua equator crossing ~13:30 local solar; a granule is "day" if the
        # sub-satellite point is lit - good enough for regional filtering later.
        # Without lon in the name we can't be exact; CMR flag covers most cases.
        return "unknown"
    return "unknown"


# ---------------------------------------------------------------------------
# Download
# ---------------------------------------------------------------------------
def make_session():
    s = requests.Session()
    s.trust_env = True  # picks up ~/.netrc for any auth-required hosts
    # reuse the active Earthdata session cookies if present (same as the old
    # wget --load-cookies ~/.urs_cookies flow)
    cookies = os.path.expanduser("~/.urs_cookies")
    if os.path.exists(cookies):
        jar = http.cookiejar.MozillaCookieJar(cookies)
        try:
            jar.load(ignore_discard=True, ignore_expires=True)
            s.cookies.update(jar)
        except OSError:
            log.warning("could not read %s; downloads needing URS login may fail", cookies)
    retry = Retry(total=5, backoff_factor=1.5,
                  status_forcelist=[429, 500, 502, 503, 504],
                  allowed_methods=["GET", "HEAD"])
    adapter = HTTPAdapter(max_retries=retry, pool_maxsize=16)
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    s.headers["User-Agent"] = "OC_PROCESS_vPY/0.1 (IMaRS USF)"
    return s


def download_one(session, granule, outdir, overwrite=False, name_suffix=""):
    fname = granule["producer_granule_id"]
    if name_suffix and ".NRT." not in fname and name_suffix not in fname:
        fname = re.sub(r"\.nc$", name_suffix + ".nc", fname)
    url = granule_download_url(granule)
    if not url:
        return fname, "no-url", None
    dest = os.path.join(outdir, fname)
    if os.path.exists(dest) and not overwrite:
        return fname, "exists", None
    # legacy MATLAB-flow naming: the same OBPG granule (often the OBPG-cut
    # ".x" subset) already archived under a differently-suffixed name
    if fname.endswith(".nc") and os.path.exists(dest[:-3] + ".x.nc") \
            and not overwrite:
        return fname, "exists-legacy-x", None

    tmp = dest + ".part"
    for attempt in range(3):
        try:
            with session.get(url, stream=True, timeout=(30, 300)) as r:
                r.raise_for_status()
                size = int(r.headers.get("content-length", 0))
                if os.path.exists(tmp) and os.path.getsize(tmp) == size and size > 0:
                    # finished earlier attempt
                    os.replace(tmp, dest)
                    return fname, "ok", size
                with open(tmp, "wb") as f:
                    for chunk in r.iter_content(chunk_size=1024 * 1024):
                        f.write(chunk)
                # sanity check: must be HDF5/netCDF4, not an HTML error page
                with open(tmp, "rb") as f:
                    magic = f.read(8)
                if magic != b"\x89HDF\r\n\x1a\n":
                    log.warning("non-HDF5 response for %s (magic=%r)", fname, magic)
                    os.remove(tmp)
                    return fname, "bad-content", url
                os.replace(tmp, dest)
                return fname, "ok", os.path.getsize(dest)
        except requests.RequestException as exc:
            log.warning("retry %d for %s: %s", attempt + 1, fname, exc)
            time.sleep(5 * (attempt + 1))
    return fname, "failed", url


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--region", required=True, choices=sorted(REGIONS))
    ap.add_argument("--sensor", required=True, choices=sorted(PRODUCTS))
    ap.add_argument("--product", default="oc",
                    choices=["oc", "sst", "sst4", "oc_nrt", "sst4_nrt",
                             "aop", "bgc", "aop_nrt", "bgc_nrt"])
    ap.add_argument("--start", required=True, help="start date YYYY-MM-DD")
    ap.add_argument("--end", required=True, help="end date YYYY-MM-DD (inclusive)")
    ap.add_argument("--outdir", default=None,
                    help="output directory (default: /srv/pgs/rois2/<region>/L2_<sensor>_<product>)")
    ap.add_argument("--name-suffix", default="",
                    help="string inserted before the final .nc in saved filenames "
                         "(e.g. '.V3_2' to match an existing archive naming)")
    ap.add_argument("--day-night", choices=["day", "night", "any"], default="any",
                    help="CMR day_night_flag filter")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--dry-run", action="store_true",
                    help="search + spatial filter only; write manifest, download nothing")
    ap.add_argument("--overwrite", action="store_true")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")

    sensor, product = args.sensor, args.product
    coll = PRODUCTS[sensor][product]
    region = REGIONS[args.region]
    outdir = args.outdir or os.path.join(
        DEFAULT_ROOT, args.region, "L2_%s%s" % (sensor, "" if product == "oc" else "_" + product))
    if not args.dry_run:
        os.makedirs(outdir, exist_ok=True)
    log.info("region=%s sensor=%s product=%s outdir=%s", args.region, sensor, product, outdir)

    granules = cmr_search(coll["concept_id"], args.start, args.end, args.day_night)
    granules = dedupe_by_filename(granules)

    hits = [g for g in granules if granule_hits_region(g, region)]
    log.info("spatial filter: %d/%d granules overlap region %s",
             len(hits), len(granules), args.region)

    manifest_rows = []
    total_bytes = 0
    for g in hits:
        fname = g.get("producer_granule_id", "?")
        total_bytes += float(g.get("granule_size", 0) or 0) * 1e6
        manifest_rows.append({
            "granule_id": g.get("id", ""),
            "filename": fname,
            "time_start": g.get("time_start", ""),
            "time_end": g.get("time_end", ""),
            "day_night_flag": g.get("day_night_flag", ""),
            "size_mb": g.get("granule_size", ""),
            "url": granule_download_url(g) or "",
        })
    manifest_csv = os.path.join(outdir, "manifest_%s_%s_%s.csv" % (sensor, product, args.start))
    fieldnames = ["granule_id", "filename", "time_start", "time_end",
                  "day_night_flag", "size_mb", "url"]
    try:
        with open(manifest_csv, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(manifest_rows)
        log.info("manifest: %s", manifest_csv)
    except OSError as exc:
        if args.dry_run:
            manifest_csv = os.path.join(os.path.dirname(__file__), os.pardir, "work",
                                        os.path.basename(manifest_csv))
            os.makedirs(os.path.dirname(manifest_csv), exist_ok=True)
            with open(manifest_csv, "w", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(manifest_rows)
            log.info("outdir not writable in dry run; manifest written to: %s", manifest_csv)
        else:
            raise
    log.info("approx. total volume: %.1f GB", total_bytes / 1e9)

    if args.dry_run:
        log.info("dry run - %d files would be downloaded to %s", len(hits), outdir)
        return 0

    ok = failed = skipped = 0
    session = make_session()
    t0 = time.time()
    with cf.ThreadPoolExecutor(max_workers=args.workers) as pool:
        futs = {pool.submit(download_one, session, g, outdir, args.overwrite,
                            name_suffix=args.name_suffix): g
                for g in hits}
        for fut in cf.as_completed(futs):
            fname, status, info = fut.result()
            if status == "ok":
                ok += 1
                log.info("downloaded %s (%s)", fname,
                         "%.1f MB" % (info / 1e6) if info else "size unknown")
            elif status == "exists":
                skipped += 1
            else:
                failed += 1
                log.error("FAILED %s: %s (%s)", fname, status, info)
    dt = time.time() - t0
    log.info("done: %d ok, %d already present, %d failed in %.1f min",
             ok, skipped, failed, dt / 60)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
