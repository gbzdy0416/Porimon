#!/usr/bin/env bash
# 无人值守监控：主锦标赛进程/Showdown 服务器一旦挂了，自动等 API 恢复健康后重启。
# 跟 start_when_healthy.sh 的区别：那个是"一次性"的（用 exec 换掉自己，触发一次就没了），
# 这个是永远循环的看门狗，可以反复自愈很多次，适合你人不在、没法手动重启的场景。
#
# 用法（必须在你自己的终端里跑，不要在 agent 的工具会话里跑，否则进程会跟着会话被清理）：
#   nohup ./scripts/supervise_multistage.sh > /tmp/supervise_multistage.log 2>&1 & disown
#
# 想看状态：tail -f /tmp/supervise_multistage.log
# 想停止：pkill -f supervise_multistage.sh
set -u
cd "$(dirname "$0")/.."

PY=/opt/anaconda3/envs/thesisproject/bin/python
RUN_DIR="battle_log/multistage_tournament/20260808-082940"
SHOWDOWN_DIR="repos/pokemon-showdown"
CHECK_EVERY=60          # 主循环检查间隔（秒）
PING_EVERY=30           # API 健康检查间隔（秒）
PING_NEED=3             # 连续健康几次才算恢复

log() { echo "[supervise] $(date '+%F %T') $*"; }

is_tournament_running() {
  # Match loosely on the run's unique timestamp id, not the full --run-dir
  # string: the live process may have been launched with an absolute path
  # while $RUN_DIR here is relative, so a literal substring match would
  # always report "not running" and cause a duplicate launch (real bug,
  # caught before it fired — see conversation history).
  pgrep -f "run_multistage_tournament.py.*$(basename "$RUN_DIR")" >/dev/null 2>&1
}

is_showdown_running() {
  pgrep -f "pokemon-showdown start" >/dev/null 2>&1
}

wait_for_api_health() {
  local ok=0
  while [ "$ok" -lt "$PING_NEED" ]; do
    if "$PY" -c "
import sys; sys.path.insert(0, 'scripts')
from run_agent_ablation_pool import _load_env_file, _default_env_file
_load_env_file(_default_env_file())
from llm_api import make_openai_client, resolve_openai_model
c = make_openai_client()
c.chat.completions.create(model=resolve_openai_model(None),
    messages=[{'role':'user','content':'ping'}], max_completion_tokens=4)
" 2>/dev/null; then
      ok=$((ok + 1)); log "ping ok ($ok/$PING_NEED)"
    else
      ok=0; log "ping fail"
    fi
    sleep "$PING_EVERY"
  done
}

log "started (pid $$), watching $RUN_DIR"

while true; do
  if ! is_showdown_running; then
    log "Showdown server is down, restarting..."
    ( cd "$SHOWDOWN_DIR" && nohup node pokemon-showdown start --no-security \
        > /tmp/showdown_supervised.log 2>&1 & )
    sleep 10
  fi

  if ! is_tournament_running; then
    log "tournament process not running — waiting for API health before resuming"
    wait_for_api_health
    log "API healthy, relaunching: --resume --run-dir $RUN_DIR"
    nohup "$PY" scripts/run_multistage_tournament.py --resume --run-dir "$RUN_DIR" \
      >> /tmp/multistage_tournament_supervised.log 2>&1 &
    sleep 15
  fi

  sleep "$CHECK_EVERY"
done
