#!/bin/bash
# Fetch recent MODIS-Aqua L2 (final + NRT) for GOM via CMR into the r2022 archive
set -e
cd /srv/yin/dotis/DB_files/DB_vpy
OC=/srv/pgs/rois2/gom/L2_MODA_r2022/OC
S4=/srv/pgs/rois2/gom/L2_MODA_r2022/SST4

python3 scripts/fetch_l2_cmr.py --region gom --sensor moda --product oc \
    --start 2025-06-01 --end 2026-05-31 --outdir $OC --workers 6
python3 scripts/fetch_l2_cmr.py --region gom --sensor moda --product oc_nrt \
    --start 2026-06-01 --end 2026-11-16 --outdir $OC --workers 6
python3 scripts/fetch_l2_cmr.py --region gom --sensor moda --product sst4 \
    --start 2025-06-01 --end 2026-10-31 --outdir $S4 --workers 6
python3 scripts/fetch_l2_cmr.py --region gom --sensor moda --product sst4_nrt \
    --start 2026-11-01 --end 2026-11-16 --outdir $S4 --workers 6
echo "ALL FETCHES DONE"
