#!/usr/bin/env bash
# Long-lived damage calc server (default port 8090). Pair with:
#   export DAMAGE_ORACLE_URL=http://127.0.0.1:8090/
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export DAMAGE_ORACLE_PORT="${DAMAGE_ORACLE_PORT:-8090}"
export DAMAGE_ORACLE_HOST="${DAMAGE_ORACLE_HOST:-127.0.0.1}"
exec node "$ROOT/scripts/damage_oracle_server.js"
