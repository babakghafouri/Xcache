#!/bin/bash
# Explicit opt-in; do not activate from a normal analytics deployment.
set -euo pipefail
test "$(id -u)" = 0 || { echo 'Run as root.' >&2; exit 1; }
cd "$(dirname "$0")"
for unit in xcache-lancache.service xcache-analytics.service; do
    test "$(systemctl show "$unit" -p LoadState --value)" = loaded ||
        { echo "$unit must already exist (adaptive appliance installation required)." >&2; exit 1; }
done
# Container uses numeric UID/GID 10001, not a shared broad-access host group.
if getent group 10001 >/dev/null; then
    test "$(getent group 10001 | cut -d: -f1)" = xcache-ops ||
        { echo 'Host GID 10001 is already assigned; resolve the conflict manually.' >&2; exit 1; }
else
    groupadd --gid 10001 xcache-ops
fi
# Shared, fixed password helper: reject an unknown pre-existing executable.
helper=/usr/local/sbin/xcache-dashboard-password
source_helper=../../appliance/console/xcache-dashboard-password
[[ -f "$source_helper" && ! -L "$source_helper" ]] &&
grep -Fq 'XCache managed dashboard password:' "$source_helper" ||
    { echo 'Reviewed shared dashboard password helper missing.' >&2; exit 1; }
if [[ -e "$helper" || -L "$helper" ]]; then
    [[ -f "$helper" && ! -L "$helper" && $(stat -c '%u:%a:%h' "$helper") = 0:755:1 ]] &&
    grep -Fq 'XCache managed dashboard password:' "$helper" ||
        { echo 'Unknown dashboard password helper; refusing replacement.' >&2; exit 1; }
fi
install -o root -g root -m 0755 "$source_helper" "$helper"
install -d -o root -g root -m 0755 /usr/local/lib/xcache-ops
install -o root -g root -m 0755 host_agent.py /usr/local/lib/xcache-ops/host_agent.py
install -o root -g root -m 0644 xcache-ops.service /etc/systemd/system/xcache-ops.service
install -d -o root -g root -m 0755 /etc/systemd/system/xcache-analytics.service.d
# Ensure the socket exists before analytics can start after a reboot.
cat > /etc/systemd/system/xcache-analytics.service.d/80-ops-dependency.conf <<'UNIT'
[Unit]
Wants=xcache-ops.service
After=xcache-ops.service
UNIT
systemctl daemon-reload
systemctl enable --now xcache-ops.service
systemctl is-active --quiet xcache-ops.service
test -S /run/xcache-ops/agent.sock
echo 'Host agent ready; the dashboard relay is still disabled until its explicit Compose opt-in.'
