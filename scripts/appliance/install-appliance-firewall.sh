#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
SOURCE_HELPER="$ROOT_DIR/scripts/appliance/xcache-lan-firewall.py"
SOURCE_UNIT="$ROOT_DIR/scripts/appliance/systemd/xcache-appliance-firewall.service"
TARGET_DIR="/usr/local/lib/xcache-appliance"
UNIT_DIR="/etc/systemd/system"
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
Firewall service installed but not enabled: LAN configuration is not present.
The first-boot setup must create /etc/xcache-appliance/network.env with:
  XCACHE_LAN_ADDRESS=<selected private LAN IP>
  XCACHE_LAN_CIDR=<selected LAN CIDR>
Do not use a public, wildcard, loopback, or link-local address.
NOTICE
  systemctl daemon-reload
  exit 0
fi

# The first-boot config is data, never shell code. Require root ownership and
# exact mode 0600 before reading its two simple key/value fields.
[[ "$(stat -c '%U' "$CONFIG_FILE")" == "root" ]] || { echo "LAN config must be owned by root" >&2; exit 2; }
CONFIG_MODE="$(stat -c '%a' "$CONFIG_FILE")"
[[ "$CONFIG_MODE" == "600" ]] || { echo "LAN config must have mode 0600" >&2; exit 2; }
grep -Eq '^XCACHE_LAN_ADDRESS=[0-9A-Fa-f:.]+
systemctl daemon-reload
systemctl enable xcache-appliance-firewall.service
systemctl start xcache-appliance-firewall.service
 "$CONFIG_FILE" || { echo "Invalid or missing XCACHE_LAN_ADDRESS" >&2; exit 2; }
grep -Eq '^XCACHE_LAN_CIDR=[0-9A-Fa-f:.]+/[0-9]{1,3}
systemctl daemon-reload
systemctl enable xcache-appliance-firewall.service
systemctl start xcache-appliance-firewall.service
 "$CONFIG_FILE" || { echo "Invalid or missing XCACHE_LAN_CIDR" >&2; exit 2; }
XCACHE_LAN_ADDRESS="$(sed -n 's/^XCACHE_LAN_ADDRESS=//p' "$CONFIG_FILE" | tail -n 1)"
XCACHE_LAN_CIDR="$(sed -n 's/^XCACHE_LAN_CIDR=//p' "$CONFIG_FILE" | tail -n 1)"
python3 "$TARGET_DIR/xcache-lan-firewall.py" --address "$XCACHE_LAN_ADDRESS" --cidr "$XCACHE_LAN_CIDR" --port 8080

systemctl daemon-reload
systemctl enable xcache-appliance-firewall.service
systemctl start xcache-appliance-firewall.service
