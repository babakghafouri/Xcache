#!/bin/bash
# Root opt-in after independent disposable VM + console/snapshot rehearsal.
# Stages only fixed source; does not enroll a release or run an upgrade.
set -euo pipefail
[[ "$(id -u)" = 0 && "$#" = 1 && "$1" = --after-isolated-vm-rehearsal ]] || {
    echo 'Usage: install-os-upgrade-worker.sh --after-isolated-vm-rehearsal' >&2
    exit 1
}
cd "$(dirname "$0")"
[[ -d /usr/local/lib/xcache-ops && ! -L /usr/local/lib/xcache-ops ]]
[[ "$(stat -c '%u' /usr/local/lib/xcache-ops)" = 0 ]]
for pair in 'os-upgrade.py:/usr/local/lib/xcache-ops/os-upgrade.py' 'xcache-os-upgrade.service:/etc/systemd/system/xcache-os-upgrade.service'; do
    src=${pair%%:*}; dst=${pair#*:}
    if [[ -e "$dst" || -L "$dst" ]]; then
        [[ -f "$dst" && ! -L "$dst" && "$(stat -c '%u:%a:%h' "$dst")" = 0:644:1 ]] && cmp -s "$src" "$dst" || {
            echo 'Existing unknown worker; review manually.' >&2; exit 1;
        }
    fi
    install -o root -g root -m 0644 "$src" "$dst"
done
for dir in /var/lib/xcache-os-upgrade /var/lib/xcache-os-upgrade/bundle /var/lib/xcache-os-upgrade/bundle/debs; do
    if [[ -e "$dir" || -L "$dir" ]]; then
        [[ -d "$dir" && ! -L "$dir" && "$(stat -c '%u:%a' "$dir")" = 0:700 ]] || exit 1
    else
        install -d -o root -g root -m 0700 "$dir"
    fi
done
systemd-analyze verify /etc/systemd/system/xcache-os-upgrade.service
systemctl daemon-reload
echo 'Optional offline upgrade worker installed, NOT started or enabled; no upgrade approved.'
