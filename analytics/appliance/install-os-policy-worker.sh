#!/bin/bash
# Stage a once-enrolled policy worker. Does not enroll a policy, update, or reboot.
set -euo pipefail
[[ $(id -u) = 0 && "$#" = 1 && "$1" = --after-matching-vm-rehearsal ]] || {
    echo 'Usage: install-os-policy-worker.sh --after-matching-vm-rehearsal' >&2; exit 1;
}
cd "$(dirname "$0")"
[[ -d /usr/local/lib/xcache-ops && ! -L /usr/local/lib/xcache-ops ]]
[[ $(stat -c '%u' /usr/local/lib/xcache-ops) = 0 ]]
for name in os-upgrade.py os-policy-update.py xcache-os-policy-routine.service xcache-os-policy-kernel.service xcache-os-policy-apply.service; do
    case "$name" in *.py) dst=/usr/local/lib/xcache-ops/$name;; *) dst=/etc/systemd/system/$name;; esac
    if [[ -e "$dst" || -L "$dst" ]]; then
        [[ -f "$dst" && ! -L "$dst" && $(stat -c '%u:%a:%h' "$dst") = 0:644:1 ]] && cmp -s "$name" "$dst" || {
            echo 'Existing unknown worker; review manually.' >&2; exit 1;
        }
    fi
    install -o root -g root -m 0644 "$name" "$dst"
done
if [[ -e /var/lib/xcache-policy-update || -L /var/lib/xcache-policy-update ]]; then
    [[ -d /var/lib/xcache-policy-update && ! -L /var/lib/xcache-policy-update && $(stat -c '%u:%a' /var/lib/xcache-policy-update) = 0:700 ]]
else
    install -d -o root -g root -m 0700 /var/lib/xcache-policy-update
fi
systemd-analyze verify /etc/systemd/system/xcache-os-policy-{routine,kernel,apply}.service
systemctl daemon-reload
echo 'Fixed policy update workers staged. No policy enrolled, no update or reboot requested.'
