#!/usr/bin/env bash
# Explicitly reviewed opt-in only. Does not create a plan, public trust key,
# register privileges, execute an update, or touch Compose/containers.
set -euo pipefail
[[ $EUID -eq 0 && ${1:-} == --reviewed-product-worker && $# -eq 1 ]] || { echo "Reviewed root enrollment required"; exit 1; }
source_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
dir=/usr/local/lib/xcache-ops
[[ -d $dir && ! -L $dir && $(stat -c '%u' "$dir") == 0 ]] || { echo "Existing trusted operations directory required"; exit 1; }
for ancestor in / /usr /usr/local /usr/local/lib "$dir"; do
  [[ -d "$ancestor" && ! -L "$ancestor" && $(stat -c '%u' "$ancestor") == 0 ]] || exit 1
  mode=$(stat -c '%a' "$ancestor")
  (( (8#$mode & 8#022) == 0 )) || exit 1
done
expected_helper=7447d0973b22b7044e986a1c807d4d115d873eb7296e1a6734d64d94d5855550
expected_protocol=97cf9844c4e85b9f9ef7b8030addfbf7729ee99b40ca9eb33b2e170d9c7330b0
verify() { [[ "$(sha256sum -- "$1" | cut -d' ' -f1)" == "$2" ]]; }
verify "$source_dir/product-update.py" "$expected_helper"
verify "$source_dir/../common/release_protocol.py" "$expected_protocol"
for item in product-update.py release_protocol.py; do
  if [[ -e "$dir/$item" || -L "$dir/$item" ]]; then
    [[ -f "$dir/$item" && ! -L "$dir/$item" && $(stat -c '%u' "$dir/$item") == 0 ]] || exit 1
    if [[ $item == product-update.py ]]; then verify "$dir/$item" "$expected_helper"; else verify "$dir/$item" "$expected_protocol"; fi
  fi
done
install -m 0644 -o root -g root "$source_dir/product-update.py" "$dir/product-update.py"
install -m 0644 -o root -g root "$source_dir/../common/release_protocol.py" "$dir/release_protocol.py"
echo "Worker files staged; release installation remains unavailable without separately reviewed signed baseline, candidate and local recovery plan."
