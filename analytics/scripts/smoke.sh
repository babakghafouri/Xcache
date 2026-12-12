#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
root=$(mktemp -d)
project="xcache-smoke-$$"
export CLICKHOUSE_PASSWORD=$(openssl rand -hex 24) DASHBOARD_PASSWORD=$(openssl rand -hex 24) DASHBOARD_USER=admin
export LANCACHE_LOG_DIR="$root/logs" GEOIP_DIR="$root/geoip" LOG_GID=10001
export DASHBOARD_BIND=127.0.0.1 DASHBOARD_PORT="${SMOKE_PORT:-18088}" BACKFILL_ROTATED=false START_AT_END=false REPLAY_CURRENT_LOG=false
export LOG_FILENAME=access.log BATCH_SIZE=100 FLUSH_SECONDS=0.2
export CACHE_CAPACITY_PATH="$root/cache-probe"
mkdir -p "$LANCACHE_LOG_DIR" "$GEOIP_DIR" "$CACHE_CAPACITY_PATH"
chmod 755 "$CACHE_CAPACITY_PATH"
chmod 755 "$root" "$LANCACHE_LOG_DIR" "$GEOIP_DIR"
touch "$LANCACHE_LOG_DIR/access.log"; chmod 644 "$LANCACHE_LOG_DIR/access.log"
compose(){ docker compose --env-file /dev/null -p "$project" "$@"; }
cleanup(){
  local status=$?
  set +e
  echo "SMOKE CLEANUP: begin"
  jobs -l
  wait
  local wait_status=$?
  echo "SMOKE CLEANUP: background wait status=$wait_status"
  compose down -v --remove-orphans
  local down_status=$?
  echo "SMOKE CLEANUP: compose down status=$down_status"
  rm -rf "$root"
  local rm_status=$?
  echo "SMOKE CLEANUP: temp cleanup status=$rm_status"
  if [ "$status" -eq 0 ] && { [ "$wait_status" -ne 0 ] || [ "$down_status" -ne 0 ] || [ "$rm_status" -ne 0 ]; }; then status=1; fi
  return "$status"
}
trap cleanup EXIT
append(){ printf '[steam] 192.0.2.10 / - - - [%s] "GET /depot/%s HTTP/1.1" 206 %s "-" "test" "%s" "cache.steamcontent.com" "-"\n' "$(LC_ALL=C date -u '+%d/%b/%Y:%H:%M:%S +0000')" "$2" "$2" "$1" >> "$LANCACHE_LOG_DIR/access.log"; }
base="http://127.0.0.1:$DASHBOARD_PORT"
api(){ curl -fsS --max-time 30 -u "$DASHBOARD_USER:$DASHBOARD_PASSWORD" "$base/api/$1"; }
wait_count(){ for _ in $(seq 1 60); do if api 'kpi?period=15m' 2>/dev/null | python -c "import json,sys; assert json.load(sys.stdin)['requests']==$1" 2>/dev/null; then return; fi; sleep 2; done; compose logs --tail 60; return 1; }
append HIT 1000; append MISS 500
compose up -d --build --wait --wait-timeout 240
wait_count 2
compose exec -T collector python - < scripts/replay_status.py | grep -q "History replay: not_initialized"
[ "$(curl -s -o /dev/null -w '%{http_code}' "$base/api/kpi")" = 401 ]
curl -fsS -u "$DASHBOARD_USER:$DASHBOARD_PASSWORD" "$base/" | grep -q 'id="root"'
api 'kpi?period=15m' | python -c 'import json,sys; x=json.load(sys.stdin); assert x["total_bytes"]==1500 and x["hit_bytes"]==1000 and x["miss_bytes"]==500'
api 'timeseries?period=15m' | python -c 'import json,sys; assert json.load(sys.stdin)["points"]'
api 'timeseries?period=1m' | python -c 'import json,sys; x=json.load(sys.stdin); assert x["bucket_seconds"]==1 and x["points"]'
api 'network' | python -c 'import json,sys; x=json.load(sys.stdin); assert x["available"] and x["interfaces"] and len(x["points"])>=2'
api 'resources' | python -c 'import json,sys; x=json.load(sys.stdin); c=x["current"]; assert x["available"] and c["logical_cpus"]>0 and c["ram_total_bytes"]>0 and 0<=c["cpu_pct"]<=100 and 0<=c["ram_pct"]<=100 and len(x["points"])>=2'
[ "$(curl -s -o /dev/null -w '%{http_code}' "$base/api/storage-io")" = 401 ]
api 'storage-io' | python -c 'import json,sys; x=json.load(sys.stdin); assert x["available"] and x["devices"] and x["device"] and len(x["points"])>=2; c=x["current"]; assert all(c[k]>=0 for k in ("read_bps","write_bps","read_iops","write_iops"))'
api 'storage-io?device=xc-not-present' | python -c 'import json,sys; x=json.load(sys.stdin); assert not x["available"] and x["current"] is None and x["device"]=="xc-not-present"'
api 'cache-capacity' | python -c 'import json,sys; x=json.load(sys.stdin); assert x["available"] and x["scope"]=="cache_filesystem" and x["used_bytes"]+x["free_bytes"]+x["reserved_bytes"]==x["total_bytes"]>0 and x["device"]'
api 'storage-capacity' | python -c 'import json,sys; x=json.load(sys.stdin); assert x["available"] and x["scope"]=="clickhouse_data_filesystem" and x["used_bytes"]+x["free_bytes"]==x["total_bytes"]>0'
api 'users?period=15m&group=subnet' | python -c 'import json,sys; assert json.load(sys.stdin)["items"][0]["user_key"]=="192.0.2.0/24"'
api 'services?period=15m' | python -c 'import json,sys; assert json.load(sys.stdin)[0]["service"]=="Steam"'
api 'service-series?period=15m' | python -c 'import json,sys; x=json.load(sys.stdin); assert sum(x["series"]["Steam"])==1500'
api 'services?period=15m' | python -c 'import json,sys; x=json.load(sys.stdin)[0]; assert x["unique_ips"]==1 and x["top_ips"]==["192.0.2.10"]'
api 'geography?period=15m' | python -c 'import json,sys; assert json.load(sys.stdin)[0]["country"]=="Unknown"'
api 'users/detail?period=15m&ip=192.0.2.10' | python -c 'import json,sys; assert len(json.load(sys.stdin)["items"])==2'
api 'users/sessions?period=15m&ip=192.0.2.10' | python -c 'import json,sys; assert json.load(sys.stdin)[0]["requests"]==2'
compose exec -T -e WS_USER="$DASHBOARD_USER" -e WS_PASS="$DASHBOARD_PASSWORD" backend python -u - <<'PY' > "$root/ws.out" 2>&1 &
import asyncio,base64,json,os
from websockets.legacy.client import connect
async def test():
    auth=base64.b64encode((os.environ['WS_USER']+':'+os.environ['WS_PASS']).encode()).decode()
    async with connect('ws://frontend:8080/api/live?status=HIT',origin='http://frontend:8080',extra_headers={'Authorization':'Basic '+auth}) as ws:
        assert json.loads(await asyncio.wait_for(ws.recv(),15))['type']=='ready'
        print('READY',flush=True)
        while True:
            data=json.loads(await asyncio.wait_for(ws.recv(),30))
            if data['type']=='events':
                assert any(x['bytes']==999 for x in data['items']);print('PASS');return
