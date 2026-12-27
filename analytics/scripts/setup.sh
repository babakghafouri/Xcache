#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
if [ -e .env ]; then echo '.env already exists; refusing to overwrite.' >&2; exit 1; fi
command -v openssl >/dev/null
umask 077
cp .env.example .env
ch=$(openssl rand -hex 32)
web=$(openssl rand -hex 24)
sed -i "s/^CLICKHOUSE_PASSWORD=$/CLICKHOUSE_PASSWORD=$ch/;s/^DASHBOARD_PASSWORD=$/DASHBOARD_PASSWORD=$web/" .env
printf '%s\n' 'Created .env with random secrets. Edit LANCACHE_LOG_DIR and LOG_GID before deployment.'
