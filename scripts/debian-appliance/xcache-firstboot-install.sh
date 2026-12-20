#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
LOG_DIR=/var/log/xcache
STATE_DIR=/var/lib/xcache-appliance
STATE_FILE="$STATE_DIR/firstboot.state"
INSTALL_ROOT=/opt/xcache
REPO=babakghafouri/Xcache
GIT_REF="${XCACHE_GIT_REF:-feature/xcache-debian-appliance}"
CODENAME=trixie
mkdir -p "$LOG_DIR" "$STATE_DIR"
exec > >(tee -a "$LOG_DIR/firstboot.log") 2>&1
exec 9>/run/lock/xcache-firstboot.lock
flock -n 9 || exit 0
log(){ printf '[%s] %s\n' "$(date -Is)" "$*"; }
fail(){ log "ERROR: $*"; exit 1; }
done_step(){ grep -Fxq "$1" "$STATE_FILE" 2>/dev/null; }
mark_step(){ done_step "$1" || printf '%s\n' "$1" >> "$STATE_FILE"; }
run_step(){ local n="$1"; shift; if done_step "$n"; then log "Already completed: $n"; return; fi; log "Starting: $n"; "$@"; mark_step "$n"; log "Completed: $n"; }
[[ $EUID -eq 0 ]] || fail "must run as root"
. /etc/os-release
[[ "$ID" == debian && "$VERSION_CODENAME" == "$CODENAME" ]] || fail "requires Debian 13 Trixie"
[[ "$(dpkg --print-architecture)" == amd64 ]] || fail "only amd64 supported"
[[ -f /etc/xcache-appliance/firstboot.env ]] || fail "configuration missing"
. /etc/xcache-appliance/firstboot.env
install_base(){ export DEBIAN_FRONTEND=noninteractive; apt-get update; apt-get install -y --no-install-recommends ca-certificates curl gnupg nftables python3 util-linux iproute2 psmisc xz-utils; }
install_docker(){
 install -m 0755 -d /etc/apt/keyrings
 curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc
 chmod a+r /etc/apt/keyrings/docker.asc
 printf 'deb [arch=amd64 signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/debian %s stable\n' "$CODENAME" > /etc/apt/sources.list.d/docker.list
 apt-get update
 DEBIAN_FRONTEND=noninteractive apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
 systemctl enable --now containerd.service
  systemctl stop docker.service || true
 docker compose version
}
fetch_source(){
 local sha archive tmp
 sha="$(curl -fsSL "https://api.github.com/repos/$REPO/commits?sha=$GIT_REF&per_page=1" | python3 -c 'import json,sys; print(json.load(sys.stdin)[0]["sha"])')"
 [[ "$sha" =~ ^[0-9a-f]{40}$ ]] || fail "unable to resolve immutable XCache commit"
 archive="$(mktemp)"; tmp="$(mktemp -d)"
 curl -fL "https://api.github.com/repos/$REPO/tarball/$sha" -o "$archive"
 tar -xzf "$archive" -C "$tmp" --strip-components=1
 rm -f "$archive"; install -d "$INSTALL_ROOT"; cp -a "$tmp"/. "$INSTALL_ROOT"/; rm -rf "$tmp"
 printf 'XCACHE_COMMIT=%s\nXCACHE_GIT_REF=%s\n' "$sha" "$GIT_REF" > /etc/xcache-appliance/version.env
 chmod 0644 /etc/xcache-appliance/version.env
}
prepare_paths(){
 # Empty placeholders only; never format or initialize a cache disk.
 install -d -o root -g root -m 0755 /mnt/lancache/logs /mnt/lancache/cache
 install -d -o 33 -g 33 -m 0755 "$INSTALL_ROOT/data"
 touch "$INSTALL_ROOT/data/.xcache-appliance-managed"
}
install_firewall(){ bash "$INSTALL_ROOT/scripts/appliance/install-appliance-firewall.sh"; }
deploy(){
 systemctl enable --now docker.service
 bash "$INSTALL_ROOT/scripts/debian-appliance/xcache-postinstall-stack.sh"
}
health(){
 systemctl is-active --quiet docker.service
 docker compose -f "$INSTALL_ROOT/docker-compose.yml" ps
 docker image inspect lancachenet/lancache-dns:latest >/dev/null
 docker image inspect lancachenet/monolithic:latest >/dev/null
 if mountpoint -q /mnt/lancache || mountpoint -q /mnt/lancache/cache; then
   [[ "$(docker inspect -f '{{.State.Running}}' xcache-lancache 2>/dev/null)" == "true" ]]
   [[ "$(docker inspect -f '{{.State.Running}}' xcache-lancache-dns 2>/dev/null)" == "true" ]]
 fi
 test -s /etc/sysctl.d/90-xcache-appliance.conf
 systemctl is-active --quiet xcache-appliance-firewall.service
 systemctl is-active --quiet xcache-storage-agent.socket
 . /etc/xcache-appliance/network.env
 curl --retry 20 --retry-delay 3 --retry-connrefused -fsS "http://$XCACHE_LAN_ADDRESS:8080/" >/dev/null
}
run_step base-packages install_base
run_step docker-engine install_docker
run_step xcache-source fetch_source
run_step mountpoint-preparation prepare_paths
run_step lan-firewall install_firewall
run_step container-deployment deploy
run_step service-health health
log "XCache first-boot provisioning completed."
touch "$STATE_DIR/complete"
systemctl disable xcache-firstboot.service
