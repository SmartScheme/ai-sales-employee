#!/usr/bin/env bash
# One command to run the whole platform locally for a demo:
# Postgres -> migrations -> API -> outbox worker -> campaign dialer -> ngrok -> Vapi webhook sync.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p .run

start() {  # name, command...
  local name=$1; shift
  if [[ -f .run/$name.pid ]] && kill -0 "$(cat .run/$name.pid)" 2>/dev/null; then
    echo "  $name already running"; return
  fi
  nohup "$@" > ".run/$name.log" 2>&1 &
  echo $! > ".run/$name.pid"
  echo "  $name started (pid $!)"
}

echo "▶ Postgres";   docker compose up -d --wait >/dev/null
echo "▶ Migrations"; uv run alembic upgrade head >/dev/null
echo "▶ Services"
start api     uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
start worker  uv run python -m app.presentation.workers.outbox_consumer
start dialer  uv run python -m app.presentation.workers.campaign_dialer
start ngrok   ngrok http 8000 --log stdout

for _ in $(seq 1 40); do curl -sf localhost:8000/health/ready >/dev/null && \
  curl -sf localhost:4040/api/tunnels | grep -q https && break; sleep 0.5; done

echo "▶ Vapi webhook sync"; uv run python scripts/sync_vapi_webhook.py
echo
echo "✅ Dashboard:  http://localhost:8000/dashboard/"
echo "   Logs:       tail -f .run/*.log      Stop: scripts/dev_down.sh"
