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
#   vsnpp_oc_1d_gom   <- /mnt/bay4/gom/L3_1D_snpp_v2/OC/     (vsnpp_oc_1d_gom.xml)
#   <sensor>_<8d|mon>_gom <- /mnt/bay4/gom/L3_<8D|MO>_*_v2/... (composites, see below)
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
# composites (moda/make_composite.py; XMLs from erddap/make_composite_xml.py).
# A composite folder not yet created on seashell is skipped, not an error.
push_new() {   # push_new <local dir> <remote dir>
    if ! ssh -o BatchMode=yes -o ConnectTimeout=30 "$HOST" test -d "$2"; then
        echo "$(date -u '+%F %T') $2 not on seashell yet - skipped"; return 0
    fi
    push "$1" "$2"
}
push_new /mnt/bay4/gom/L3_8D_moda_v2/OC   /mnt/sdb/moda_oc_8d_gom     || rc_all=$?
push_new /mnt/bay4/gom/L3_8D_moda_v2/SST4 /mnt/sdb/moda_sst4_8d_gom   || rc_all=$?
push_new /mnt/bay4/gom/L3_MO_moda_v2/OC   /mnt/sdd/moda_oc_mon_gom    || rc_all=$?
push_new /mnt/bay4/gom/L3_MO_moda_v2/SST4 /mnt/sdd/moda_sst4_mon_gom  || rc_all=$?
push_new /mnt/bay4/gom/L3_8D_snpp_v2/OC   /mnt/sdd/vsnpp_oc_8d_gom    || rc_all=$?
push_new /mnt/bay4/gom/L3_MO_snpp_v2/OC   /mnt/sdd/vsnpp_oc_mon_gom   || rc_all=$?
push_new /mnt/bay4/gom/L3_8D_snpp_v2/SSTN /mnt/sdd/vsnpp_sstn_8d_gom  || rc_all=$?
push_new /mnt/bay4/gom/L3_MO_snpp_v2/SSTN /mnt/sdd/vsnpp_sstn_mon_gom || rc_all=$?
# PACE OCI dailies, florida (user 2026-12-28; alongside the legacy PACE datasets)
push_new /mnt/bay4/florida/L3_1D_pace_v2/OC_AOP /mnt/sdd/pace_aop_1d_fl || rc_all=$?
push_new /mnt/bay4/florida/L3_1D_pace_v2/OC_BGC /mnt/sdd/pace_bgc_1d_fl || rc_all=$?
push_new /mnt/bay4/florida/L3_1D_pace_v2/OC_IOP /mnt/sdd/pace_iop_1d_fl || rc_all=$?
exit $rc_all
