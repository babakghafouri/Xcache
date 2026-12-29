#!/bin/bash
# Stage the fixed Frontend worker only after independent recovery and exact
# legacy Compose enrollment/release review. Never runs a software update.
set -euo pipefail
[[ "$(id -u)" = 0 && "$#" = 1 && "$1" = --reviewed-frontend-release ]] || {
    echo 'Usage (root, after isolated legacy rehearsal): install-frontend-update-worker.sh --reviewed-frontend-release' >&2
    exit 1
}
cd "$(dirname "$0")"
[[ "$(systemctl show xcache-ops.service -p LoadState --value)" = loaded ]] || {
    echo 'Compatible host agent required first.' >&2; exit 1;
}
[[ -f /etc/xcache-legacy-ops.json && ! -L /etc/xcache-legacy-ops.json ]] || {
    echo 'Only the reviewed legacy profile is supported.' >&2; exit 1;
}
[[ "$(sha256sum frontend-update.py | cut -d' ' -f1)" = 2442d5f7d8f09627597df904a4a5f37012a4805b5bb1a91c28a6089eb7757645 ]] || {
    echo 'Unexpected worker bytes.' >&2; exit 1;
}
dst=/usr/local/lib/xcache-ops/frontend-update.py
[[ -d /usr/local/lib/xcache-ops && ! -L /usr/local/lib/xcache-ops ]] || exit 1
if [[ -e "$dst" || -L "$dst" ]]; then
    [[ -f "$dst" && ! -L "$dst" && $(stat -c '%u:%a:%h' "$dst") = 0:644:1 ]] && cmp -s frontend-update.py "$dst" || {
        echo 'Existing unknown worker; review manually.' >&2; exit 1;
    }
fi
install -o root -g root -m 0644 frontend-update.py "$dst"
echo 'Optional worker installed. No release pulled or service restarted.'
