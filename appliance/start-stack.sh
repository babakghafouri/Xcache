#!/usr/bin/env bash
set -Eeuo pipefail
if [[ $EUID -ne 0 ]]; then echo "Run as root" >&2; exit 1; fi
if ! mountpoint -q /mnt/lancache; then
  echo "Cache disk is not mounted at /mnt/lancache; services were not started."
  exit 0
fi
mkdir -p /mnt/lancache/cache /mnt/lancache/logs /mnt/lancache/.xcache-metrics
docker compose --project-directory /opt/lancache -f /opt/lancache/docker-compose.yml up -d
docker compose --project-directory /opt/lancache-manager -f /opt/lancache-manager/docker-compose.yml up -d
docker compose --project-directory /opt/xcache/analytics -f /opt/xcache/analytics/docker-compose.yml up -d --build
