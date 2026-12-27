#!/bin/bash
# XCache managed physical console installer. Explicit opt-in; next boot only.
set -Eeuo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
[[ $(id -u) == 0 ]] || { echo "Run as root." >&2; exit 1; }
[[ $# == 1 && ( $1 == --install || $1 == --uninstall ) ]] || {
    echo 'Usage: sudo bash appliance/kiosk/install.sh --install|--uninstall'; exit 2;
}
dir=/usr/local/lib/xcache-kiosk
dropdir=/etc/systemd/system/getty@tty1.service.d
drop="$dropdir/90-xcache-kiosk.conf"
account=xcache-kiosk
managed() {
    [[ ! -e "$1" && ! -L "$1" ]] ||
        { [[ -f "$1" && ! -L "$1" && $(stat -c %u "$1") == 0 ]] &&
          [[ $(( 8#$(stat -c %a "$1") & 0022 )) == 0 ]] && grep -Fq "$2" "$1"; }
}
# Directories may not be symlinks or writable by other users.
secure_dir() {
    [[ ! -L "$1" ]] && { [[ ! -e "$1" ]] ||
      { [[ -d "$1" && $(stat -c %u "$1") == 0 ]] &&
        [[ $(( 8#$(stat -c %a "$1") & 0022 )) == 0 ]]; }; }
}
secure_dir "$dir" && secure_dir "$dropdir" || { echo 'Unsafe destination directory.' >&2; exit 1; }
managed "$dir/launch" 'XCache managed tty1 launcher' &&
managed "$dir/xcache-kiosk" 'XCache managed physical console:' &&
managed "$drop" 'XCache managed tty1 getty override' || {
    echo 'Refusing to overwrite unmanaged files.' >&2; exit 1;
}
if [[ $1 == --uninstall ]]; then
    rm -f -- "$drop" "$dir/launch" "$dir/xcache-kiosk"
    rmdir "$dropdir" "$dir" 2>/dev/null || true
    systemctl daemon-reload
    echo 'Kiosk removed; normal tty1 login on next boot. The locked system account remains.'
    exit 0
fi
# Do not replace custom getty units, existing drop-ins, serial consoles or SSH.
fragment=$(systemctl show getty@tty1.service -p FragmentPath --value)
[[ $fragment == /usr/lib/systemd/system/getty@.service || $fragment == /lib/systemd/system/getty@.service ]] ||
    { echo 'Unsupported/custom tty1 getty.' >&2; exit 1; }
dropins=$(systemctl show getty@tty1.service -p DropInPaths --value)
[[ -z $dropins || $dropins == "$drop" ]] || {
    echo 'Existing tty1 customization; refusing to replace.' >&2; exit 1;
}
[[ -c /dev/tty1 && -x /usr/bin/setpriv && -x /sbin/agetty ]] || { echo 'Physical tty1 unavailable.'; exit 1; }
console=/usr/local/sbin/xcache-console
[[ -f $console && ! -L $console && -x $console && $(stat -c %u "$console") == 0 &&
   $(( 8#$(stat -c %a "$console") & 0022 )) == 0 ]] &&
   grep -Fq '# XCache kiosk entry point' "$console" ||
    { echo 'Install the reviewed XCache Console kiosk-compatible version first.'; exit 1; }
python3 -c 'import curses'
if ! getent passwd "$account" >/dev/null; then
    ! getent group "$account" >/dev/null || { echo 'Account group already exists.'; exit 1; }
    useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin --user-group "$account"
fi
# Refuse a pre-existing interactive/privileged account or group membership.
entry=$(getent passwd "$account")
IFS=: read -r name _ uid gid _ home shell <<<"$entry"
[[ $name == "$account" && $uid =~ ^[0-9]+$ && $uid -gt 0 && $uid -lt 1000 &&
   $home == /nonexistent && $shell == /usr/sbin/nologin &&
   $(id -G "$account") == "$gid" && $(id -gn "$account") == "$account" ]] ||
    { echo 'Unsafe kiosk account.' >&2; exit 1; }
[[ $(passwd -S "$account" | awk '{print $2}') == L ]] ||
    { echo 'Kiosk account must be locked.' >&2; exit 1; }
install -d -o root -g root -m 755 "$dir" "$dropdir"
install -o root -g root -m 755 xcache-kiosk "$dir/xcache-kiosk"
install -o root -g root -m 755 launch "$dir/launch"
install -o root -g root -m 644 tty1.conf "$drop"
systemctl daemon-reload
echo 'Physical tty1 kiosk staged; takes effect at next boot. Existing sessions unchanged.'
echo 'Press 7 for normal Linux login. Other tty sessions and SSH are unchanged.'
