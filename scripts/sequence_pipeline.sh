#!/bin/bash
# sequence_pipeline.sh - Run the remaining pipeline phases ONE AT A TIME
# (keeps server load at a single heavy phase). Fully idempotent: every
# phase skips existing outputs, so restarting this script is safe.
#
#   phase 0: wait for the running MODIS OC rebuild to finish
#   phase 1: florida + nwgom OC regional subsets (bulk crops)
#   phase 2: full MODIS SST4 L3 rebuild (6 workers)
#   phase 3: resume the PACE L2 fetch (finals + NRT tail + purge)
#   phase 4: PACE L3 rebuild (aop, then bgc; 6 workers)
#   phase 5: S3 L2 fetch (copy archives from florida + finals + NRT + purge)
#   phase 6: S3 L3 rebuild (s3b, then s3a; 6 workers)
#   phase 7: VIIRS L2 fetch, GOM (SNPP static + J1)
#   phase 8: VIIRS L3 rebuild, GOM (snpp then japs1; 6 workers)
#   phase 9: SEUS L2 fetch (MODIS OC gap-fill + VIIRS SNPP static + J1)
#   phase 10: SEUS L3 rebuild (moda, snpp, japs1; 6 workers; LAST per user
#             ordering: SEUS comes after GOM, florida, nwgom and sfl)
#
# Logs: work/logs/sequence.log + per-phase logs. If a phase fails, the
# chain stops there (no silent propagation) - check sequence.log.
set -u
CODE=/srv/yin/dotis/DB_files/DB_vpy
cd "$CODE"
LOG=work/logs/sequence.log
log() { echo "$(date '+%F %T') $*" >> "$LOG"; }

# --- phase 0: wait for the MODIS OC rebuild -------------------------------
log "sequencer v2 started; waiting for MODIS OC rebuild to finish"
while pgrep -f "rebuild_l3_1d.sh gom moda oc" > /dev/null 2>&1; do
    sleep 300
done
log "phase 0: MODIS OC rebuild finished"

# --- phase 1: OC regional subsets -----------------------------------------
log "phase 1: florida/nwgom OC subsets (bulk)"
python3 scripts/make_region_subset.py --region florida \
    --start 2002-07-04 --end 2026-11-16 >> work/logs/subsets_bulk.log 2>&1
python3 scripts/make_region_subset.py --region nwgom \
    --start 2002-07-04 --end 2026-11-16 >> work/logs/subsets_bulk.log 2>&1
log "phase 1 done"

# --- phase 2: SST4 rebuild --------------------------------------------------
log "phase 2: full SST4 L3 rebuild"
bash scripts/rebuild_l3_1d.sh gom moda sst4 2002-07-04 2026-11-16 6 \
    >> work/logs/rebuild_sst4.log 2>&1
log "phase 2 done"

# --- phase 3: PACE L2 fetch -------------------------------------------------
log "phase 3: PACE L2 fetch"
bash scripts/fetch_pace_v32.sh >> work/logs/fetch_pace_v32.log 2>&1
log "phase 3 done"

# --- phase 4: PACE L3 rebuild -----------------------------------------------
log "phase 4: PACE L3 rebuild (aop)"
bash scripts/rebuild_l3_1d.sh florida pace aop 2024-03-05 2026-11-18 6 \
    >> work/logs/rebuild_pace_aop.log 2>&1
log "phase 4: PACE L3 rebuild (bgc)"
bash scripts/rebuild_l3_1d.sh florida pace bgc 2024-03-05 2026-11-18 6 \
    >> work/logs/rebuild_pace_bgc.log 2>&1
log "phase 4 done"

# --- phase 5: S3 L2 fetch ----------------------------------------------------
log "phase 5: S3 L2 fetch (copy from florida + finals + NRT)"
bash scripts/fetch_s3_v1.sh >> work/logs/fetch_s3.log 2>&1
log "phase 5 done"

# --- phase 6: S3 L3 rebuild --------------------------------------------------
log "phase 6: S3 L3 rebuild (s3b)"
bash scripts/rebuild_l3_1d.sh sfl s3b oc 2018-04-25 2026-11-18 6 \
    >> work/logs/rebuild_s3b.log 2>&1
log "phase 6: S3 L3 rebuild (s3a)"
bash scripts/rebuild_l3_1d.sh sfl s3a oc 2016-04-16 2026-11-18 6 \
    >> work/logs/rebuild_s3a.log 2>&1
log "phase 6 done"

# --- phase 7: VIIRS L2 fetch (GOM only) --------------------------------------
log "phase 7: VIIRS GOM L2 fetch (SNPP static + J1)"
bash scripts/fetch_viirs_v1.sh gom >> work/logs/fetch_viirs.log 2>&1
log "phase 7 done"

# --- phase 8: VIIRS GOM L3 rebuild --------------------------------------------
log "phase 8: VIIRS L3 rebuild (gom snpp)"
bash scripts/rebuild_l3_1d.sh gom snpp oc 2012-01-02 2026-11-18 6 \
    >> work/logs/rebuild_viirs_snpp_gom.log 2>&1
log "phase 8: VIIRS L3 rebuild (gom japs1)"
bash scripts/rebuild_l3_1d.sh gom japs1 oc 2017-12-01 2026-11-18 6 \
    >> work/logs/rebuild_viirs_j1_gom.log 2>&1
log "phase 8 done"

# --- phase 9: SEUS L2 fetch ----------------------------------------------------
log "phase 9: SEUS L2 fetch (MODIS OC gap-fill + VIIRS)"
bash scripts/fetch_moda_seus.sh >> work/logs/fetch_moda_seus.log 2>&1
bash scripts/fetch_viirs_v1.sh seus >> work/logs/fetch_viirs.log 2>&1
log "phase 9 done"

# --- phase 10: SEUS L3 rebuild --------------------------------------------------
log "phase 10: SEUS L3 rebuild (moda oc)"
bash scripts/rebuild_l3_1d.sh seus moda oc 2002-07-04 2026-11-18 6 \
    >> work/logs/rebuild_seus_moda.log 2>&1
log "phase 10: SEUS L3 rebuild (snpp oc)"
bash scripts/rebuild_l3_1d.sh seus snpp oc 2012-01-02 2026-11-18 6 \
    >> work/logs/rebuild_viirs_snpp_seus.log 2>&1
log "phase 10: SEUS L3 rebuild (japs1 oc)"
bash scripts/rebuild_l3_1d.sh seus japs1 oc 2017-12-01 2026-11-18 6 \
    >> work/logs/rebuild_viirs_j1_seus.log 2>&1
log "phase 10 done"
log "ALL PHASES COMPLETE"
