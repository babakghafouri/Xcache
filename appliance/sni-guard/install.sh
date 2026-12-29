#!/bin/bash
# Optional dedicated SNI loop guard. No DNS or networking mode changes.
set -Eeuo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
[[ $EUID -eq 0 ]] || { echo 'Run as root.' >&2; exit 1; }
[[ $# == 1 && ( $1 == --install || $1 == --remove ) ]] || {
    echo 'Usage: sudo bash appliance/sni-guard/install.sh --install|--remove' >&2; exit 2; }
command -v nft >/dev/null || { echo 'Install nftables first (do not enable/replace another firewall ruleset).' >&2; exit 1; }
helper=/usr/local/sbin/xcache-sni-guard
unit=/etc/systemd/system/xcache-sni-guard.service
dropdir=/etc/systemd/system/xcache-lancache.service.d
drop="$dropdir/90-xcache-sni-guard.conf"
config=/etc/xcache/sni-guard.json
managed() {
    [[ ! -e $1 && ! -L $1 ]] || { [[ -f $1 && ! -L $1 && $(stat -c %u "$1") == 0 ]] && grep -Fq "$2" "$1"; }
}
managed "$helper" 'XCache managed SNI self-loop guard:' || { echo 'Refusing unmanaged helper.' >&2; exit 1; }
managed "$unit" 'XCache managed SNI self-loop guard' || { echo 'Refusing unmanaged unit.' >&2; exit 1; }
managed "$drop" 'XCache managed SNI self-loop guard dependency' || { echo 'Refusing unmanaged dependency.' >&2; exit 1; }
[[ ! -L /etc/xcache && ! -L $dropdir ]] || { echo 'Unsafe configuration directory.' >&2; exit 1; }
if [[ $1 == --remove ]]; then
    # Don't remove the safety rule while the cache is serving. Operator must
    # deliberately stop it and takes responsibility for subsequent startup.
    if systemctl is-active --quiet xcache-lancache.service; then
        echo 'Stop XCache cache in an approved maintenance window before removing guard.' >&2
        exit 1
    fi
    if [[ -x $helper ]]; then "$helper" remove; fi
    [[ ! -e $unit ]] || systemctl disable --now xcache-sni-guard.service
    rm -f -- "$drop" "$unit" "$helper"
    systemctl daemon-reload
    echo 'Dedicated XCache guard removed; alias configuration retained. Cache remains stopped.'
    exit 0
fi
# Explicit opt-in; existing root-owned alias list is never overwritten.
install -d -o root -g root -m 755 /etc/xcache "$dropdir"
if [[ ! -e $config && ! -L $config ]]; then
    install -o root -g root -m 600 sni-guard.json.example "$config"
fi
systemctl cat xcache-lancache.service >/dev/null
# Validate source helper, actual Compose/Docker network and nft batch before
# installing units. An absent/ambiguous/shared bridge refuses activation.
./xcache-sni-guard check
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
old_enabled=0
old_active=0
systemctl is-enabled --quiet xcache-sni-guard.service && old_enabled=1 || true
systemctl is-active --quiet xcache-sni-guard.service && old_active=1 || true
for name in helper unit drop; do
    path=${!name}
    if [[ -e $path ]]; then cp -a -- "$path" "$work/$name"; fi
done
rollback_files() {
    local rc=$?
    trap - ERR
    # The helper itself rolls back failed nft transactions. On an unexpected
    # later systemd error retain any verified guard rather than opening a loop.
    for name in helper unit drop; do
        path=${!name}
        if [[ -e $work/$name ]]; then cp -a -- "$work/$name" "$path"
        else rm -f -- "$path"; fi
    done
    systemctl daemon-reload || true
    if [[ $old_enabled == 0 ]]; then systemctl disable xcache-sni-guard.service >/dev/null 2>&1 || true; fi
    echo 'Installation incomplete; managed nft guard, if active, is retained for safety. Inspect before retrying.' >&2
    exit "$rc"
}
trap rollback_files ERR
install -o root -g root -m 755 xcache-sni-guard "$helper"
install -o root -g root -m 644 xcache-sni-guard.service "$unit"
install -o root -g root -m 644 90-xcache-sni-guard.conf "$drop"
systemctl daemon-reload
systemctl enable xcache-sni-guard.service
if [[ $old_active == 1 ]]; then
    systemctl reload xcache-sni-guard.service
else
    systemctl start xcache-sni-guard.service
fi
"$helper" status
trap - ERR
echo 'XCache SNI loop guard installed and verified. Existing cache/networking/DNS unchanged.'
