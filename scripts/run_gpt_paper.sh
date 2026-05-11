#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${GPT_PAPER_ENV_FILE:-$ROOT_DIR/configs/gpt_paper.env}"

if [[ ! -f "$ENV_FILE" ]]; then
  echo "Missing env file: $ENV_FILE" >&2
  echo "Create it from: $ROOT_DIR/configs/gpt_paper.env.example" >&2
  exit 1
fi

set -a
source "$ENV_FILE"
set +a

cd "$ROOT_DIR/repos/PokeLLMon"

if [[ $# -eq 0 ]]; then
  python src/infer_gpt.py action_format=paper_legacy
else
  "$@"
fi
