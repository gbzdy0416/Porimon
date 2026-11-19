#!/usr/bin/env bash
# 等 API 恢复健康后自动启动 multistage 重跑。
# 用法：nohup ./scripts/start_when_healthy.sh > /tmp/start_when_healthy.log 2>&1 &
set -u
cd "$(dirname "$0")/.."

PY=/opt/anaconda3/envs/thesisproject/bin/python
RUN_DIR=/Users/zhuodongyin/Desktop/thesisproject/battle_log/multistage_tournament/20260808-082940
NEED=3   # 连续成功次数
ok=0

echo "[guard] waiting for API health ($NEED consecutive pings)..."
while [ "$ok" -lt "$NEED" ]; do
  if "$PY" -c "
import sys; sys.path.insert(0, 'scripts')
from run_agent_ablation_pool import _load_env_file, _default_env_file
_load_env_file(_default_env_file())
from llm_api import make_openai_client, resolve_openai_model
c = make_openai_client()
c.chat.completions.create(model=resolve_openai_model(None),
    messages=[{'role':'user','content':'ping'}], max_completion_tokens=4)
" 2>/dev/null; then
    ok=$((ok + 1)); echo "[guard] ping ok ($ok/$NEED) $(date '+%H:%M:%S')"
  else
    ok=0; echo "[guard] ping fail $(date '+%H:%M:%S')"
  fi
  sleep 60
done

echo "[guard] API healthy — launching multistage resume"
exec "$PY" scripts/run_multistage_tournament.py --resume --run-dir "$RUN_DIR"
