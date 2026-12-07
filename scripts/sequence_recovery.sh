#!/bin/bash
# sequence_recovery.sh - Rerun the sequencer phases that failed when the
# /srv/pgs CIFS mount went down mid-run (2026-11-22..23): S3 copy+fetch,
# S3 rebuilds, VIIRS GOM fetch+rebuild, SEUS fetch+rebuilds.
# A CIFS write-test runs before each phase; if the mount is down, the
# phase is skipped and retried on the next loop pass instead of crashing.
set -u
CODE=/srv/yin/dotis/DB_files/DB_vpy
cd "$CODE"
LOG=work/logs/sequence.log
log() { echo "$(date '+%F %T') $*" >> "$LOG"; }

pgs_ok() {
    python3 - <<'EOF' 2>/dev/null
import os, tempfile, sys
try:
    fd, p = tempfile.mkstemp(dir='/srv/pgs/rois2', prefix='.wtest_')
    os.write(fd, b'x'); os.close(fd); os.remove(p)
    sys.exit(0)
except Exception:
    sys.exit(1)
EOF
}

wait_pgs() {
    local n=0
    until pgs_ok; do
        n=$((n + 1))
        if [ $n -ge 180 ]; then
            log "FATAL: /srv/pgs unwritable for 3h - aborting recovery"
            exit 2
        fi
        log "WARN: /srv/pgs unwritable; retrying in 60s ($n/180)"
        sleep 60
    done
}

log "=== recovery sequencer started (rerunning phases 5-10) ==="

# --- phase 5: S3 copy + fetch (rsync resumes/re-copies partial files) -------
wait_pgs
log "phase 5 (recovery): S3 L2 fetch"
bash scripts/fetch_s3_v1.sh >> work/logs/fetch_s3.log 2>&1 || \
    log "phase 5 (recovery): fetch_s3_v1.sh exited nonzero"
log "phase 5 (recovery) done"

# --- phase 6: S3 L3 rebuilds ------------------------------------------------
wait_pgs
log "phase 6 (recovery): S3 L3 rebuild (s3b)"
bash scripts/rebuild_l3_1d.sh sfl s3b oc 2018-04-25 2026-11-18 6 \
    >> work/logs/rebuild_s3b.log 2>&1
wait_pgs
log "phase 6 (recovery): S3 L3 rebuild (s3a, resumes)"
bash scripts/rebuild_l3_1d.sh sfl s3a oc 2016-04-16 2026-11-18 6 \
    >> work/logs/rebuild_s3a.log 2>&1
log "phase 6 (recovery) done"

# --- phase 7: VIIRS GOM fetch ------------------------------------------------
wait_pgs
log "phase 7 (recovery): VIIRS GOM L2 fetch"
bash scripts/fetch_viirs_v1.sh gom >> work/logs/fetch_viirs.log 2>&1 || \
    log "phase 7 (recovery): fetch_viirs_v1.sh exited nonzero"
log "phase 7 (recovery) done"

# --- phase 8: VIIRS GOM L3 rebuilds ------------------------------------------
wait_pgs
log "phase 8 (recovery): VIIRS L3 rebuild (gom snpp)"
bash scripts/rebuild_l3_1d.sh gom snpp oc 2012-01-02 2026-11-18 6 \
    >> work/logs/rebuild_viirs_snpp_gom.log 2>&1
wait_pgs
log "phase 8 (recovery): VIIRS L3 rebuild (gom japs1)"
bash scripts/rebuild_l3_1d.sh gom japs1 oc 2017-12-01 2026-11-18 6 \
    >> work/logs/rebuild_viirs_j1_gom.log 2>&1
log "phase 8 (recovery) done"

# --- phase 9: SEUS L2 fetch ---------------------------------------------------
wait_pgs
log "phase 9 (recovery): SEUS L2 fetch"
bash scripts/fetch_moda_seus.sh >> work/logs/fetch_moda_seus.log 2>&1 || \
    log "phase 9 (recovery): fetch_moda_seus.sh exited nonzero"
bash scripts/fetch_viirs_v1.sh seus >> work/logs/fetch_viirs.log 2>&1 || \
    log "phase 9 (recovery): fetch_viirs_v1.sh seus exited nonzero"
log "phase 9 (recovery) done"

# --- phase 10: SEUS L3 rebuilds -----------------------------------------------
wait_pgs
log "phase 10 (recovery): SEUS L3 rebuild (moda oc)"
bash scripts/rebuild_l3_1d.sh seus moda oc 2002-07-04 2026-11-18 6 \
    >> work/logs/rebuild_seus_moda.log 2>&1
wait_pgs
log "phase 10 (recovery): SEUS L3 rebuild (snpp oc)"
bash scripts/rebuild_l3_1d.sh seus snpp oc 2012-01-02 2026-11-18 6 \
    >> work/logs/rebuild_viirs_snpp_seus.log 2>&1
wait_pgs
log "phase 10 (recovery): SEUS L3 rebuild (japs1 oc)"
bash scripts/rebuild_l3_1d.sh seus japs1 oc 2017-12-01 2026-11-18 6 \
    >> work/logs/rebuild_viirs_j1_seus.log 2>&1
log "phase 10 (recovery) done"
log "=== RECOVERY COMPLETE ==="
