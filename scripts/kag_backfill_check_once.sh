#!/usr/bin/env bash
# 单次检查：有 pending 的长期 KAG 记忆就补跑，没有就退出。
# 设计给 launchd 周期性调用（见 com.thesisproject.kagwatch.plist），
# 不自带循环/sleep，交给 launchd 的 StartInterval 控制节奏，
# 这样不依赖任何终端/agent 会话存活，重启机器也能自动恢复。
set -u
cd "$(dirname "$0")/.."

RUN_DIR="battle_log/multistage_tournament/20260808-082940"
PY=/opt/anaconda3/envs/thesisproject/bin/python

n=$(find "$RUN_DIR" -path "*.pending*" -name "*.json" 2>/dev/null | wc -l | tr -d ' ')
ts=$(date '+%Y-%m-%d %H:%M:%S')
if [ "$n" -gt 0 ]; then
  echo "[kag-watch] $ts: $n pending item(s) found, running backfill..."
  "$PY" scripts/backfill_long_term_kag.py "$RUN_DIR"
else
  echo "[kag-watch] $ts: no pending items"
fi
