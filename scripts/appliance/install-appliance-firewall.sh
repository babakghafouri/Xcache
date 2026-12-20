#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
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
command -v python3 >/dev/null || { echo "python3 is required" >&2; exit 2; }
getent group www-data >/dev/null || { echo "www-data group is required (API UID/GID 33)" >&2; exit 2; }

install -d -m 0755 "$TARGET_DIR" "$CONFIG_DIR"
for utility in xcache-lan-firewall.py xcache-firstboot-network.py xcache-lan-validate.py xcache-storage-helper.py xcache-disk-inventory.py xcache-storage-agent.py; do
  install -m 0755 "$ROOT_DIR/scripts/appliance/$utility" "$TARGET_DIR/$utility"
done
install -m 0755 "$ROOT_DIR/scripts/appliance/verify-appliance.sh" /usr/local/sbin/xcache-verify-appliance

install -m 0644 "$ROOT_DIR/scripts/appliance/systemd/xcache-appliance-network-setup.service" "$UNIT_DIR/xcache-appliance-network-setup.service"
install -m 0644 "$ROOT_DIR/scripts/appliance/systemd/xcache-appliance-firewall.service" "$UNIT_DIR/xcache-appliance-firewall.service"
install -m 0644 "$ROOT_DIR/scripts/appliance/systemd/xcache-storage-agent.service" "$UNIT_DIR/xcache-storage-agent.service"
install -m 0644 "$ROOT_DIR/scripts/appliance/systemd/xcache-storage-agent.socket" "$UNIT_DIR/xcache-storage-agent.socket"

# Docker must not publish the management service until LAN protection and the
# restricted host storage socket are available.
install -d -m 0755 "$DOCKER_DROPIN_DIR"
cat > "$DOCKER_DROPIN_DIR/10-xcache-appliance.conf" <<'DROPIN'
[Unit]
Requires=xcache-appliance-firewall.service xcache-storage-agent.socket
After=xcache-appliance-firewall.service xcache-storage-agent.socket
DROPIN

systemctl daemon-reload
systemctl enable xcache-appliance-network-setup.service
systemctl enable xcache-appliance-firewall.service
systemctl enable xcache-storage-agent.socket
systemctl start xcache-appliance-network-setup.service

[[ -f "$CONFIG_FILE" ]] || { echo "LAN configuration was not created" >&2; exit 2; }
[[ "$(stat -c '%U' "$CONFIG_FILE")" == "root" ]] || { echo "LAN config must be owned by root" >&2; exit 2; }
[[ "$(stat -c '%a' "$CONFIG_FILE")" == "600" ]] || { echo "LAN config must have mode 0600" >&2; exit 2; }
[[ "$(grep -c '^XCACHE_LAN_ADDRESS=' "$CONFIG_FILE")" == "1" ]] || { echo "Expected exactly one XCACHE_LAN_ADDRESS" >&2; exit 2; }
[[ "$(grep -c '^XCACHE_LAN_CIDR=' "$CONFIG_FILE")" == "1" ]] || { echo "Expected exactly one XCACHE_LAN_CIDR" >&2; exit 2; }
grep -Eq '^XCACHE_LAN_ADDRESS=[0-9A-Fa-f:.]+$' "$CONFIG_FILE" || { echo "Invalid XCACHE_LAN_ADDRESS" >&2; exit 2; }
grep -Eq '^XCACHE_LAN_CIDR=[0-9A-Fa-f:.]+/[0-9]{1,3}$' "$CONFIG_FILE" || { echo "Invalid XCACHE_LAN_CIDR" >&2; exit 2; }
XCACHE_LAN_ADDRESS="$(sed -n 's/^XCACHE_LAN_ADDRESS=//p' "$CONFIG_FILE")"
XCACHE_LAN_CIDR="$(sed -n 's/^XCACHE_LAN_CIDR=//p' "$CONFIG_FILE")"
python3 "$TARGET_DIR/xcache-lan-validate.py" --address "$XCACHE_LAN_ADDRESS" --cidr "$XCACHE_LAN_CIDR"
python3 "$TARGET_DIR/xcache-lan-firewall.py" --address "$XCACHE_LAN_ADDRESS" --cidr "$XCACHE_LAN_CIDR" --port 8080

systemctl start xcache-appliance-firewall.service
systemctl start xcache-storage-agent.socket
echo "XCache LAN firewall and storage IPC socket are active for $XCACHE_LAN_ADDRESS ($XCACHE_LAN_CIDR)."
