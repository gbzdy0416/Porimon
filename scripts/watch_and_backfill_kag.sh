#!/usr/bin/env bash
# 定期检查长期 KAG 记忆的 pending 落盘文件，一有就自动补跑 backfill_long_term_kag.py。
#
# 用法：
#   nohup ./scripts/watch_and_backfill_kag.sh <run_dir> [interval_seconds] \
#     > /tmp/kag_backfill_watch.log 2>&1 &
#
# 例：
#   nohup ./scripts/watch_and_backfill_kag.sh \
#     battle_log/multistage_tournament/20260808-082940 300 \
#     > /tmp/kag_backfill_watch.log 2>&1 &
set -u
cd "$(dirname "$0")/.."

RUN_DIR="${1:?usage: watch_and_backfill_kag.sh <run_dir> [interval_seconds]}"
INTERVAL="${2:-300}"   # 默认每 5 分钟检查一次
PY=/opt/anaconda3/envs/thesisproject/bin/python

echo "[kag-watch] watching $RUN_DIR every ${INTERVAL}s (pid $$)"

while true; do
  n=$(find "$RUN_DIR" -path "*.pending*" -name "*.json" 2>/dev/null | wc -l | tr -d ' ')
  ts=$(date '+%Y-%m-%d %H:%M:%S')
  if [ "$n" -gt 0 ]; then
    echo "[kag-watch] $ts: $n pending item(s) found, running backfill..."
    "$PY" scripts/backfill_long_term_kag.py "$RUN_DIR"
  else
    echo "[kag-watch] $ts: no pending items"
  fi
  sleep "$INTERVAL"
done
