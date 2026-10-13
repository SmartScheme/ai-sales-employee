#!/bin/sh
# Nightly logical backup with 14-day retention (runs inside the postgres image).
set -eu
mkdir -p /backups
while true; do
  ts=$(date -u +%Y%m%dT%H%M%SZ)
  pg_dump -h postgres -U app -d sales_ai -Fc -f "/backups/sales_ai-$ts.dump" \
    && echo "backup ok $ts" || echo "backup FAILED $ts"
  find /backups -name 'sales_ai-*.dump' -mtime +14 -delete
  sleep 86400
done
