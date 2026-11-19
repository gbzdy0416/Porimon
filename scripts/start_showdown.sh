#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SD="$ROOT/repos/pokemon-showdown"
cd "$SD"
if [[ ! -f config/config.js ]]; then
  cp config/config-example.js config/config.js
fi
# Fresh clones do not contain ignored runtime directories.
mkdir -p logs/repl config/chat-plugins
echo "Starting Pokemon Showdown with local-bot authentication (configured port; default 8000)."
exec node pokemon-showdown start --no-security
