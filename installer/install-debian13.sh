#!/usr/bin/env bash
set -Eeuo pipefail
umask 027

APP="/opt/xcache"
BIN="$APP/bin"
CONF="/etc/xcache"
SERVICE="xcache-agent"

[[ $EUID -eq 0 ]] || { echo "Run with sudo."; exit 1; }
. /etc/os-release
[[ "$ID" == "debian" && "$VERSION_ID" == "13" ]] || {
  echo "This installer targets Debian 13."; exit 1;
}

echo "[1/7] Installing packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends build-essential cargo rustc pkg-config \
  libssl-dev ca-certificates curl git lvm2 xfsprogs smartmontools \
  unbound unbound-anchor util-linux openssl

# DSA-6707-1 fixed Debian 13 Unbound in 1.26.3-0+deb13u1.
# apt-get update above must provide a package at least this new; never
# silently bootstrap an appliance with the vulnerable Trixie package.
UNBOUND_VERSION="$(dpkg-query -W -f='${Version}' unbound)"
UNBOUND_MIN_VERSION="1.26.3-0+deb13u1"
if ! dpkg --compare-versions "$UNBOUND_VERSION" ge "$UNBOUND_MIN_VERSION"; then
  echo "Unbound $UNBOUND_VERSION is older than the security floor $UNBOUND_MIN_VERSION." >&2
  echo "Refresh Debian 13 security repositories and retry the installer." >&2
  exit 1
fi
echo "Unbound package security floor satisfied: $UNBOUND_VERSION"

echo "[2/7] Creating service account and directories"
getent group xcache >/dev/null || groupadd --system xcache
id xcache >/dev/null 2>&1 || useradd --system --gid xcache --home-dir "$APP" --shell /usr/sbin/nologin xcache
install -d -o root -g xcache -m 0750 "$APP" "$BIN"
install -d -o root -g root -m 0755 "$CONF" /srv/xcache/cache
install -d -o root -g xcache -m 0750 "$APP/web"

echo "[3/7] Building Rust control plane"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
[[ -f "$ROOT/backend/Cargo.toml" && -f "$ROOT/backend/src/main.rs" ]] || {
  echo "Run installer from an XCache repository checkout."; exit 1;
}
(cd "$ROOT" && CARGO_TARGET_DIR="$ROOT/target" cargo build --release --manifest-path backend/Cargo.toml)
install -m 0755 "$ROOT/target/release/xcache-agent" "$BIN/xcache-agent"

echo "[4/7] Creating API token"
if [[ ! -s "$CONF/agent.token" ]]; then
  install -o root -g xcache -m 0640 /dev/null "$CONF/agent.token"
  openssl rand -hex 32 > "$CONF/agent.token"
  chown root:xcache "$CONF/agent.token"
  chmod 0640 "$CONF/agent.token"
fi

echo "[5/7] Enabling Unbound without replacing existing configuration"
systemctl enable --now unbound
systemctl is-active --quiet unbound || {
  echo "Unbound did not become active. Review journalctl -u unbound."; exit 1;
}

echo "[6/7] Installing systemd unit"
cat > "/etc/systemd/system/$SERVICE.service" <<EOF
[Unit]
Description=XCache ISP Control Plane Agent
After=network-online.target unbound.service
Wants=network-online.target
[Service]
Type=simple
User=xcache
Group=xcache
Environment=XCACHE_BIND=127.0.0.1:8787
Environment=XCACHE_API_TOKEN_FILE=$CONF/agent.token
Environment=XCACHE_CACHE_PATH=/srv/xcache/cache
ExecStart=$BIN/xcache-agent
Restart=on-failure
RestartSec=3
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadOnlyPaths=/etc/xcache
ReadOnlyPaths=/srv/xcache
ProtectKernelTunables=true
ProtectKernelModules=true
ProtectControlGroups=true
LockPersonality=true
MemoryDenyWriteExecute=true
RestrictSUIDSGID=true
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6
[Install]
WantedBy=multi-user.target
EOF

echo "[7/7] Starting XCache agent"
systemctl daemon-reload
systemctl enable --now "$SERVICE"
systemctl --no-pager --full status "$SERVICE" || true

echo
echo "XCache bootstrap complete."
echo "Local UI: http://127.0.0.1:8787/"
echo "API token file: $CONF/agent.token (read securely as root)"
echo "No disks were partitioned, formatted, added to LVM, or mounted by this installer."
echo "Unbound existing configuration was preserved."