asyncio.run(test())
PY
ws_pid=$!
for _ in $(seq 1 30); do grep -q READY "$root/ws.out" && break; sleep 1; done
grep -q READY "$root/ws.out" || { cat "$root/ws.out"; exit 1; }
append HIT 999
wait "$ws_pid" || { cat "$root/ws.out"; exit 1; }

compose exec -T -e WS_USER="$DASHBOARD_USER" -e WS_PASS="$DASHBOARD_PASSWORD" backend python -u - <<'PY' > "$root/telemetry.out" 2>&1 &
import asyncio,base64,json,os
from websockets.legacy.client import connect
async def test():
    auth=base64.b64encode((os.environ['WS_USER']+':'+os.environ['WS_PASS']).encode()).decode()
    async with connect('ws://frontend:8080/api/telemetry',origin='http://frontend:8080',extra_headers={'Authorization':'Basic '+auth}) as ws:
        ready=json.loads(await asyncio.wait_for(ws.recv(),15))
        assert ready['type']=='ready'
        for key in ('network','resources','storage'):
            assert key in ready and ready[key]['available'] and ready[key]['points']
        sample=json.loads(await asyncio.wait_for(ws.recv(),5))
        assert sample['type']=='sample'
        for key in ('network','resources','storage'):
            assert 'point' in sample[key]
        print('PASS: shared telemetry WebSocket history and one-second samples.')
