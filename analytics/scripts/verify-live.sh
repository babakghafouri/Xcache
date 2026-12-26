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
printf 'machine %s login %s password %s\n' "$host" "$user" "$pass" > "$auth"
base="http://$host:$port"
docker compose ps
[ "$(curl -sS --max-time 10 -o /dev/null -w '%{http_code}' "$base/api/kpi")" = 401 ]
curl -fsS --max-time 15 --netrc-file "$auth" "$base/" | grep -q 'id="root"'

api_check(){
  local path="$1" payload summary
  payload="$(curl -fsS --max-time 60 --netrc-file "$auth" "$base/api/$path")"
  summary="$(printf '%s' "$payload" | python3 -c '
import json,sys
x=json.load(sys.stdin)
if isinstance(x,dict):
    parts=[]
    if "available" in x: parts.append("available="+str(bool(x["available"])))
    if "status" in x: parts.append("status="+str(x["status"]))
    if "queue_rows" in x: parts.append("queue="+str(x["queue_rows"]))
    if "active_count" in x: parts.append("active_alerts="+str(x["active_count"]))
    if "points" in x: parts.append("samples="+str(len(x["points"])))
    if "items" in x: parts.append("items="+str(len(x["items"])))
    if "series" in x: parts.append("series="+str(len(x["series"])))
    print(" ".join(parts) or "object")
elif isinstance(x,list):
    print("rows="+str(len(x)))
else:
    print("valid")
')"
  printf 'PASS API %s (%s)\n' "$path" "$summary"
}
for path in \
  'kpi?period=15m' 'timeseries?period=15m' 'service-series?period=15m' \
  'services?period=15m' 'geography?period=15m' 'users?period=15m&limit=1' \
  'network' 'resources' 'storage-io' 'storage-capacity' 'cache-capacity' 'collector' 'alerts'; do
  api_check "$path"
done

docker compose exec -T clickhouse sh -c 'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --database analytics --query "SELECT count() AS records, min(ts) AS oldest, max(ts) AS newest FROM traffic FINAL FORMAT Vertical"'
docker compose exec -T clickhouse sh -c 'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --query "SELECT name, formatReadableSize(free_space) AS free FROM system.disks"'
printf 'Collector spool filesystem:\n'
docker compose exec -T collector df -h /state
printf 'History replay and queue state (SQLite read-only):\n'
if ! docker compose exec -T collector python - < scripts/replay_status.py; then
  echo 'WARNING: replay status could not be read; remaining live checks will continue.'
fi

# Send the Basic Auth token through stdin, not command-line arguments or logs.
{
  printf '%s\n' "$(printf '%s:%s' "$user" "$pass" | base64 | tr -d '\n')"
  cat <<'PY'
import asyncio, json, os
from websockets.legacy.client import connect

AUTH = "Basic " + os.environ["WS_AUTH"]
ORIGIN = "http://frontend:8080"

async def check():
    async with connect(
        "ws://frontend:8080/api/telemetry",
        origin=ORIGIN,
        extra_headers={"Authorization": AUTH},
    ) as ws:
        ready = json.loads(await asyncio.wait_for(ws.recv(), 15))
        assert ready.get("type") == "ready"
        for key in ("network", "resources", "storage"):
            assert key in ready and "available" in ready[key]
        sample = json.loads(await asyncio.wait_for(ws.recv(), 5))
        assert sample.get("type") == "sample"
        for key in ("network", "resources", "storage"):
            assert "point" in sample[key]
        states = ", ".join(f"{key}={ready[key]['available']}" for key in ("network", "resources", "storage"))
        print("PASS WebSocket telemetry handshake and sample (" + states + ")")

    async with connect(
        "ws://frontend:8080/api/live",
        origin=ORIGIN,
        extra_headers={"Authorization": AUTH},
    ) as ws:
        ready = json.loads(await asyncio.wait_for(ws.recv(), 15))
        assert ready.get("type") == "ready"
        print("PASS WebSocket live-log authentication and handshake")

asyncio.run(check())
PY
} | docker compose exec -T backend sh -c 'IFS= read -r WS_AUTH; export WS_AUTH; python -'

docker stats --no-stream $(docker compose ps -q)
df -h /var/lib/docker
docker compose logs --tail=15 collector
echo 'PASS: authenticated REST and WebSocket checks. Browser rendering still requires separate verification.'
