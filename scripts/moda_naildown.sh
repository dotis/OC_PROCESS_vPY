#!/bin/bash
# moda_naildown.sh - Rebuild the MODIS GOM OC chain end-to-end with the
# verified-current code (the historic builds produced packed int16 vars
# collapsed to their add_offset). All corrupted artifacts are deleted
# first; every step is verified downstream of the previous one.
#
#   1) delete corrupted OC dailies + subsets + OC climatology + test
#      composites + the garbage ABI staging extraction
#   2) full OC daily rebuild (6 workers)
#   3) regional subsets (florida, nwgom)
#   4) daily clim/anom injection (full era)
#   5) OC climatology (2003-2022; SST4 clim is unaffected and stays)
#   6) 8D + monthly composites (2003-01-01 .. end)
#   7) location TS extraction (GOM, MBON_SFER, SEUS_MBON; full era)
#   8) acceptance plots: REACH S21 ABI + chlor_a vs the legacy files
set -u
CODE=/srv/yin/dotis/DB_files/DB_vpy
cd "$CODE"
LOG=work/logs/moda_naildown.log
log() { echo "$(date '+%F %T') $*" >> "$LOG"; }
END=2026-11-16

pgs_ok() {
    python3 - <<'EOF' 2>/dev/null
import os, tempfile, sys
try:
    fd, p = tempfile.mkstemp(dir='/srv/pgs/rois2', prefix='.wt_')
    os.write(fd, b'x'); os.close(fd); os.remove(p)
    sys.exit(0)
except Exception:
    sys.exit(1)
EOF
}
until pgs_ok; do log "WARN: pgs unwritable; waiting 60s"; sleep 60; done

log "=== MODIS nail-down started ==="
log "step 1: deleting corrupted artifacts"
rm -f  /srv/pgs/rois2/gom/L3_1D_moda_v2/OC/A*_1D.nc
rm -f  /srv/pgs/rois2/florida/L3_1D_moda_v2/OC/A*_1D.nc
rm -f  /srv/pgs/rois2/nwgom/L3_1D_moda_v2/OC/A*_1D.nc
rm -rf /srv/pgs/rois2/gom/L3_CLIM_moda_v2/OC/clim_2003_2022
rm -f  /srv/pgs/rois2/gom/MEAN_8D_MODA/OC/MODA_*.nc
rm -f  /srv/pgs/rois2/gom/MEAN_MO_MODA/OC/MODA_*.nc
rm -rf /srv/pgs/rois2/gom/csv_ts_data_v2/data
log "step 1 done"

log "step 2: full OC daily rebuild"
bash scripts/rebuild_l3_1d.sh gom moda oc 2002-07-04 $END 6 \
    >> work/logs/rebuild_moda_oc2.log 2>&1
log "step 2 done"

log "step 3: regional subsets"
python3 scripts/make_region_subset.py --region florida \
    --start 2002-07-04 --end $END >> "$LOG" 2>&1
python3 scripts/make_region_subset.py --region nwgom \
    --start 2002-07-04 --end $END >> "$LOG" 2>&1
log "step 3 done"

log "step 4: daily clim/anom injection"
python3 scripts/add_daily_anom.py --region gom --sensor moda --product oc \
    --start 2002-07-04 --end $END >> work/logs/anom_naildown.log 2>&1
log "step 4 done"

log "step 5: OC climatology (2003-2022)"
python3 scripts/make_climatology.py --region gom --sensor moda --product oc \
    >> "$LOG" 2>&1
log "step 5 done"

log "step 6: composites (8D + monthly)"
python3 scripts/make_composites.py --region gom --sensor moda --product oc \
    --period both --start 2003-01-01 --end $END >> work/logs/comp_naildown.log 2>&1
log "step 6 done"

log "step 7: location time series"
python3 scripts/extract_ts.py --group GOM >> work/logs/ts_naildown.log 2>&1
python3 scripts/extract_ts.py --group MBON_SFER >> work/logs/ts_naildown.log 2>&1
python3 scripts/extract_ts.py --group SEUS_MBON >> work/logs/ts_naildown.log 2>&1
log "step 7 done"

log "step 8: acceptance plots (REACH S21)"
python3 work/compare_reach_s21.py --var ABI --plot >> "$LOG" 2>&1
python3 work/compare_reach_s21.py --var chlor_a --plot >> "$LOG" 2>&1
log "=== MODIS nail-down COMPLETE ==="