asyncio.run(test())
PY
telemetry_pid=$!
wait "$telemetry_pid" || { cat "$root/telemetry.out"; exit 1; }
bash -n scripts/verify-live.sh
bash -n scripts/verify-live.sh
bash -n scripts/upgrade-frontend.sh
COMPOSE_PROJECT_NAME="$project" bash scripts/upgrade-frontend.sh
wait_count 3
mv "$LANCACHE_LOG_DIR/access.log" "$LANCACHE_LOG_DIR/access.log.1"
append MISS 77; chmod 644 "$LANCACHE_LOG_DIR/access.log"
wait_count 4
compose restart collector
wait_count 4
sleep 3; wait_count 4
if [ -n "${XCACHE_BROWSER_MODULE:-}" ]; then
  node scripts/browser-smoke.mjs
fi
echo 'PASS: authentication, REST, WebSocket, rotation and restart.'

[ "$(curl -s -o /dev/null -w '%{http_code}' "$base/api/kpi")" = 401 ]
curl -fsS -u "$DASHBOARD_USER:$DASHBOARD_PASSWORD" "$base/" | grep -q 'id="root"'
api 'kpi?period=15m' | python -c 'import json,sys; x=json.load(sys.stdin); assert x["total_bytes"]==1500 and x["hit_bytes"]==1000 and x["miss_bytes"]==500'
api 'timeseries?period=15m' | python -c 'import json,sys; assert json.load(sys.stdin)["points"]'
api 'timeseries?period=1m' | python -c 'import json,sys; x=json.load(sys.stdin); assert x["bucket_seconds"]==1 and x["points"]'
api 'network' | python -c 'import json,sys; x=json.load(sys.stdin); assert x["available"] and x["interfaces"] and len(x["points"])>=2'
api 'resources' | python -c 'import json,sys; x=json.load(sys.stdin); c=x["current"]; assert x["available"] and c["logical_cpus"]>0 and c["ram_total_bytes"]>0 and 0<=c["cpu_pct"]<=100 and 0<=c["ram_pct"]<=100 and len(x["points"])>=2'
[ "$(curl -s -o /dev/null -w '%{http_code}' "$base/api/storage-io")" = 401 ]
api 'storage-io' | python -c 'import json,sys; x=json.load(sys.stdin); assert x["available"] and x["devices"] and x["device"] and len(x["points"])>=2; c=x["current"]; assert all(c[k]>=0 for k in ("read_bps","write_bps","read_iops","write_iops"))'
api 'storage-io?device=xc-not-present' | python -c 'import json,sys; x=json.load(sys.stdin); assert not x["available"] and x["current"] is None and x["device"]=="xc-not-present"'
api 'cache-capacity' | python -c 'import json,sys; x=json.load(sys.stdin); assert x["available"] and x["scope"]=="cache_filesystem" and x["used_bytes"]+x["free_bytes"]+x["reserved_bytes"]==x["total_bytes"]>0 and x["device"]'
api 'storage-capacity' | python -c 'import json,sys; x=json.load(sys.stdin); assert x["available"] and x["scope"]=="clickhouse_data_filesystem" and x["used_bytes"]+x["free_bytes"]==x["total_bytes"]>0'
api 'users?period=15m&group=subnet' | python -c 'import json,sys; assert json.load(sys.stdin)["items"][0]["user_key"]=="192.0.2.0/24"'
api 'services?period=15m' | python -c 'import json,sys; assert json.load(sys.stdin)[0]["service"]=="Steam"'
api 'service-series?period=15m' | python -c 'import json,sys; x=json.load(sys.stdin); assert sum(x["series"]["Steam"])==1500'
api 'services?period=15m' | python -c 'import json,sys; x=json.load(sys.stdin)[0]; assert x["unique_ips"]==1 and x["top_ips"]==["192.0.2.10"]'
api 'geography?period=15m' | python -c 'import json,sys; assert json.load(sys.stdin)[0]["country"]=="Unknown"'
api 'users/detail?period=15m&ip=192.0.2.10' | python -c 'import json,sys; assert len(json.load(sys.stdin)["items"])==2'
api 'users/sessions?period=15m&ip=192.0.2.10' | python -c 'import json,sys; assert json.load(sys.stdin)[0]["requests"]==2'
compose exec -T -e WS_USER="$DASHBOARD_USER" -e WS_PASS="$DASHBOARD_PASSWORD" backend python -u - <<'PY' > "$root/ws.out" 2>&1 &
import asyncio,base64,json,os
from websockets.legacy.client import connect
async def test():
    auth=base64.b64encode((os.environ['WS_USER']+':'+os.environ['WS_PASS']).encode()).decode()
    async with connect('ws://frontend:8080/api/live?status=HIT',origin='http://frontend:8080',extra_headers={'Authorization':'Basic '+auth}) as ws:
        assert json.loads(await asyncio.wait_for(ws.recv(),15))['type']=='ready'
        print('READY',flush=True)
        while True:
            data=json.loads(await asyncio.wait_for(ws.recv(),30))
            if data['type']=='events':
                assert any(x['bytes']==999 for x in data['items']);print('PASS');return
