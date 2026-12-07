#!/bin/bash
# rebuild_l3_1d.sh - Full (re)build of daily L3 files over a date range,
# split across N parallel workers (each with its own temp workdir).
#
# Usage: bash scripts/rebuild_l3_1d.sh REGION SENSOR PRODUCT START END [WORKERS]
#   e.g. bash scripts/rebuild_l3_1d.sh gom moda oc 2002-07-04 2026-11-16 6
#
# Idempotent: existing daily files are skipped, so the run can be stopped
# and restarted at any time. Logs: work/logs/rebuild_workerN.log
set -u
REGION=$1; SENSOR=$2; PRODUCT=$3; START=$4; END=$5; WORKERS=${6:-6}
CODE=/srv/yin/dotis/DB_files/DB_vpy
cd "$CODE"
mkdir -p work/logs

CHUNKS=$(python3 - "$START" "$END" "$WORKERS" <<'EOF'
import sys
from datetime import date, timedelta
s = date.fromisoformat(sys.argv[1])
e = date.fromisoformat(sys.argv[2])
n = int(sys.argv[3])
total = (e - s).days + 1
step = (total + n - 1) // n
for i in range(n):
    a = s + timedelta(days=i * step)
    b = min(e, a + timedelta(days=step - 1))
    if a > e:
        break
    print(a.isoformat(), b.isoformat())
EOF
)

echo "$(date '+%F %T') rebuild $REGION $SENSOR $PRODUCT $START..$END with $WORKERS workers"
echo "$CHUNKS"
i=0
while read -r a b; do
  [ -z "$a" ] && continue
  i=$((i + 1))
  mkdir -p "/tmp/l3tmp_${PRODUCT}_w$i"
  echo "  worker $i: $a .. $b"
  L3_WORKDIR="/tmp/l3tmp_${PRODUCT}_w$i" \
    python3 scripts/make_l3_1d.py --region "$REGION" --sensor "$SENSOR" \
        --product "$PRODUCT" --start "$a" --end "$b" \
        > "work/logs/rebuild_${SENSOR}_${PRODUCT}_worker$i.log" 2>&1 &
done <<< "$CHUNKS"
wait
echo "$(date '+%F %T') REBUILD COMPLETE"
