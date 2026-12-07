#!/bin/bash
# resume_recovery_when_pgs.sh - Wait for the /srv/pgs mount to come back,
# then relaunch the recovery sequencer (phases 5-10). Patience: 48h.
set -u
CODE=/srv/yin/dotis/DB_files/DB_vpy
cd "$CODE"
LOG=work/logs/sequence.log
log() { echo "$(date '+%F %T') $*" >> "$LOG"; }

pgs_ok() {
    # probe in a subprocess with a timeout: a hung CIFS mount blocks
    # indefinitely and would otherwise kill the watchdog silently
    python3 - <<'EOF' 2>/dev/null
import os, subprocess, sys
try:
    r = subprocess.run(
        ["python3", "-c",
         "import os,tempfile;"
         "fd,p=tempfile.mkstemp(dir='/srv/pgs/rois2',prefix='.wt_');"
         "os.write(fd,b'x');os.close(fd);os.remove(p)"],
        timeout=30)
    sys.exit(r.returncode)
except subprocess.TimeoutExpired:
    sys.exit(1)
EOF
}

n=0
log "=== recovery watchdog started (waiting for /srv/pgs, max 48h) ==="
until pgs_ok; do
    n=$((n + 1))
    if [ $n -ge 576 ]; then
        log "watchdog: /srv/pgs still down after 48h - giving up"
        exit 2
    fi
    sleep 300
done
log "watchdog: /srv/pgs is back (after $((n * 5)) min); relaunching recovery"
exec bash scripts/sequence_recovery.sh
