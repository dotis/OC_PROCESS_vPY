#!/bin/bash
# fetch_moda_seus.sh - Gap-fill the SEUS MODIS-Aqua OC L2 archive (legacy
# OBPG-cut ".x" archive already covers 2002-2025; the fetcher recognizes
# the .x twins and skips them). Finals for the recent gap + NRT tail +
# purge. OC only (per user: SEUS = MODIS + VSNPP + NOAA20).
set -e
CODE=/srv/yin/dotis/DB_files/DB_vpy
cd "$CODE"
OC=/srv/pgs/rois2/seus/L2_MODA_r2022/OC
TODAY=$(date +%F)
START=${SEUS_MODA_START:-$(date -d "-18 months" +%F)}
NRT_START=$(date -d "-7 months" +%F)

echo "===== $(date '+%F %T') SEUS MODIS OC: finals $START..$TODAY ====="
python3 scripts/fetch_l2_cmr.py --region seus --sensor moda --product oc \
    --start $START --end $TODAY --outdir $OC --workers 4
python3 scripts/fetch_l2_cmr.py --region seus --sensor moda --product oc_nrt \
    --start $NRT_START --end $TODAY --outdir $OC --workers 4
python3 scripts/purge_superseded_nrt.py --dirs $OC
echo "===== $(date '+%F %T') SEUS MODIS OC fetch finished ====="
