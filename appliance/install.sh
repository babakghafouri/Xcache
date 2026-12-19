#!/usr/bin/env bash
set -Eeuo pipefail
exec > >(tee -a /var/log/admin98-xcache-install.log) 2>&1
if [[ $EUID -ne 0 ]]; then echo "Must run as root"; exit 1; fi
if [[ -e /var/lib/admin98-xcache/installed ]]; then echo "Already provisioned"; exit 0; fi
. /etc/os-release
if [[ "$ID" != debian || "$VERSION_CODENAME" != trixie ]]; then
  echo "This appliance build targets Debian 13 (trixie); found $PRETTY_NAME"
  exit 1
fi
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y ca-certificates curl gnupg git jq xfsprogs lvm2 mdadm smartmontools nvme-cli ethtool sysstat htop vim rsync openssl whiptail less network-manager cockpit cockpit-storaged
# Debian installer may create the appliance operator without sudo membership.
# Enable sudo for normal interactive accounts so the local tty1 console can elevate.
apt-get install -y sudo
getent group sudo >/dev/null || groupadd sudo
while IFS=: read -r username _ uid _ _ home shell; do
  if [[ "$uid" -ge 1000 && "$uid" -lt 60000 && "$home" == /home/* && "$shell" != */nologin && "$shell" != */false ]]; then
    usermod -aG sudo "$username"
    echo "Granted sudo access to appliance operator: $username"
  fi
done < <(getent passwd)
apt-get install -y cockpit-networkmanager || true
install -d -m 0755 /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc
chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/debian trixie stable" > /etc/apt/sources.list.d/docker.list
apt-get update
apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
systemctl enable --now docker
systemctl enable --now cockpit.socket
systemctl enable --now NetworkManager || true
install -D -m 0644 /opt/admin98-xcache/sysctl/99-admin98-xcache.conf /etc/sysctl.d/99-admin98-xcache.conf
sysctl --system
install -d -m 0755 /opt/lancache/hooks /opt/lancache-manager /opt/xcache /var/lib/admin98-xcache
install -m 0755 /opt/admin98-xcache/admin98-xcache-console.sh /usr/local/sbin/admin98-xcache-console
install -m 0644 /opt/admin98-xcache/admin98-xcache-console.profile /etc/profile.d/admin98-xcache-console.sh
install -m 0644 /opt/admin98-xcache/docker-compose-lancache.yml /opt/lancache/docker-compose.yml
install -m 0644 /opt/admin98-xcache/docker-compose-xcc.yml /opt/lancache-manager/docker-compose.yml
install -m 0755 /opt/admin98-xcache/hooks/12_worker_tuning.sh /opt/lancache/hooks/12_worker_tuning.sh
chmod 0755 /opt/admin98-xcache/start-stack.sh
install -m 0644 /opt/admin98-xcache/admin98-xcache-stack.service /etc/systemd/system/admin98-xcache-stack.service
install -d -m 0755 /opt/xcache/analytics
cp -a /opt/admin98-xcache/analytics/. /opt/xcache/analytics/
mkdir -p /opt/lancache/cachedomains
if [[ ! -d /opt/lancache/cachedomains/.git ]]; then
  git clone --depth 1 https://github.com/babakghafouri/cache-domains.git /opt/lancache/cachedomains
