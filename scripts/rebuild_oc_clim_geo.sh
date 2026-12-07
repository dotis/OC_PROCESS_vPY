#!/bin/bash
# rebuild_oc_clim_geo.sh - Rebuild the MODIS OC climatology (2003-2022)
# with geometric-mean chlor_a and straylight-mask exclusion, then refresh
# the two test composite packages against the new set.
set -u
CODE=/srv/yin/dotis/DB_files/DB_vpy
cd "$CODE"
LOG=work/logs/clim_rebuild_geo.log
log() { echo "$(date '+%F %T') $*" >> "$LOG"; }

log "=== OC clim rebuild (geo mean + straylight exclusion) started ==="
python3 scripts/make_climatology.py --region gom --sensor moda --product oc \
    >> "$LOG" 2>&1 && log "oc clim rebuilt" || log "WARN: oc clim rebuild FAILED"
log "refreshing test packages (8D 2021-02-26, MO 2021-08)"
python3 scripts/make_composites.py --region gom --sensor moda --product oc \
    --period 8d --start 2021-02-26 --end 2021-03-05 >> "$LOG" 2>&1
python3 scripts/make_composites.py --region gom --sensor moda --product oc \
    --period monthly --start 2021-08-01 --end 2021-08-31 >> "$LOG" 2>&1
log "=== OC clim rebuild finished ==="
