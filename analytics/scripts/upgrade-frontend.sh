#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

mode="${1:-}"
case "$mode" in
  ""|--check) ;;
  *) echo "Usage: bash scripts/upgrade-frontend.sh [--check]" >&2; exit 2 ;;
esac

for command in docker curl python3; do
  command -v "$command" >/dev/null 2>&1 || { echo "Missing required command: $command" >&2; exit 1; }
done

get_env() {
  local key="$1" value
  value="${!key:-}"
  if [[ -n "$value" ]]; then printf '%s' "$value"; return; fi
  if [[ -f .env ]]; then sed -n "s/^$key=//p" .env | head -n 1; fi
}

docker compose config --quiet

host="$(get_env DASHBOARD_BIND)"
port="$(get_env DASHBOARD_PORT)"
user="$(get_env DASHBOARD_USER)"
pass="$(get_env DASHBOARD_PASSWORD)"
host="${host:-127.0.0.1}"
port="${port:-8088}"
if [[ "$host" == "0.0.0.0" || "$host" == "::" ]]; then host="127.0.0.1"; fi
[[ -n "$user" && -n "$pass" ]] || { echo "DASHBOARD_USER and DASHBOARD_PASSWORD must be set in .env or environment." >&2; exit 1; }
[[ "$user" =~ ^[a-zA-Z0-9_.-]+$ && "$pass" =~ ^[a-zA-Z0-9_.-]+$ ]] || { echo "Dashboard credentials must be single netrc tokens (letters, digits, dot, underscore or dash)." >&2; exit 1; }

if [[ "$host" == *:* ]]; then authority="[$host]:$port"; else authority="$host:$port"; fi
base="http://$authority"

protected_ids() {
  local service id
  for service in clickhouse collector backend; do
    id="$(docker compose ps -q "$service")"
    [[ -n "$id" ]] || { echo "Required service has no container: $service" >&2; return 1; }
    printf '%s=%s\n' "$service" "$id"
  done
}

assert_protected_healthy() {
  local service id state health
  for service in clickhouse collector backend; do
    id="$(docker compose ps -q "$service")"
    [[ -n "$id" ]] || { echo "Required service is missing: $service" >&2; return 1; }
    state="$(docker inspect -f '{{.State.Status}}' "$id")"
    health="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$id")"
    if [[ "$state" != "running" || "$health" != "healthy" ]]; then
      echo "$service must be running and healthy before a frontend-only update (state=$state, health=$health)." >&2
      return 1
    fi
  done
}

umask 077
auth="$(mktemp)"
trap 'rm -f "$auth"' EXIT
printf 'machine %s login %s password %s\n' "$host" "$user" "$pass" > "$auth"

verify_frontend() {
  local ready=0 status endpoint
  for _ in $(seq 1 30); do
    if curl -fsS --max-time 2 "$base/health" >/dev/null 2>&1; then ready=1; break; fi
    sleep 1
  done
  [[ "$ready" == "1" ]] || { echo "Frontend health endpoint did not become ready: $base/health" >&2; docker compose logs --tail=40 frontend >&2 || true; return 1; }
  status="$(curl -sS --max-time 10 -o /dev/null -w '%{http_code}' "$base/api/kpi")"
  [[ "$status" == "401" ]] || { echo "Expected unauthenticated API request to return 401; received $status." >&2; return 1; }
  curl -fsS --max-time 15 --netrc-file "$auth" "$base/" | grep -q 'id="root"'
  # Verify the full dashboard API contract, not just container health.
  # In particular, prevent a frontend-only upgrade into a mixed-version 404 state.
  local body
  body="$(mktemp)"
  for endpoint in network resources storage-io collector alerts settings/alerts 'alerts/history?limit=100' 'cdns?period=15m'; do
    if ! status="$(curl -sS --max-time 30 --netrc-file "$auth" -o "$body" -w '%{http_code}' "$base/api/$endpoint")"; then
      rm -f "$body"
      echo "API transport failure: $endpoint" >&2
      return 1
    fi
    if [[ "$status" != "200" ]]; then
      rm -f "$body"
      echo "API $endpoint returned HTTP $status; aborting frontend-only update." >&2
      if [[ "$status" == "404" ]]; then
        echo "Check the running backend revision and proxy route; deploy a matched backend/frontend release on a test clone." >&2
      fi
      return 1
    fi
    if ! python3 - "$endpoint" "$body" <<'PY'
import json
import sys
endpoint, path = sys.argv[1:]
with open(path, encoding="utf-8") as response:
    payload = json.load(response)
required = {
    "collector": {"available"},
    "alerts": {"status", "alerts"},
    "settings/alerts": {"thresholds", "source"},
    "alerts/history?limit=100": {"items"},
}
if endpoint == "cdns?period=15m":
    if not isinstance(payload, list):
        sys.exit("Unexpected CDN response shape")
elif not isinstance(payload, dict) or not required.get(endpoint, set()).issubset(payload):
    sys.exit("Unexpected API response shape")
if endpoint == "alerts/history?limit=100" and not isinstance(payload["items"], list):
    sys.exit("Unexpected alert history response shape")
PY
    then
      rm -f "$body"
      echo "API contract failure: $endpoint" >&2
      return 1
    fi
    printf 'PASS API %s\n' "$endpoint"
  done
  rm -f "$body"
}

assert_protected_healthy
before="$(protected_ids)"
verify_frontend

if [[ "$mode" == "--check" ]]; then
  after="$(protected_ids)"
  [[ "$before" == "$after" ]] || { echo "A protected container changed during check-only verification." >&2; exit 1; }
  echo "PASS: check-only verification complete; no containers were rebuilt or recreated."
  exit 0
fi

echo "Building only the frontend image..."
docker compose build frontend
echo "Recreating only the frontend service..."
docker compose up -d --no-deps frontend
verify_frontend
assert_protected_healthy
after="$(protected_ids)"
[[ "$before" == "$after" ]] || { echo "A protected ClickHouse, Collector or Backend container changed unexpectedly; inspect Compose state." >&2; exit 1; }

echo "PASS: frontend updated; ClickHouse, Collector and Backend container IDs and health are unchanged."
echo "LANCache is not part of this Compose project and was not targeted."
