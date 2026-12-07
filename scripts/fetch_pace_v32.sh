#!/bin/bash
# fetch_pace_v32.sh - Update the florida PACE OCI v3.2 L2 archive (AOP + BGC).
#   1) fetch FINAL files for the full era (skips existing, including the
#      .V3_2-renamed archive) - fills version gaps and recent finals
#   2) fetch NRT files for the recent window (final lags a few months)
#   3) purge NRT files superseded by final versions
set -e
CODE=/srv/yin/dotis/DB_files/DB_vpy
cd "$CODE"
AOP=/srv/pgs/rois2/florida/L2_PACE_OCE_V3_2/AOP
BGC=/srv/pgs/rois2/florida/L2_PACE_OCE_V3_2/BGC
START=2024-03-01                 # PACE first light
TODAY=$(date +%F)
NRT_START=$(date -d "-4 months" +%F)
W=4

echo "===== $(date '+%F %T') PACE v3.2 fetch: final $START..$TODAY, NRT $NRT_START..$TODAY ====="

python3 scripts/fetch_l2_cmr.py --region florida --sensor pace --product aop \
    --start $START --end $TODAY --outdir $AOP --name-suffix .V3_2 --workers $W
python3 scripts/fetch_l2_cmr.py --region florida --sensor pace --product bgc \
    --start $START --end $TODAY --outdir $BGC --name-suffix .V3_2 --workers $W
python3 scripts/fetch_l2_cmr.py --region florida --sensor pace --product aop_nrt \
    --start $NRT_START --end $TODAY --outdir $AOP --name-suffix .V3_2 --workers $W
python3 scripts/fetch_l2_cmr.py --region florida --sensor pace --product bgc_nrt \
    --start $NRT_START --end $TODAY --outdir $BGC --name-suffix .V3_2 --workers $W

python3 scripts/purge_superseded_nrt.py --dirs $AOP $BGC
echo "===== $(date '+%F %T') PACE v3.2 fetch finished ====="
