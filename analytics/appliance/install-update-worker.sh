#!/bin/bash
# Explicit opt-in; run only after the root operator reviews all configured APT sources and trust.
set -euo pipefail
[[ "$(id -u)" = 0 && "$#" = 1 && "$1" = --reviewed-apt-sources ]] || {
    echo 'Usage (root, after reviewing configured signed APT sources): install-update-worker.sh --reviewed-apt-sources' >&2
    exit 1
}
cd "$(dirname "$0")"
[[ "$(systemctl show xcache-ops.service -p LoadState --value)" = loaded ]] || {
    echo 'Compatible host agent required first.' >&2; exit 1;
}
install -d -o root -g root -m 0755 /etc/xcache
for pair in 'xcache-apt-refresh.service:/etc/systemd/system/xcache-apt-refresh.service' 'apt-refresh.conf:/etc/xcache/apt-refresh.conf'; do
    src=${pair%%:*}; dst=${pair#*:}
    if [[ -e "$dst" || -L "$dst" ]]; then
        [[ -f "$dst" && ! -L "$dst" && $(stat -c '%u:%a:%h' "$dst") = 0:644:1 ]] && cmp -s "$src" "$dst" || {
            echo 'Existing unknown worker configuration; review manually.' >&2; exit 1;
        }
    fi
    install -o root -g root -m 0644 "$src" "$dst"
done
systemctl daemon-reload
systemd-analyze verify /etc/systemd/system/xcache-apt-refresh.service
echo 'Index refresh worker installed, not started. No package updates were applied.'
