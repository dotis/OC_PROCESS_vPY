#!/bin/bash
# push_seashell.sh - copy new-pipeline products to the ERDDAP server (seashell).
#
# Source is the LOCAL master on /mnt/bay4 (not /srv/pgs, which is unreliable).
# Same rsync style as the legacy crontab lines (-u -d: update, files in the
# top directory only). No --delete: a file removed here stays on seashell
# until removed by hand.
#
# Datasets (ERDDAP XML in this folder):
#   moda_sst4_1d_gom  <- /mnt/bay4/gom/L3_1D_moda_v2/SST4/   (moda_sst4_1d_gom.xml)
#   moda_oc_1d_gom    <- /mnt/bay4/gom/L3_1D_moda_v2/OC/     (moda_oc_1d_gom.xml)
#   vsnpp_sstn_1d_gom <- /mnt/bay4/gom/L3_1D_snpp_v2/SSTN/   (vsnpp_sstn_1d_gom.xml)
#
# Needs key-based ssh from this host to dotis@seashell.marine.usf.edu.
# Usage: erddap/push_seashell.sh            (all datasets)
#        erddap/push_seashell.sh --dry-run
set -u
HOST=dotis@seashell.marine.usf.edu
EXTRA=("$@")
rc_all=0
push() {   # push <local dir> <remote dir>
    if ! mountpoint -q /mnt/bay4; then
        echo "$(date -u '+%F %T') /mnt/bay4 not mounted - skipped $2"; return 3
    fi
    rsync -v -u -d --timeout=600 -e "ssh -o BatchMode=yes -o ConnectTimeout=30" \
        --include='*.nc' --exclude='*' "${EXTRA[@]}" "$1/" "$HOST:$2/"
    local rc=$?
    echo "$(date -u '+%F %T') $2 rc=$rc"
    return $rc
}
push /mnt/bay4/gom/L3_1D_moda_v2/SST4 /mnt/sdb/moda_sst4_1d_gom || rc_all=$?
push /mnt/bay4/gom/L3_1D_moda_v2/OC   /mnt/sdb/moda_oc_1d_gom   || rc_all=$?
push /mnt/bay4/gom/L3_1D_snpp_v2/SSTN /mnt/sdc/vsnpp_sstn_1d_gom || rc_all=$?
push /mnt/bay4/gom/L3_1D_snpp_v2/OC   /mnt/sdc/vsnpp_oc_1d_gom   || rc_all=$?
exit $rc_all
