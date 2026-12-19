#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
VALIDATOR="$ROOT_DIR/scripts/appliance/xcache-lan-validate.py"
COMPOSE_FILE="$ROOT_DIR/docker-compose.yml"

if [[ $# -ne 2 ]]; then
  echo "Usage: $0 <LAN-IP> <LAN-CIDR>" >&2
  echo "Example: $0 192.168.10.5 192.168.10.0/24" >&2
  exit 2
fi

LAN_IP="$1"
LAN_CIDR="$2"

command -v python3 >/dev/null || { echo "python3 is required" >&2; exit 2; }
command -v docker >/dev/null || { echo "Docker is required" >&2; exit 2; }
docker compose version >/dev/null 2>&1 || { echo "Docker Compose v2 is required" >&2; exit 2; }
[[ -f "$COMPOSE_FILE" ]] || { echo "Compose file not found: $COMPOSE_FILE" >&2; exit 2; }

# Fail closed: never start the appliance if the LAN address is absent or invalid.
python3 "$VALIDATOR" --address "$LAN_IP" --cidr "$LAN_CIDR"

export XCACHE_BIND_ADDRESS="$LAN_IP"\nexport XCACHE_STORAGE_SOCKET="/run/xcache-appliance/storage.sock"\nexport XCACHE_STORAGE_GID="33"
cd "$ROOT_DIR"
docker compose -f "$COMPOSE_FILE" config --quiet
exec docker compose -f "$COMPOSE_FILE" up -d
