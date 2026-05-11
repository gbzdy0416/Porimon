#!/usr/bin/env bash
set -euo pipefail
# Usage: MODEL_PATH=/path/to/file.gguf PORT=8080 ./start_llama_server.sh
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MODEL="${MODEL_PATH:-$HOME/Desktop/metamon/Qwen3.5-35B-A3B-UD-Q4_K_L.gguf}"
PORT="${PORT:-8080}"
CTX="${CTX:-16384}"

if [[ ! -f "$MODEL" ]]; then
  echo "Model not found: $MODEL" >&2
  echo "Set MODEL_PATH to your GGUF." >&2
  exit 1
fi

exec llama-server \
  -m "$MODEL" \
  -c "$CTX" \
  -ngl 99 \
  --host 127.0.0.1 \
  --port "$PORT" \
  --jinja \
  --reasoning off \
  --threads "$(sysctl -n hw.physicalcpu 2>/dev/null || echo 8)"
