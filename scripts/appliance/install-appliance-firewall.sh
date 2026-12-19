#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
SOURCE_HELPER="$ROOT_DIR/scripts/appliance/xcache-lan-firewall.py"
SOURCE_UNIT="$ROOT_DIR/scripts/appliance/systemd/xcache-appliance-firewall.service"
TARGET_DIR="/usr/local/lib/xcache-appliance"
UNIT_DIR="/etc/systemd/system"
DOCKER_DROPIN_DIR="$UNIT_DIR/docker.service.d"
CONFIG_DIR="/etc/xcache-appliance"
CONFIG_FILE="$CONFIG_DIR/network.env"

if [[ $EUID -ne 0 ]]; then
  echo "Run as root: sudo bash scripts/appliance/install-appliance-firewall.sh" >&2
  exit 2
fi
command -v systemctl >/dev/null || { echo "systemd is required" >&2; exit 2; }
command -v nft >/dev/null || { echo "nftables is required" >&2; exit 2; }
command -v ip >/dev/null || { echo "iproute2 is required" >&2; exit 2; }

install -d -m 0755 "$TARGET_DIR" "$CONFIG_DIR"
install -m 0755 "$SOURCE_HELPER" "$TARGET_DIR/xcache-lan-firewall.py"
install -m 0644 "$SOURCE_UNIT" "$UNIT_DIR/xcache-appliance-firewall.service"

if [[ ! -f "$CONFIG_FILE" ]]; then
  cat >&2 <<'NOTICE'
Firewall service staged but not enabled: LAN configuration is not present.
The first-boot setup must create /etc/xcache-appliance/network.env with:
  XCACHE_LAN_ADDRESS=<selected private LAN IP>
  XCACHE_LAN_CIDR=<selected LAN CIDR>
The file must be owned by root with mode 0600.
NOTICE
  systemctl daemon-reload
  exit 0
fi

# Treat first-boot configuration as data, never as executable shell code.
[[ "$(stat -c '%U' "$CONFIG_FILE")" == "root" ]] || { echo "LAN config must be owned by root" >&2; exit 2; }
[[ "$(stat -c '%a' "$CONFIG_FILE")" == "600" ]] || { echo "LAN config must have mode 0600" >&2; exit 2; }
[[ "$(grep -c '^XCACHE_LAN_ADDRESS=' "$CONFIG_FILE")" == "1" ]] || { echo "Expected exactly one XCACHE_LAN_ADDRESS" >&2; exit 2; }
[[ "$(grep -c '^XCACHE_LAN_CIDR=' "$CONFIG_FILE")" == "1" ]] || { echo "Expected exactly one XCACHE_LAN_CIDR" >&2; exit 2; }
grep -Eq '^XCACHE_LAN_ADDRESS=[0-9A-Fa-f:.]+$' "$CONFIG_FILE" || { echo "Invalid XCACHE_LAN_ADDRESS" >&2; exit 2; }
grep -Eq '^XCACHE_LAN_CIDR=[0-9A-Fa-f:.]+/[0-9]{1,3}$' "$CONFIG_FILE" || { echo "Invalid XCACHE_LAN_CIDR" >&2; exit 2; }
XCACHE_LAN_ADDRESS="$(sed -n 's/^XCACHE_LAN_ADDRESS=//p' "$CONFIG_FILE")"
XCACHE_LAN_CIDR="$(sed -n 's/^XCACHE_LAN_CIDR=//p' "$CONFIG_FILE")"
python3 "$TARGET_DIR/xcache-lan-firewall.py" --address "$XCACHE_LAN_ADDRESS" --cidr "$XCACHE_LAN_CIDR" --port 8080

# On the dedicated appliance, Docker must not start before the LAN firewall.
install -d -m 0755 "$DOCKER_DROPIN_DIR"
cat > "$DOCKER_DROPIN_DIR/10-xcache-firewall.conf" <<'DROPIN'
[Unit]
Requires=xcache-appliance-firewall.service
After=xcache-appliance-firewall.service
DROPIN

systemctl daemon-reload
systemctl enable xcache-appliance-firewall.service
systemctl start xcache-appliance-firewall.service
