#!/usr/bin/env bash
set -Eeuo pipefail

# Read-only post-install acceptance probe. It does not format, mount, unmount,
# restart, or otherwise mutate disks or services.
CONFIG=/etc/xcache-appliance/network.env
SOCKET=/run/xcache-appliance/storage.sock
PORT=8080
FAIL=0

pass() { printf '[PASS] %s\n' "$*"; }
warn() { printf '[WARN] %s\n' "$*"; }
fail() { printf '[FAIL] %s\n' "$*"; FAIL=$((FAIL + 1)); }

if [[ $EUID -ne 0 ]]; then
  echo "Run as root: sudo bash scripts/appliance/verify-appliance.sh" >&2
  exit 2
fi

echo "===== XCACHE APPLIANCE POST-INSTALL ACCEPTANCE ====="

for cmd in systemctl docker nft ip ss curl python3 findmnt lsblk; do
  command -v "$cmd" >/dev/null 2>&1 && pass "tool: $cmd" || fail "missing tool: $cmd"
done

if [[ -f "$CONFIG" ]]; then
  [[ "$(stat -c '%U:%a' "$CONFIG")" == "root:600" ]] && pass "LAN config is root:0600" || fail "LAN config ownership/mode must be root:0600"
  LAN_IP="$(sed -n 's/^XCACHE_LAN_ADDRESS=//p' "$CONFIG")"
  LAN_CIDR="$(sed -n 's/^XCACHE_LAN_CIDR=//p' "$CONFIG")"
  if [[ -n "$LAN_IP" && -n "$LAN_CIDR" ]]; then
    python3 /usr/local/lib/xcache-appliance/xcache-lan-validate.py --address "$LAN_IP" --cidr "$LAN_CIDR" >/dev/null 2>&1 \
      && pass "configured LAN address belongs to private LAN CIDR" || fail "invalid LAN address/CIDR"
  else
    fail "LAN address/CIDR missing"
  fi
else
  fail "missing $CONFIG"
  LAN_IP=""
fi

for unit in xcache-appliance-network-setup.service xcache-appliance-firewall.service xcache-storage-agent.socket docker.service; do
  systemctl is-active --quiet "$unit" && pass "systemd active: $unit" || fail "systemd inactive: $unit"
done

if [[ -S "$SOCKET" ]]; then
  [[ "$(stat -c '%U:%G:%a' "$SOCKET")" == "root:www-data:660" ]] && pass "storage IPC socket permissions" || fail "storage IPC socket must be root:www-data:0660"
else
  fail "storage IPC socket missing"
fi

if nft list table inet xcache_appliance >/dev/null 2>&1; then
  pass "XCache nftables table exists"
else
  fail "XCache nftables table missing"
fi

if docker info >/dev/null 2>&1; then
  pass "Docker daemon responds"
  mapfile -t containers < <(docker ps -q)
  if (("${#containers[@]}" > 0)); then
    unhealthy="$(docker ps --filter health=unhealthy --format '{{.Names}}')"
    [[ -z "$unhealthy" ]] && pass "no running container reports unhealthy" || fail "unhealthy containers: $unhealthy"
    restarting="$(docker ps --filter status=restarting --format '{{.Names}}')"
    [[ -z "$restarting" ]] && pass "no container is restarting" || fail "restarting containers: $restarting"
  else
    fail "no running containers"
  fi
else
  fail "Docker daemon unavailable"
fi

if [[ -n "$LAN_IP" ]]; then
  if ss -H -ltn "( sport = :$PORT )" | grep -F "$LAN_IP:$PORT" >/dev/null; then
    pass "management port listens on configured LAN address"
  else
    fail "management port is not bound to configured LAN address ($LAN_IP:$PORT)"
  fi
  code="$(curl --silent --show-error --max-time 5 -o /dev/null -w '%{http_code}' "http://$LAN_IP:$PORT/api/appliance/storage/disks" 2>/dev/null || true)"
  case "$code" in
    200|302|401|403) pass "management API responds (HTTP $code; auth may be required)" ;;
    *) fail "management API unexpected response: HTTP ${code:-no response}" ;;
  esac
fi

echo
echo "===== STORAGE DISCOVERY (READ ONLY) ====="
if [[ -x /usr/local/lib/xcache-appliance/xcache-disk-inventory.py ]]; then
  /usr/local/lib/xcache-appliance/xcache-disk-inventory.py >/dev/null \
    && pass "host disk inventory executes" || fail "host disk inventory failed"
else
  fail "host disk inventory utility missing"
fi

echo
if (( FAIL == 0 )); then
  echo "ACCEPTANCE PROBE PASSED. This is a host smoke test, not a substitute for clean-install, reboot, network-isolation, or real disk lifecycle testing."
else
  echo "ACCEPTANCE PROBE FAILED: $FAIL check(s)."
  exit 1
fi
