#!/bin/bash
# monthly_l2_update.sh - Monthly MODIS-Aqua GOM L2 archive update via CMR.
#   1) fetch newly available FINAL files (OC + SST4) for the last month
#      (set L2_MONTHS_BACK to look back further, e.g. after a missed run)
#   2) refresh NRT files for the recent window (final lags ~5-6 months)
#   3) purge NRT files superseded by final versions of the same granule
# Designed for cron; logs to stdout (cron entry redirects to a log file).
set -e
CODE=/srv/yin/dotis/DB_files/DB_vpy
cd "$CODE"
OC=/srv/pgs/rois2/gom/L2_MODA_r2022/OC
S4=/srv/pgs/rois2/gom/L2_MODA_r2022/SST4
MONTHS_BACK=${L2_MONTHS_BACK:-1}
START=$(date -d "-$MONTHS_BACK months" +%F)
TODAY=$(date +%F)
NRT_START=$(date -d "-7 months" +%F)    # NRT window (covers final lag + margin)

echo "===== $(date '+%F %T') monthly L2 update: final $START..$TODAY, NRT $NRT_START..$TODAY ====="

# FINAL first, so the purge step right after sees the newest coverage
python3 scripts/fetch_l2_cmr.py --region gom --sensor moda --product oc     --start $START    --end $TODAY    --outdir $OC --workers 6
python3 scripts/fetch_l2_cmr.py --region gom --sensor moda --product sst4   --start $START    --end $TODAY    --outdir $S4 --workers 6
python3 scripts/fetch_l2_cmr.py --region gom --sensor moda --product oc_nrt   --start $NRT_START --end $TODAY  --outdir $OC --workers 6
python3 scripts/fetch_l2_cmr.py --region gom --sensor moda --product sst4_nrt --start $NRT_START --end $TODAY  --outdir $S4 --workers 6

python3 scripts/purge_superseded_nrt.py --dirs $OC $S4

echo "===== $(date '+%F %T') monthly L2 update finished ====="
