#!/usr/bin/env bash
set -uo pipefail
cd "$(dirname "$0")/.."
for name in ngrok dialer worker api; do
  if [[ -f .run/$name.pid ]]; then
    kill "$(cat .run/$name.pid)" 2>/dev/null && echo "stopped $name"
    rm -f ".run/$name.pid"
  fi
done
