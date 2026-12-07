#!/usr/bin/env python3
"""Quick helper: find CMR collection IDs for ocean color / SST L2 collections."""
import json
import sys
import requests

CMR = "https://cmr.earthdata.nasa.gov/search/collections.json"


def main():
    keyword = " ".join(sys.argv[1:]) or "MODIS AQUA L2 ocean color"
    r = requests.get(CMR, params={"keyword": keyword, "page_size": 20}, timeout=60)
    r.raise_for_status()
    entries = r.json()["feed"]["entry"]
    print(f"# keyword='{keyword}' -> {len(entries)} collections")
    for e in entries:
        sn = e.get("short_name", ["?"])
        print(f"  concept_id={e['id']}  short_name={sn}  version={e.get('version_id','')}")

if __name__ == "__main__":
    main()
