#!/bin/bash
set -Eeuo pipefail
# No automatic partitioning or formatting. Operator mounts the dedicated XFS cache data disk first.
[[ $EUID -eq 0 ]] || { echo 'Run as root.' >&2; exit 1; }
[[ $# -le 1 && ( $# -eq 0 || $1 == --analytics ) ]] || { echo 'Usage: install.sh [--analytics]' >&2; exit 1; }
source /etc/os-release
[[ $ID == ubuntu && $VERSION_ID == 26.04 ]] || { echo 'Validated base: Ubuntu 26.04.' >&2; exit 1; }
src=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
# The default bridge must never start without the bundled guard installer.
[[ -f "$src/sni-guard/install.sh" && -f "$src/sni-guard/xcache-sni-guard" ]] ||
  { echo 'Reviewed bridge guard source is required; no installation performed.' >&2; exit 1; }
mnt=/mnt/lancache
[[ $(findmnt -rn -o FSTYPE --mountpoint "$mnt") == xfs ]] || { echo 'Mount the approved XFS disk at /mnt/lancache first.' >&2; exit 1; }
dev=$(findmnt -rn -o SOURCE --mountpoint "$mnt")
[[ "$dev" != "$(findmnt -rn -o SOURCE /)" ]] || exit 1
uuid=$(blkid -s UUID -o value "$dev")
[[ -n "$uuid" ]] || exit 1
grep -Fq "$uuid" /etc/fstab || { echo 'Configure persistent mount by UUID first.' >&2; exit 1; }
[[ ! -e /opt/lancache && ! -e /usr/local/sbin/xcache-autotune && ! -e /usr/local/sbin/xcache-cache-profile && ! -e /etc/systemd/system/xcache-autotune.service && ! -e /etc/systemd/system/xcache-lancache.service ]] || { echo 'Existing install: refuse overwrite. Use a migration.' >&2; exit 1; }
# Ensure the selected repo is the actual checkout used by the analytics systemd service.
if [[ ${1:-} == --analytics ]]; then
  [[ "$src" == /opt/xcache-analytics/appliance ]] || { echo 'For Analytics clone this repository as /opt/xcache-analytics.' >&2; exit 1; }
  [[ ! -e /opt/xcache-analytics/analytics/.env && ! -e /usr/local/sbin/xcache-analytics-profile && ! -e /etc/systemd/system/xcache-analytics.service ]] || { echo 'Existing Analytics: refuse overwrite.' >&2; exit 1; }
  [[ ! -e /usr/local/sbin/xcache-dashboard-password && ! -L /usr/local/sbin/xcache-dashboard-password && ! -e /usr/local/sbin/xcache-initial-setup && ! -L /usr/local/sbin/xcache-initial-setup ]] || { echo 'Existing password/setup helper: refuse overwrite.' >&2; exit 1; }
fi
apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends docker.io docker-compose-v2 docker-buildx git curl ca-certificates sysstat ethtool xfsprogs
# Install only the nft tool if missing. Never enable or load the generic
# distribution nftables service, whose default rules may flush other tables.
if ! command -v nft >/dev/null 2>&1; then
  # Debian packages may call systemctl during install. Mask the generic
  # service before installation; do not touch an existing administrator unit.
  if [[ ! -e /etc/systemd/system/nftables.service && ! -L /etc/systemd/system/nftables.service ]] &&
     ! systemctl is-active --quiet nftables.service; then
    systemctl mask nftables.service
  else
    echo 'Existing nftables service configuration: review package deployment manually.' >&2
    exit 1
  fi
  DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends nftables
fi
command -v nft >/dev/null || { echo 'nft tool unavailable.' >&2; exit 1; }
install -d -m 755 /opt/lancache/hooks /etc/xcache
install -m 755 "$src/bin/xcache-autotune" "$src/bin/xcache-cache-profile" /usr/local/sbin/
install -m 644 "$src/systemd/xcache-autotune.service" "$src/systemd/xcache-lancache.service" /etc/systemd/system/
install -m 644 "$src/compose.yaml" /opt/lancache/compose.yaml
install -m 755 "$src/hooks/90_xcache_tuning.sh" /opt/lancache/hooks/
python3 - "$uuid" <<'PY'
import json,pathlib,sys
pathlib.Path('/opt/lancache/storage.json').write_text(json.dumps({'mount':'/mnt/lancache','uuid':sys.argv[1]},indent=2)+'\n')
PY
docker pull lancachenet/monolithic@sha256:d51b8de81f4476d91554f975f1d4816b33c1510283c800131b3a2dd9fe0e1529
systemctl daemon-reload
systemctl enable --now xcache-autotune.service
# Configure only the enrolled storage and create the exclusive default
# Compose bridge/container without opening any published port yet.
/usr/local/sbin/xcache-cache-profile
(cd /opt/lancache && docker compose create)
# The guard installer validates the reviewed exclusive bridge, installs its
# own nftables table/service, and refuses to start on an ambiguous scope.
bash "$src/sni-guard/install.sh" --install
systemctl is-active --quiet xcache-sni-guard.service
systemctl enable --now xcache-lancache.service
docker exec lancache nginx -t
if [[ ${1:-} == --analytics ]]; then
  install -m 755 "$src/bin/xcache-analytics-profile" /usr/local/sbin/
  install -o root -g root -m 755 "$src/console/xcache-dashboard-password" /usr/local/sbin/xcache-dashboard-password
  install -o root -g root -m 755 "$src/console/xcache-initial-setup" /usr/local/sbin/xcache-initial-setup
  install -m 644 "$src/systemd/xcache-analytics.service" /etc/systemd/system/
  mkdir -p /mnt/lancache/.xcache-metrics /opt/xcache-analytics/analytics/geoip
  cd /opt/xcache-analytics/analytics
  python3 - <<'PY'
import os,pathlib,secrets
p=pathlib.Path('.env')
values={'CLICKHOUSE_PASSWORD':secrets.token_urlsafe(32),'DASHBOARD_USER':'admin','DASHBOARD_PASSWORD':'xcache','DASHBOARD_SETUP_REQUIRED':'1','LANCACHE_LOG_DIR':'/mnt/lancache/logs','CACHE_CAPACITY_PATH':'/mnt/lancache/.xcache-metrics','DASHBOARD_BIND':'127.0.0.1','DASHBOARD_PORT':'8088'}
out=[]
for line in pathlib.Path('.env.example').read_text().splitlines():
 k=line.partition('=')[0]
 out.append(k+'='+values.pop(k) if k in values else line)
out.extend(k+'='+v for k,v in values.items())
fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
with os.fdopen(fd,'w') as f:
    f.write('\n'.join(out)+'\n');f.flush();os.fsync(f.fileno())
PY
  /usr/local/sbin/xcache-analytics-profile
  docker compose -f docker-compose.yml -f /etc/xcache/analytics.generated.json config -q
  docker compose -f docker-compose.yml -f /etc/xcache/analytics.generated.json build
  systemctl daemon-reload
  systemctl enable --now xcache-analytics.service
  echo "Dashboard is locked until local initial setup. Run sudo /usr/local/sbin/xcache-initial-setup on the administrator console; do not enable any management proxy yet."
fi
echo 'Appliance services installed; pilot before DNS cutover.'
