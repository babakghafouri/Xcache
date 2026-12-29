#!/bin/bash
# Explicit legacy opt-in; use only with a reviewed root-owned profile and current compatible UI.
set -euo pipefail
test "$(id -u)" = 0 || { echo 'Run as root.' >&2; exit 1; }
cd "$(dirname "$0")"
test "$(systemctl show xcache-ops.service -p LoadState --value)" = not-found || {
    echo 'Existing agent detected; use reviewed migration, not legacy first install.' >&2; exit 1; }
for path in /usr/local/lib/xcache-ops /etc/systemd/system/xcache-ops.service /usr/local/sbin/xcache-network /usr/local/sbin/xcache-dashboard-password; do
    [[ ! -e "$path" && ! -L "$path" ]] || { echo 'Existing managed path; stop for review.' >&2; exit 1; }
done
# Read and verify exact reviewed files, mount and boot protection before creating the agent.
python3 -I - "$PWD/host_agent.py" <<'PY'
import importlib.util,sys,pathlib,tempfile,os
spec=importlib.util.spec_from_file_location('host_agent',sys.argv[1])
h=importlib.util.module_from_spec(spec); spec.loader.exec_module(h)
profile=h.legacy_profile()
with tempfile.TemporaryDirectory() as state:
    a=h.LegacyAgent(state,profile)
    for p in a.backup_paths:
        a.approved_bytes(p)
    if not a.legacy_guard_ready(boot=True):
        raise SystemExit('Legacy guard, XFS mount or restart policy not verified.')
PY
if getent group 10001 >/dev/null; then
    test "$(getent group 10001 | cut -d: -f1)" = xcache-ops ||
       { echo 'Host GID 10001 is already assigned.' >&2; exit 1; }
else
    groupadd --gid 10001 xcache-ops
fi
# Reviewed fixed helpers; no network apply or disk growth is exposed by this profile.
grep -Fq 'XCache managed dashboard password:' ../../appliance/console/xcache-dashboard-password
grep -Fq 'XCache managed network:' ../../appliance/console/xcache-network
install -d -o root -g root -m 0755 /usr/local/lib/xcache-ops
created=1
rollback(){
    rc=$?
    if [ "$rc" -ne 0 ] && [ "$created" -eq 1 ]; then
        set +e
        systemctl disable --now xcache-ops.service >/dev/null 2>&1
        rm -f /etc/systemd/system/xcache-ops.service /usr/local/sbin/xcache-network /usr/local/sbin/xcache-dashboard-password /usr/local/lib/xcache-ops/host_agent.py
        rmdir /usr/local/lib/xcache-ops 2>/dev/null || :
        systemctl daemon-reload
    fi
}
trap rollback EXIT
install -o root -g root -m 0755 host_agent.py /usr/local/lib/xcache-ops/host_agent.py
install -o root -g root -m 0644 xcache-ops-legacy.service /etc/systemd/system/xcache-ops.service
install -o root -g root -m 0755 ../../appliance/console/xcache-dashboard-password /usr/local/sbin/xcache-dashboard-password
install -o root -g root -m 0755 ../../appliance/console/xcache-network /usr/local/sbin/xcache-network
systemctl daemon-reload
systemctl enable --now xcache-ops.service
systemctl is-active --quiet xcache-ops.service
test -S /run/xcache-ops/agent.sock
echo 'Legacy local agent ready; relay is still disabled until explicit verified Compose opt-in.'
