#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
test -f .env
get(){ sed -n "s/^$1=//p" .env | head -n 1; }
host=$(get DASHBOARD_BIND); port=$(get DASHBOARD_PORT)
host=${host:-127.0.0.1}; port=${port:-8088}
[ "$host" != 0.0.0.0 ] || host=127.0.0.1
user=$(get DASHBOARD_USER); pass=$(get DASHBOARD_PASSWORD)
test -n "$user" && test -n "$pass"
# Generated credentials are simple tokens; refuse unsupported netrc syntax.
[[ "$user" =~ ^[a-zA-Z0-9_.-]+$ && "$pass" =~ ^[a-zA-Z0-9_.-]+$ ]]
umask 077
auth=$(mktemp); trap 'rm -f "$auth"' EXIT
printf 'machine %s login %s password %s
' "$host" "$user" "$pass" > "$auth"
base="http://$host:$port"
docker compose ps
[ "$(curl -sS --max-time 10 -o /dev/null -w '%{http_code}' "$base/api/kpi")" = 401 ]
curl -fsS --max-time 15 --netrc-file "$auth" "$base/" | grep -q 'id="root"'
for path in 'kpi?period=15m' 'timeseries?period=15m' 'services?period=15m' 'geography?period=15m' 'users?period=15m&limit=1'; do
  curl -fsS --max-time 60 --netrc-file "$auth" "$base/api/$path" | python3 -c 'import json,sys; json.load(sys.stdin)'
  printf 'PASS API %s
' "$path"
done
docker compose exec -T clickhouse sh -c 'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --database analytics --query "SELECT count() AS records, min(ts) AS oldest, max(ts) AS newest FROM traffic FINAL FORMAT Vertical"'
docker compose exec -T clickhouse sh -c 'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --query "SELECT name, formatReadableSize(free_space) AS free FROM system.disks"'
docker stats --no-stream $(docker compose ps -q)
df -h /var/lib/docker
docker compose logs --tail=15 collector
echo 'PASS: authenticated dashboard and REST checks. Browser and WebSocket on this host still require verification.'

printf 'History replay and queue state (SQLite read-only):\\n'
if ! docker compose exec -T collector python - < scripts/replay_status.py; then
  echo 'WARNING: replay status could not be read; remaining live checks will continue.'
fi
