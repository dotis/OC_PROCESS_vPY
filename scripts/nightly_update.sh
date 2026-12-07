#!/bin/bash
# nightly_update.sh - Nightly dashboard pipeline for one stream (MODIS OC
# first; add PACE/S3/VIIRS blocks as their archives come online).
#
#   1) fetch recent NRT L2 (last 3 days) + purge superseded
#   2) build the daily L3 for yesterday (final preferred over NRT)
#   3) inject daily <var>_clim / <var>_anom layers
#   4) build regional subsets for yesterday (inherit the layers)
#   phase 5) if an 8-day window completed yesterday: 8D composite + anomaly
#   phase 6) if a month completed yesterday: monthly composite + anomaly
#   phase 7) location time-series update (GOM, MBON_SFER, SEUS_MBON) —
#            incremental (--update reads only the last ~2 weeks)
#
# Climatologies are NOT rebuilt here (they change only when the base
# period is re-decided; anomalies reference the existing clim set).
#
# Design notes:
# - steps 2-4 are idempotent (skip-existing / stamped base period), so
#   re-runs and backfills are safe
# - step 5 uses make_composites for the completed window; it packs the
#   8D mean + climatology slice + anomaly in one file
# - monthly_l2_update.sh (cron monthly) upgrades NRT to finals; the next
#   nightly rebuild of affected days picks finals up automatically
# - DRAFT: not yet in cron_test.txt activation; wire after the sequencer
#   finishes (MODIS OC rebuild -> SST4 -> PACE -> S3 -> SEUS)
set -u
CODE=/srv/yin/dotis/DB_files/DB_vpy
cd "$CODE"
LOG=${NIGHTLY_LOG:-work/logs/nightly.log}
log() { echo "$(date '+%F %T') $*" >> "$LOG"; }

YDAY=$(date -d "-1 day" +%F)

# --- 1) recent NRT L2 -------------------------------------------------------
bash scripts/daily_l2_nrt.sh >> "$LOG" 2>&1 || log "WARN: NRT refresh failed"

# --- timing gate: make sure the preceding UTC day's granules are posted ------
# (nightly runs at 12:00 UTC, ~12+ h after the day ends; OB.DAAC NRT posts
# within ~3-10 h of acquisition. If day YDAY still has no granules, skip its
# build - the 3-day self-heal below picks it up on a later night.)
NL2=$(ls /srv/pgs/rois2/gom/L2_MODA_r2022/OC/AQUA_MODIS.$(date -d $YDAY +%Y%m%d)T*.L2.OC*.nc 2>/dev/null | wc -l)
if [ "$NL2" -eq 0 ]; then
    log "WARN: no L2 granules yet for $YDAY - skipping its L3 build (will self-heal)"
else
    log "$YDAY: $NL2 OC L2 granule(s) present - building"
fi

# --- 2) daily L3 for the last 3 days (idempotent; self-heals late data) ------
for D in 0 1 2; do
    DD=$(date -d "-$D day" +%F)
    python3 scripts/make_l3_1d.py --region gom --sensor moda --product oc \
        --date $DD >> "$LOG" 2>&1 || log "WARN: daily L3 build failed for $DD"
done

# --- 2b) verify the new daily files (collapse/range checks) ------------------
#     red/yellow here means the build produced bad products; the injection
#     and subsets still run, but the morning email will flag it
python3 scripts/verify_products.py --since $(date -d "-2 day" +%F) \
    --stream "gom moda oc" >> "$LOG" 2>&1 \
    || log "WARN: product verification flagged issues - see above"

# --- 3) daily clim/anom injection (BEFORE subsets so the subsets inherit
#        the <var>_clim/<var>_anom layers) ------------------------------------
python3 scripts/add_daily_anom.py --region gom --sensor moda --product oc \
    --start $(date -d "-2 day" +%F) --end $(date -d "-0 day" +%F) >> "$LOG" 2>&1 \
    || log "WARN: daily anomaly injection failed"

# --- 4) regional subsets for the same 3 days (inherit the layers) ------------
for D in 0 1 2; do
    DD=$(date -d "-$D day" +%F)
    for R in florida nwgom; do
        python3 scripts/make_region_subset.py --region $R --date $DD \
            >> "$LOG" 2>&1 || log "WARN: subset $R failed for $DD"
    done
done

# --- 5) completed 8-day window (yesterday was a window end) -------------------
W=$(python3 -c "
from datetime import date, timedelta
d = date.fromisoformat('$YDAY')
jan1 = date(d.year, 1, 1)
k = (d - jan1).days + 1
if (d - jan1).days % 8 == 7 or d == date(d.year, 12, 31):
    n = min(k, 8)
    print(f'{jan1 + timedelta(days=k - n)} {d}')
")
if [ -n "$W" ]; then
    read -r W0 W1 <<< "$W"
    log "8-day window $W0..$W1 completed; building composite"
    python3 scripts/make_composites.py --region gom --sensor moda \
        --product oc --period 8d --start $W0 --end $W1 >> "$LOG" 2>&1 \
        || log "WARN: 8D composite failed for $W0..$W1"
fi

# --- 6) completed month (yesterday was month end) ----------------------------
if [ "$(date -d "$YDAY +1 day" +%m)" != "$(date -d $YDAY +%m)" ]; then
    MO=$(date -d $YDAY +%Y%m)
    log "month $MO completed; building monthly composite"
    python3 scripts/make_composites.py --region gom --sensor moda \
        --product oc --period monthly --start ${MO}01 --end $YDAY \
        >> "$LOG" 2>&1 || log "WARN: monthly composite failed for $MO"
fi

# --- 7) location time-series update (incremental; reads only the last
#        ~2 weeks of dailies and merges over the existing CSVs) -------------
for G in GOM MBON_SFER SEUS_MBON; do
    python3 scripts/extract_ts.py --group $G --update >> "$LOG" 2>&1 \
        || log "WARN: TS extraction $G failed"
done

log "nightly update finished"
