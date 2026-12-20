#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
# Post-OS-install provisioning only. Never partitions, formats, wipes, or mounts disks.
ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
CONFIG_DIR=/etc/xcache-appliance
NETWORK_ENV="$CONFIG_DIR/network.env"
LAN_ENV="$CONFIG_DIR/lancache.env"
KERNEL_SYSCTL=/etc/sysctl.d/90-xcache-appliance.conf
MODULES_FILE=/etc/modules-load.d/xcache-appliance.conf
LOG_PREFIX="[xcache-postinstall]"
log(){ printf '%s %s\n' "$LOG_PREFIX" "$*"; }
die(){ log "ERROR: $*"; exit 1; }
[[ $EUID -eq 0 ]] || die "must run as root"
[[ -f "$NETWORK_ENV" ]] || die "LAN config missing: $NETWORK_ENV"
[[ -f "$ROOT_DIR/docker-compose.yml" ]] || die "XCache docker-compose.yml missing"
. "$NETWORK_ENV"
[[ -n "${XCACHE_LAN_ADDRESS:-}" && -n "${XCACHE_LAN_CIDR:-}" ]] || die "LAN address/CIDR missing"
python3 "$ROOT_DIR/scripts/appliance/xcache-lan-validate.py" --address "$XCACHE_LAN_ADDRESS" --cidr "$XCACHE_LAN_CIDR"

configure_kernel(){
  install -d -m 0755 /etc/sysctl.d /etc/modules-load.d
  cat > "$MODULES_FILE" <<'MODULES'
overlay
br_netfilter
nf_conntrack
MODULES
  chmod 0644 "$MODULES_FILE"
  for module in overlay br_netfilter nf_conntrack; do
    modprobe "$module" 2>/dev/null || log "Kernel module $module unavailable now; it will be retried on boot."
  done
  cat > "$KERNEL_SYSCTL" <<'SYSCTL'
# XCache host networking and file-descriptor tuning.
# Conservative values; no CPU, disk scheduler, or storage topology is changed.
fs.file-max = 2097152
vm.swappiness = 10
net.core.somaxconn = 4096
net.core.netdev_max_backlog = 16384
net.core.rmem_default = 262144
net.core.wmem_default = 262144
net.core.rmem_max = 134217728
net.core.wmem_max = 134217728
net.ipv4.tcp_rmem = 4096 87380 67108864
net.ipv4.tcp_wmem = 4096 65536 67108864
net.ipv4.tcp_mtu_probing = 1
net.ipv4.ip_local_port_range = 10240 65535
SYSCTL
  if [[ -r /proc/sys/net/bridge/bridge-nf-call-iptables ]]; then
    printf '%s\n' 'net.bridge.bridge-nf-call-iptables = 1' 'net.bridge.bridge-nf-call-ip6tables = 1' >> "$KERNEL_SYSCTL"
  fi
  if [[ -r /proc/sys/net/ipv4/tcp_available_congestion_control ]] && grep -qw bbr /proc/sys/net/ipv4/tcp_available_congestion_control; then
    printf '%s\n' 'net.core.default_qdisc = fq' 'net.ipv4.tcp_congestion_control = bbr' >> "$KERNEL_SYSCTL"
    log "BBR congestion control is supported and will be enabled."
  else
    log "BBR is not available in the running kernel; retaining the kernel default."
  fi
  chmod 0644 "$KERNEL_SYSCTL"
  sysctl --system
  systemctl enable systemd-modules-load.service >/dev/null 2>&1 || true
  log "Kernel modules and sysctl tuning configured."
}
write_lancache_compose(){
  local timezone total_gb cache_gb
  timezone="$(timedatectl show -p Timezone --value 2>/dev/null || true)"
  [[ -n "$timezone" ]] || timezone=Etc/UTC
  cat > "$ROOT_DIR/docker-compose.lancache.yml" <<'COMPOSE'
services:
  lancache-dns:
    image: lancachenet/lancache-dns:latest
    container_name: xcache-lancache-dns
    restart: unless-stopped
    env_file:
      - /etc/xcache-appliance/lancache.env
    ports:
      - "${DNS_BIND_IP}:53:53/udp"
      - "${DNS_BIND_IP}:53:53/tcp"
  lancache:
    image: lancachenet/monolithic:latest
    container_name: xcache-lancache
    restart: unless-stopped
    env_file:
      - /etc/xcache-appliance/lancache.env
    ports:
      - "${LANCACHE_IP}:80:80/tcp"
      - "${LANCACHE_IP}:443:443/tcp"
    volumes:
      - "${CACHE_ROOT}/cache:/data/cache"
      - "${CACHE_ROOT}/logs:/data/logs"
COMPOSE
  chmod 0644 "$ROOT_DIR/docker-compose.lancache.yml"
  install -d -o root -g root -m 0755 /mnt/lancache/cache /mnt/lancache/logs
  total_gb=100
  if mountpoint -q /mnt/lancache || mountpoint -q /mnt/lancache/cache; then
    total_gb="$(df -BG --output=size /mnt/lancache/cache | awk 'NR==2 {gsub(/G/,""); print $1}')"
    [[ "$total_gb" =~ ^[0-9]+$ ]] || die "cannot determine cache volume capacity"
    cache_gb=$(( total_gb - 10 ))
    (( cache_gb > 0 )) || die "cache volume must have more than 10 GiB capacity"
  else
    cache_gb=100
  fi
  cat > "$LAN_ENV" <<ENV
USE_GENERIC_CACHE=true
LANCACHE_IP=$XCACHE_LAN_ADDRESS
DNS_BIND_IP=$XCACHE_LAN_ADDRESS
UPSTREAM_DNS=1.1.1.1 8.8.8.8
CACHE_ROOT=/mnt/lancache
CACHE_DISK_SIZE=${cache_gb}g
MIN_FREE_DISK=10g
CACHE_INDEX_SIZE=500m
CACHE_MAX_AGE=3650d
TZ=$timezone
ENV
  chmod 0600 "$LAN_ENV"
  log "LANCache Compose and environment generated for $XCACHE_LAN_ADDRESS."
}
pull_and_deploy(){
  cd "$ROOT_DIR"
  docker compose -f "$ROOT_DIR/docker-compose.yml" config --quiet
  docker compose -f "$ROOT_DIR/docker-compose.yml" pull
  docker compose --env-file "$LAN_ENV" -f "$ROOT_DIR/docker-compose.lancache.yml" config --quiet
  docker compose --env-file "$LAN_ENV" -f "$ROOT_DIR/docker-compose.lancache.yml" pull
  bash "$ROOT_DIR/scripts/appliance/start-appliance.sh" "$XCACHE_LAN_ADDRESS" "$XCACHE_LAN_CIDR"
  if mountpoint -q /mnt/lancache || mountpoint -q /mnt/lancache/cache; then
    docker compose --env-file "$LAN_ENV" -f "$ROOT_DIR/docker-compose.lancache.yml" up -d
    log "LANCache DNS and Monolithic services started on the private LAN address."
  else
    log "Independent cache storage is not mounted. LANCache images were pulled, but cache/DNS containers are intentionally not started to protect the OS disk."
  fi
}
configure_kernel
write_lancache_compose
pull_and_deploy
log "Post-install XCache + LANCache provisioning finished."
