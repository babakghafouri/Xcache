#!/bin/bash
# Optional staging only; never activate the local trial approval marker.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
[[ $(id -u) == 0 ]] || { echo 'Run as root.' >&2; exit 1; }
unit=/etc/systemd/system/xcache-network-recovery.service
helper=/usr/local/sbin/xcache-network
if [[ -e "$unit" || -L "$unit" ]]; then
    [[ -f "$unit" && ! -L "$unit" && $(stat -c %u "$unit") == 0 ]] &&
        grep -Fq '# XCache managed network boot recovery;' "$unit" ||
        { echo 'Refusing unmanaged recovery service.' >&2; exit 1; }
fi
case "${1:-}" in
    --install)
        [[ -f "$helper" && ! -L "$helper" && $(stat -c %u "$helper") == 0 ]] &&
            grep -Fq 'XCache managed network:' "$helper" ||
            { echo 'Install reviewed network helper first.' >&2; exit 1; }
        install -o root -g root -m 644 xcache-network-recovery.service "$unit"
        systemctl daemon-reload
        systemctl enable xcache-network-recovery.service
        echo 'Boot recovery staged only. Network trial approval remains separately gated.'
        ;;
    --uninstall)
        [[ ! -e /etc/netplan/.xcache-network-rollback.json && ! -L /etc/netplan/.xcache-network-rollback.json ]] ||
            { echo 'Interrupted trial requires recovery first.' >&2; exit 1; }
        [[ ! -e /etc/xcache/network-local-apply-approved && ! -L /etc/xcache/network-local-apply-approved && ! -e /etc/xcache/network-web-apply-approved.json && ! -L /etc/xcache/network-web-apply-approved.json ]] ||
            { echo 'Revoke local and web network trial approvals first.' >&2; exit 1; }
        systemctl disable xcache-network-recovery.service
        rm -f -- "$unit"
        systemctl daemon-reload
        echo 'Boot recovery uninstalled. No network changes made.'
        ;;
    *) echo 'Usage: install-network-recovery.sh --install|--uninstall' >&2; exit 2;;
esac
