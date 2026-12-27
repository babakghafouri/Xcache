#!/bin/bash
# Managed XCache Console installer. Explicit opt-in; no sshd or sudoers changes.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
[[ $(id -u) == 0 ]] || { echo "Run as root." >&2; exit 1; }
target=/usr/local/sbin/xcache-console
storage=/usr/local/sbin/xcache-storage
password=/usr/local/sbin/xcache-dashboard-password
storage_tmpfiles=/etc/tmpfiles.d/xcache-storage.conf
network=/usr/local/sbin/xcache-network
profile=/etc/profile.d/90-xcache-console.sh
config=/etc/xcache-console/login-users
action="${1:-}"
[[ "$action" == --install || "$action" == --uninstall ]] || {
    echo "Usage: sudo bash appliance/console/install.sh --install [operator] | --uninstall"
    exit 2
}
managed() {
    [[ ! -e "$1" && ! -L "$1" ]] ||
        [[ -f "$1" && ! -L "$1" && $(stat -c %u "$1") == 0 ]] &&
        { [[ ! -e "$1" ]] || grep -Fq "$2" "$1"; }
}
managed "$target" 'XCache managed SSH console:' || { echo "Refusing unmanaged console path."; exit 1; }
managed "$storage" 'XCache managed storage:' || { echo "Refusing unmanaged storage path."; exit 1; }
managed "$profile" 'Managed XCache Console login hook.' || { echo "Refusing unmanaged profile path."; exit 1; }
managed "$config" '# Managed XCache Console login accounts' || { echo "Refusing unmanaged login config."; exit 1; }
if [[ "$action" == --uninstall ]]; then
    [[ $# == 1 ]] || exit 2
    rm -f -- "$profile" "$target" "$config"
    rmdir /etc/xcache-console 2>/dev/null || true
    echo "XCache Console uninstalled; normal SSH login unchanged. Shared password, storage and network helpers retained for web use."
    exit 0
fi
managed "$password" 'XCache managed dashboard password:' || { echo "Refusing unmanaged password helper path."; exit 1; }
managed "$storage_tmpfiles" 'XCache managed storage runtime' || { echo "Refusing unmanaged storage runtime config."; exit 1; }
managed "$network" 'XCache managed network:' || { echo "Refusing unmanaged network helper path."; exit 1; }
[[ $# -le 2 ]] || exit 2
operator="${2:-root}"
[[ "$operator" =~ ^[a-z_][a-z0-9_-]*$ ]] && id "$operator" >/dev/null 2>&1 ||
    { echo "Operator must be an existing local account." >&2; exit 2; }
# Check the actual interpreter and module before activation.
python3 -c 'import curses, yaml'
test ! -L /etc/xcache-console || { echo "Unsafe config directory."; exit 1; }
if [[ -d /etc/xcache-console ]]; then
    [[ $(stat -c %u /etc/xcache-console) == 0 ]] || { echo "Unsafe config directory owner."; exit 1; }
fi
install -d -o root -g root -m 755 /etc/xcache-console
install -o root -g root -m 755 xcache-console "$target"
install -o root -g root -m 755 xcache-storage "$storage"
install -o root -g root -m 644 xcache-storage-tmpfiles.conf "$storage_tmpfiles"
systemd-tmpfiles --create "$storage_tmpfiles"
install -o root -g root -m 755 xcache-dashboard-password "$password"
install -o root -g root -m 755 xcache-network "$network"
temp=$(mktemp /etc/xcache-console/.login-users.XXXXXX)
trap 'rm -f -- "$temp"' EXIT
{ printf '%s\n' '# Managed XCache Console login accounts' root; [[ "$operator" == root ]] || printf '%s\n' "$operator"; } > "$temp"
chmod 644 "$temp"
mv -f -- "$temp" "$config"
install -o root -g root -m 644 login.sh "$profile"
echo "Installed XCache Console for interactive SSH logins of root and $operator."
echo "Q returns to the shell. Restart/reboot require root and typed confirmation."
