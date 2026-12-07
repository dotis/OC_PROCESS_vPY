#!/bin/bash
# daily_l2_nrt.sh - Daily refresh of recent NRT L2 files (for dashboards).
# Fetches the last 3 days of NRT OC + SST4 (catches late-uploaded granules),
# then purges any NRT files that now have final counterparts.
set -e
CODE=/srv/yin/dotis/DB_files/DB_vpy
cd "$CODE"
OC=/srv/pgs/rois2/gom/L2_MODA_r2022/OC
S4=/srv/pgs/rois2/gom/L2_MODA_r2022/SST4
TODAY=$(date +%F)
D3=$(date -d "-3 days" +%F)

echo "===== $(date '+%F %T') daily NRT refresh $D3..$TODAY ====="
python3 scripts/fetch_l2_cmr.py --region gom --sensor moda --product oc_nrt   --start $D3 --end $TODAY --outdir $OC --workers 4
python3 scripts/fetch_l2_cmr.py --region gom --sensor moda --product sst4_nrt --start $D3 --end $TODAY --outdir $S4 --workers 4
python3 scripts/purge_superseded_nrt.py --dirs $OC $S4
echo "===== $(date '+%F %T') daily NRT refresh finished ====="
