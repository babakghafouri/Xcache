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
# Shared, fixed storage and network helpers. The old managed storage helper
# may be upgraded, but only the explicit JSON protocol is accepted by the web.
install_admin_helper() {
    local source="$1" target="$2" marker="$3" protocol="$4"
    [[ -f "$source" && ! -L "$source" ]] && grep -Fq "$marker" "$source" &&
        grep -Fq "$protocol" "$source" || { echo 'Reviewed administration helper missing.' >&2; exit 1; }
    if [[ -e "$target" || -L "$target" ]]; then
        [[ -f "$target" && ! -L "$target" && $(stat -c '%u:%a:%h' "$target") = 0:755:1 ]] &&
            grep -Fq "$marker" "$target" || { echo 'Unknown administration helper; refusing replacement.' >&2; exit 1; }
    fi
    install -o root -g root -m 0755 "$source" "$target"
}
install_admin_helper ../../appliance/console/xcache-storage /usr/local/sbin/xcache-storage 'XCache managed storage:' 'XCache storage JSON protocol: 1'
install_admin_helper ../../appliance/console/xcache-network /usr/local/sbin/xcache-network 'XCache managed network:' 'XCache managed network:'
tmpfiles=/etc/tmpfiles.d/xcache-storage.conf
source_tmpfiles=../../appliance/console/xcache-storage-tmpfiles.conf
[[ -f "$source_tmpfiles" && ! -L "$source_tmpfiles" ]] &&
    grep -Fxq 'd /run/xcache-storage 0700 root root -' "$source_tmpfiles" ||
    { echo 'Reviewed storage runtime configuration missing.' >&2; exit 1; }
if [[ -e "$tmpfiles" || -L "$tmpfiles" ]]; then
    [[ -f "$tmpfiles" && ! -L "$tmpfiles" && $(stat -c '%u:%a:%h' "$tmpfiles") = 0:644:1 ]] &&
        grep -Fq 'XCache managed storage runtime' "$tmpfiles" ||
        { echo 'Unknown storage runtime configuration; refusing replacement.' >&2; exit 1; }
fi
install -o root -g root -m 0644 "$source_tmpfiles" "$tmpfiles"
systemd-tmpfiles --create "$tmpfiles"
[[ -d /run/xcache-storage && ! -L /run/xcache-storage && $(stat -c '%u:%g:%a' /run/xcache-storage) = 0:0:700 ]] ||
    { echo 'Untrusted storage runtime directory.' >&2; exit 1; }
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
