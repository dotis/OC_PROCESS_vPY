#!/bin/bash
# climatologies_gom.sh - Build the MODIS GOM climatologies (8D + monthly)
# for the sensor base periods (moda oc -> 2003-2022 per SENSOR_CLIM_PERIOD;
# sst4 follows). One heavy pass at a time; idempotent (existing clim files
# are rewritten only when the base period changes).
set -u
CODE=/srv/yin/dotis/DB_files/DB_vpy
cd "$CODE"
LOG=work/logs/climatologies_gom.log
log() { echo "$(date '+%F %T') $*" >> "$LOG"; }

log "=== MODIS GOM climatologies started ==="
log "moda oc clim (8d + monthly, base 2003-2022)"
python3 scripts/make_climatology.py --region gom --sensor moda --product oc \
    >> "$LOG" 2>&1 && log "moda oc clim done" || log "WARN: moda oc clim FAILED"
log "moda sst4 clim (8d + monthly)"
python3 scripts/make_climatology.py --region gom --sensor moda --product sst4 \
    >> "$LOG" 2>&1 && log "moda sst4 clim done" || log "WARN: moda sst4 clim FAILED"
log "=== MODIS GOM climatologies finished ==="
