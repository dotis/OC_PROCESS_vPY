#!/bin/bash
# fetch_s3_v1.sh - Build the sfl Sentinel-3 OLCI (OB.DAAC) L2 archive.
#   1) copy the existing OB.DAAC S3A/S3B L2 archives from florida into sfl
#      (read-only source; the legacy MATLAB flow keeps using florida)
#   2) fetch FINAL files for the full era (skip-existing after the copy)
#   3) fetch NRT for the recent window
#   4) purge NRT files superseded by finals
set -e
CODE=/srv/yin/dotis/DB_files/DB_vpy
cd "$CODE"
SFL=/srv/pgs/rois2/sfl
W=4
START_A=2016-04-16                 # S3A first light
START_B=2018-04-25                 # S3B first light
TODAY=$(date +%F)
NRT_START=$(date -d "-6 months" +%F)

echo "===== $(date '+%F %T') S3: copy existing OB.DAAC archives from florida ====="
# (no --ignore-existing: default size+mtime check re-copies any partial file
#  left by an interrupted previous copy)
rsync -a /srv/pgs/rois2/florida/L2_OLCIS3A_R2022_0/OC/ $SFL/L2_s3a_r2022/OC/
echo "----- s3a copy done $(date '+%F %T') -----"
rsync -a /srv/pgs/rois2/florida/L2_OLCIS3B_R2022_0/OC/ $SFL/L2_s3b_r2022/OC/
echo "----- s3b copy done $(date '+%F %T') -----"

echo "===== $(date '+%F %T') S3: fetch finals ====="
python3 scripts/fetch_l2_cmr.py --region sfl --sensor s3a --product oc \
    --start $START_A --end $TODAY --outdir $SFL/L2_s3a_r2022/OC --workers $W
python3 scripts/fetch_l2_cmr.py --region sfl --sensor s3b --product oc \
    --start $START_B --end $TODAY --outdir $SFL/L2_s3b_r2022/OC --workers $W
echo "===== $(date '+%F %T') S3: fetch NRT tail ====="
python3 scripts/fetch_l2_cmr.py --region sfl --sensor s3a --product oc_nrt \
    --start $NRT_START --end $TODAY --outdir $SFL/L2_s3a_r2022/OC --workers $W
python3 scripts/fetch_l2_cmr.py --region sfl --sensor s3b --product oc_nrt \
    --start $NRT_START --end $TODAY --outdir $SFL/L2_s3b_r2022/OC --workers $W

python3 scripts/purge_superseded_nrt.py --dirs $SFL/L2_s3a_r2022/OC \
    $SFL/L2_s3b_r2022/OC
echo "===== $(date '+%F %T') S3 fetch finished ====="
