#!/bin/bash
# fetch_viirs_v1.sh - Build VIIRS L2 OC archives (full GOM + SEUS AOIs).
# Usage: bash scripts/fetch_viirs_v1.sh [REGION ...]   (default: gom seus)
#   SNPP: defunct -> static archive; one-time fetch of finals, then a
#         historical NRT pass purely to fill days where finals are missing
#         (purge removes any NRT a final supersedes).
#   J1 (NOAA-20): finals for the full era + NRT tail; recurring updates
#         belong in the monthly wrapper once cron is activated.
set -e
CODE=/srv/yin/dotis/DB_files/DB_vpy
cd "$CODE"
W=4
TODAY=$(date +%F)
SNPP_START=2012-01-01                 # VIIRSN OC era start
J1_START=2017-12-01                   # JPSS1 OC era start
NRT_START=$(date -d "-6 months" +%F)
REGIONS_ARG=${*:-"gom seus"}

for R in $REGIONS_ARG; do
  if [ "$R" = "seus" ]; then
    # seus reuses the legacy MATLAB-flow OBPG-cut archives in place
    A=/srv/pgs/rois2/seus/L2_VSNPP_r2022/OC
    J=/srv/pgs/rois2/seus/L2_JPSS1_r2022/OC
  else
    A=/srv/pgs/rois2/$R/L2_snpp_r2022/OC
    J=/srv/pgs/rois2/$R/L2_japs1_r2022/OC
  fi
  echo "===== $(date '+%F %T') VIIRS $R: SNPP finals (static) ====="
  python3 scripts/fetch_l2_cmr.py --region $R --sensor snpp --product oc \
      --start $SNPP_START --end $TODAY --outdir $A --workers $W
  echo "===== $(date '+%F %T') VIIRS $R: SNPP NRT gap-fill (static) ====="
  python3 scripts/fetch_l2_cmr.py --region $R --sensor snpp --product oc_nrt \
      --start $SNPP_START --end $TODAY --outdir $A --workers $W
  echo "===== $(date '+%F %T') VIIRS $R: J1 finals ====="
  python3 scripts/fetch_l2_cmr.py --region $R --sensor japs1 --product oc \
      --start $J1_START --end $TODAY --outdir $J --workers $W
  echo "===== $(date '+%F %T') VIIRS $R: J1 NRT tail ====="
  python3 scripts/fetch_l2_cmr.py --region $R --sensor japs1 --product oc_nrt \
      --start $NRT_START --end $TODAY --outdir $J --workers $W
  python3 scripts/purge_superseded_nrt.py --dirs $A $J
done
echo "===== $(date '+%F %T') VIIRS fetch finished ====="
