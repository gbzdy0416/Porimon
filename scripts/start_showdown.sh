#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SD="$ROOT/repos/pokemon-showdown"
cd "$SD"
if [[ ! -f config/config.js ]]; then
  cp config/config-example.js config/config.js
fi
exec node pokemon-showdown start --no-security
