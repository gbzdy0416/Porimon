#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [[ "${1:-}" == "--help" || "${1:-}" == "-h" ]]; then
  echo "Usage: bash scripts/run_gpt_paper.sh [command [args...]]"
  echo "Loads GPT_PAPER_ENV_FILE, configs/gpt_paper.env, .env, or exported API settings."
  echo "Without a command, runs the legacy PokeLLMon entrypoint (101 battles; requires PyTorch)."
  echo "For a small comparison, use scripts/run_agent_ablation_pool.py --help."
  exit 0
fi

# Env file: explicit GPT_PAPER_ENV_FILE, else configs/gpt_paper.env, else repo-root .env.
# When no file is present, use variables already exported by the caller.
ENV_FILE=""
if [[ -n "${GPT_PAPER_ENV_FILE:-}" ]]; then
  ENV_FILE="$GPT_PAPER_ENV_FILE"
  if [[ ! -f "$ENV_FILE" ]]; then
    echo "GPT_PAPER_ENV_FILE does not name an existing file: $ENV_FILE" >&2
    exit 1
  fi
elif [[ -f "$ROOT_DIR/configs/gpt_paper.env" ]]; then
  ENV_FILE="$ROOT_DIR/configs/gpt_paper.env"
elif [[ -f "$ROOT_DIR/.env" ]]; then
  ENV_FILE="$ROOT_DIR/.env"
fi

if [[ -n "$ENV_FILE" ]]; then
  set -a
  source "$ENV_FILE"
  set +a
fi

if [[ -z "${OPENAI_API_KEY:-}" || -z "${OPENAI_MODEL:-}" ]]; then
  echo "Set OPENAI_API_KEY and OPENAI_MODEL in the environment or a configuration file." >&2
  echo "Example configuration: $ROOT_DIR/configs/gpt_paper.env.example" >&2
  exit 1
fi

cd "$ROOT_DIR/repos/PokeLLMon"

if [[ $# -eq 0 ]]; then
  python src/infer_gpt.py action_format=paper_legacy
else
  "$@"
fi
