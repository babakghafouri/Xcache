#!/bin/bash
# Stage the opt-in on the exact adaptive appliance. Does not restart Analytics.
set -Eeuo pipefail
test "$(id -u)" = 0 || { echo 'Run as root.' >&2; exit 1; }
[[ $# = 1 ]] || { echo 'Usage: prepare-operations.sh <exact-dashboard-origin>' >&2; exit 1; }
base=$(cd "$(dirname "$0")/.." && pwd)
[[ "$base" = /opt/xcache-analytics/analytics ]] || { echo 'Expected adaptive appliance checkout at /opt/xcache-analytics/analytics' >&2; exit 1; }
cd "$base"
unit=/etc/systemd/system/xcache-analytics.service
dropdir=/etc/systemd/system/xcache-analytics.service.d
dependency="$dropdir/80-ops-dependency.conf"
override="$dropdir/81-ops-compose.conf"
agent=/etc/systemd/system/xcache-ops.service
# Refuse to replace an unknown/custom service or previously enabled setup.
[[ "$(systemctl show xcache-analytics.service -p FragmentPath --value)" = "$unit" ]] &&
grep -Fxq 'WorkingDirectory=/opt/xcache-analytics/analytics' "$unit" &&
grep -Fxq 'ExecStart=/usr/bin/docker compose -f docker-compose.yml -f /etc/xcache/analytics.generated.json up -d --no-build --wait --wait-timeout 240' "$unit" &&
grep -Fxq 'ExecStop=/usr/bin/docker compose -f docker-compose.yml -f /etc/xcache/analytics.generated.json stop' "$unit" &&
[[ -z "$(systemctl show xcache-analytics.service -p DropInPaths --value)" ]] &&
[[ ! -e "$agent" && ! -e /usr/local/lib/xcache-ops/host_agent.py && ! -e "$dependency" && ! -e "$override" ]] ||
    { echo 'Existing/custom appliance controls; review manually, no changes made.' >&2; exit 1; }
[[ -f .env && ! -L .env && "$(stat -c '%u:%a' .env)" = 0:600 ]] ||
    { echo 'Expected existing root-owned .env mode 0600.' >&2; exit 1; }
if grep -Eq '^[[:space:]]*(export[[:space:]]+)?XCACHE_OPS_' .env; then
    echo 'Existing relay configuration; refusing overwrite.' >&2; exit 1
fi
install -d -o root -g root -m 0700 /var/lib/xcache-ops
backup=$(mktemp /var/lib/xcache-ops/.env.baseline.XXXXXX)
install -m 0600 .env "$backup"
success=false
cleanup(){
    status=$?
    if [[ "$success" != true ]]; then
        echo 'Preparation failed; restoring prior local config. Active Analytics was not restarted.' >&2
        install -m 0600 "$backup" .env.ops-restore && mv -f .env.ops-restore .env || {
            echo "Restore failed; recover .env from root-only backup in /var/lib/xcache-ops." >&2
            exit 1
        }
        systemctl disable --now xcache-ops.service >/dev/null 2>&1 || true
        rm -f "$dependency" "$override" "$agent" /usr/local/lib/xcache-ops/host_agent.py
        systemctl daemon-reload || true
    fi
    rm -f "$backup"
    return "$status"
}
trap cleanup EXIT
python3 appliance/configure-relay.py "$1"
bash appliance/install-host-agent.sh
compose=(docker compose -f docker-compose.yml -f /etc/xcache/analytics.generated.json -f docker-compose.operations.yml)
"${compose[@]}" config -q
"${compose[@]}" build
install -d -m 0755 "$dropdir"
cat > "$override" <<'UNIT'
[Service]
ExecStart=
ExecStart=/usr/bin/docker compose -f docker-compose.yml -f /etc/xcache/analytics.generated.json -f docker-compose.operations.yml up -d --no-build --wait --wait-timeout 240
ExecStop=
ExecStop=/usr/bin/docker compose -f docker-compose.yml -f /etc/xcache/analytics.generated.json -f docker-compose.operations.yml stop
UNIT
systemctl daemon-reload
systemd-analyze verify "$unit"
success=true
echo 'Operations staged. Existing Analytics containers were not restarted.'
echo 'After explicit maintenance approval, run: systemctl restart xcache-analytics.service'
echo 'The staged configuration also applies at the next boot. Verify the Settings → Appliance operations panel.'
