#!/bin/bash
# backup_pgs.sh - back up /srv/pgs/rois2/gom to the local disk /mnt/bay4/pgs_backup/gom
#
# What: the products under /srv/pgs/rois2/gom (legacy L3/MEAN products,
# csv/time series, parfiles ...). NOT copied:
#   * L1_* and L2_* folders: pgs is the L2 store (user 2026-12-19: bay4 is
#     for output products, not L2; L2 can be re-downloaded from NASA).
#   * the new-pipeline outputs whose master is /mnt/bay4/gom (L3_*_moda_v2,
#     L3_*_snpp_v2, PILOT_moda_v2).
#
# Safety:
#   * pgs is only read (rsync source); nothing is ever written there.
#   * No --delete: a file removed on pgs stays in the backup.
#   * A file that changed on pgs is updated in the backup and the previous
#     version is kept in /mnt/bay4/pgs_backup/changed/<date>/ (--backup-dir).
#   * Refuses to run if bay4 or pgs is not mounted (fstab nofail: an
#     unmounted bay is an empty folder on the root disk) or if another
#     backup run is still going (lock file).
#   * nice/ionice so the nightly pipeline keeps priority.
#
# Usage:
#   scripts/backup_pgs.sh              # run
#   scripts/backup_pgs.sh --dry-run    # list what would be copied
# Log: work/logs/backup_pgs_<yyyymmdd>.log
set -u
SRC=/srv/pgs/rois2/gom
DST=/mnt/bay4/pgs_backup/gom
CHANGED=/mnt/bay4/pgs_backup/changed/$(date -u +%Y%m%d)
LOG=/srv/yin/dotis/DB_files/DB_vpy/work/logs/backup_pgs_$(date -u +%Y%m%d).log
LOCK=/mnt/bay4/pgs_backup/.backup_pgs.lock

log() { echo "$(date -u '+%F %T') $*" | tee -a "$LOG"; }

mountpoint -q /mnt/bay4 || { log "bay4 not mounted - abort"; exit 3; }
mountpoint -q /srv/pgs  || { log "/srv/pgs not mounted - abort"; exit 3; }
timeout 60 ls "$SRC" >/dev/null 2>&1 || { log "$SRC not answering - abort"; exit 3; }
mkdir -p "$DST" "$(dirname "$CHANGED")"

exec 9>"$LOCK"
flock -n 9 || { log "another backup_pgs run is active - abort"; exit 4; }

log "start $SRC -> $DST $*"
nice -n 15 ionice -c3 rsync -rlt --no-perms --no-owner --no-group \
    --partial-dir=.rsync-partial --timeout=1800 \
    --backup --backup-dir="$CHANGED" \
    --exclude='/L3_1D_moda_v2/' --exclude='/L3_1D_snpp_v2/' \
    --exclude='/L3_8D_moda_v2/' --exclude='/L3_8D_snpp_v2/' \
    --exclude='/L3_MO_moda_v2/' --exclude='/L3_MO_snpp_v2/' \
    --exclude='/L3_CLIM_moda_v2/' --exclude='/L3_CLIM_snpp_v2/' \
    --exclude='/PILOT_moda_v2/' \
    --exclude='/L1_*/' --exclude='/L2_*/' \
    --exclude='*.part' --exclude='.nfs*' \
    --stats "$@" "$SRC/" "$DST/" >>"$LOG" 2>&1
rc=$?
# rc 24 = some source files vanished during the transfer (normal on a live share)
if [ $rc -eq 0 ] || [ $rc -eq 24 ]; then
    log "done rc=$rc"
    case " $* " in
        *" --dry-run "*|*" -n "*) ;;              # a dry run is not a backup
        *) date -u '+%FT%TZ' > /mnt/bay4/pgs_backup/LAST_OK ;;
    esac
else
    log "FAILED rc=$rc"
fi
exit $rc