fi
CH_PASSWORD="$(openssl rand -hex 32)"
DASHBOARD_PASSWORD="$(openssl rand -hex 24)"
XCC_DB_PASSWORD="$(openssl rand -hex 32)"
CACHE_BIND_IP="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src"){print $(i+1); exit}}')"
if [[ -z "$CACHE_BIND_IP" ]]; then CACHE_BIND_IP="$(hostname -I | awk '{print $1}')"; fi
if [[ -z "$CACHE_BIND_IP" ]]; then echo "No IPv4 address detected; configure networking and rerun install."; exit 1; fi
cat > /opt/lancache/.env <<EOF
CACHE_BIND_IP=$CACHE_BIND_IP
CACHE_ROOT=/mnt/lancache
CACHE_DISK_SIZE=6500g
CACHE_MAX_AGE=3560d
UPSTREAM_DNS=1.1.1.1 8.8.8.8
NGINX_WORKER_PROCESSES=auto
NOFETCH=true
CACHE_INDEX_SIZE=2000m
MIN_FREE_DISK=200g
EOF
chmod 0600 /opt/lancache/.env
cat > /opt/lancache-manager/.env <<EOF
XCC_BIND_IP=0.0.0.0
XCC_DB_PASSWORD=$XCC_DB_PASSWORD
EOF
chmod 0600 /opt/lancache-manager/.env
cat > /opt/xcache/analytics/.env <<EOF
CLICKHOUSE_PASSWORD=$CH_PASSWORD
DASHBOARD_USER=admin
DASHBOARD_PASSWORD=$DASHBOARD_PASSWORD
DASHBOARD_BIND=0.0.0.0
DASHBOARD_PORT=8088
LANCACHE_LOG_DIR=/mnt/lancache/logs
LOG_FILENAME=access.log
GEOIP_DIR=./geoip
LOG_GID=10001
CACHE_CAPACITY_PATH=/mnt/lancache/.xcache-metrics
BACKFILL_ROTATED=false
START_AT_END=false
BATCH_SIZE=2000
FLUSH_SECONDS=1
ROTATION_GRACE_SECONDS=60
SPOOL_MAX_ROWS=200000
STORE_QUERY_STRING=false
REPLAY_CURRENT_LOG=false
REPLAY_ROWS_PER_SECOND=1000
REPLAY_MIN_FREE_GB=20
ALERT_DISK_WARN_PCT=85
ALERT_DISK_CRITICAL_PCT=95
ALERT_QUEUE_WARN_PCT=80
ALERT_QUEUE_CRITICAL_PCT=95
ALERT_CPU_WARN_PCT=85
ALERT_CPU_CRITICAL_PCT=95
ALERT_RAM_WARN_PCT=85
ALERT_RAM_CRITICAL_PCT=95
ALERT_SWAP_WARN_PCT=85
ALERT_SWAP_CRITICAL_PCT=95
ALERT_RESOURCE_SUSTAINED_SECONDS=10
EOF
chmod 0600 /opt/xcache/analytics/.env
cat > /root/admin98-xcache-credentials.txt <<EOF
Admin98 XCache Appliance credentials
Generated: $(date -Is)
Host bind IP: $CACHE_BIND_IP
XCC manager: http://$CACHE_BIND_IP:8080
Analytics dashboard: http://$CACHE_BIND_IP:8088
Analytics username: admin
Analytics password: $DASHBOARD_PASSWORD
XCC embedded database password: $XCC_DB_PASSWORD
ClickHouse password: $CH_PASSWORD
Cockpit: https://$CACHE_BIND_IP:9090
Cockpit login: use the Debian system account created during installation.
EOF
chmod 0600 /root/admin98-xcache-credentials.txt
docker compose --project-directory /opt/lancache -f /opt/lancache/docker-compose.yml config -q
docker compose --project-directory /opt/lancache-manager --env-file /opt/lancache-manager/.env -f /opt/lancache-manager/docker-compose.yml config -q
docker compose --project-directory /opt/xcache/analytics --env-file /opt/xcache/analytics/.env -f /opt/xcache/analytics/docker-compose.yml config -q
systemctl daemon-reload
systemctl enable admin98-xcache-stack.service
touch /var/lib/admin98-xcache/installed
if mountpoint -q /mnt/lancache; then
  systemctl start admin98-xcache-stack.service
else
  echo "Provisioning complete. Cache volume is not mounted; services are safely held."
  echo "Mount an existing formatted cache partition with /opt/admin98-xcache/storage-setup.sh"
  echo "Then run: systemctl start admin98-xcache-stack.service"
fi
echo "Admin98 XCache first-boot provisioning completed."