asyncio.run(test())
PY
ws_pid=$!
for _ in $(seq 1 30); do grep -q READY "$root/ws.out" && break; sleep 1; done
grep -q READY "$root/ws.out" || { cat "$root/ws.out"; exit 1; }
append HIT 999
wait "$ws_pid" || { cat "$root/ws.out"; exit 1; }

compose exec -T -e WS_USER="$DASHBOARD_USER" -e WS_PASS="$DASHBOARD_PASSWORD" backend python -u - <<'PY' > "$root/telemetry.out" 2>&1 &
import asyncio,base64,json,os
from websockets.legacy.client import connect
async def test():
    auth=base64.b64encode((os.environ['WS_USER']+':'+os.environ['WS_PASS']).encode()).decode()
    async with connect('ws://frontend:8080/api/telemetry',origin='http://frontend:8080',extra_headers={'Authorization':'Basic '+auth}) as ws:
        ready=json.loads(await asyncio.wait_for(ws.recv(),15))
        assert ready['type']=='ready'
        for key in ('network','resources','storage'):
            assert key in ready and ready[key]['available'] and ready[key]['points']
        sample=json.loads(await asyncio.wait_for(ws.recv(),5))
        assert sample['type']=='sample'
        for key in ('network','resources','storage'):
            assert 'point' in sample[key]
        print('PASS: shared telemetry WebSocket history and one-second samples.')
asyncio.run(test())
PY
telemetry_pid=$!
wait "$telemetry_pid" || { cat "$root/telemetry.out"; exit 1; }
bash -n scripts/upgrade-frontend.sh
COMPOSE_PROJECT_NAME="$project" bash scripts/upgrade-frontend.sh
wait_count 3
mv "$LANCACHE_LOG_DIR/access.log" "$LANCACHE_LOG_DIR/access.log.1"
append MISS 77; chmod 644 "$LANCACHE_LOG_DIR/access.log"
wait_count 4
compose restart collector
wait_count 4
sleep 3; wait_count 4
if [ -n "${XCACHE_BROWSER_MODULE:-}" ]; then
  node scripts/browser-smoke.mjs
fi
echo 'PASS: authentication, REST, WebSocket, rotation and restart.'
