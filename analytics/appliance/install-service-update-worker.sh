#!/bin/bash
# Stage only the exact reviewed service worker; do not pull, recreate or enroll.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
[[ $(id -u) == 0 && "${1:-}" == --reviewed-service-worker && $# == 1 ]] || { echo 'Root review of the worker is required.' >&2; exit 1; }
source=service-update.py
expected=99923ef96e813f7684df193bd9ea1e0071d165c956a9d51583f094eb33bfcad8
[[ $(sha256sum "$source" | cut -d' ' -f1) == "$expected" ]] || { echo 'Source checksum differs.' >&2; exit 1; }
dest=/usr/local/lib/xcache-ops/service-update.py
install -d -o root -g root -m 755 /usr/local/lib/xcache-ops
if [[ -e "$dest" || -L "$dest" ]]; then
 [[ -f "$dest" && ! -L "$dest" && $(stat -c %u "$dest") == 0 && $(sha256sum "$dest" | cut -d' ' -f1) == "$expected" ]] || { echo 'Unknown installed service worker; review migration first.' >&2; exit 1; }
fi
install -o root -g root -m 644 "$source" "$dest"
echo 'Service worker staged only. Publisher trust and exact legacy Compose enrollment are separate. No containers changed.'
