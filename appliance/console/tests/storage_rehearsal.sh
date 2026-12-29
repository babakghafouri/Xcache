#!/bin/bash
# CI-only disposable loop image rehearsal. Never run on an appliance.
set -Eeuo pipefail
[[ ${GITHUB_ACTIONS:-} == true && ${EUID} == 0 && -n ${RUNNER_TEMP:-} ]] || {
    echo 'Refusing: this rehearsal requires an ephemeral GitHub Actions runner as root.' >&2; exit 2; }
command -v losetup >/dev/null
if ! losetup --find >/dev/null 2>&1; then
    echo '::warning::No free loop device available; actual block rehearsal unavailable.'
    exit 0
fi
work=$(mktemp -d "${RUNNER_TEMP%/}/xcache-storage-fixture.XXXXXX")
src=
dst=
vg="xcache-fixture-${GITHUB_RUN_ID:-0}-${GITHUB_RUN_ATTEMPT:-0}-$$"
vg_created=0
[[ "$vg" =~ ^xcache-fixture-[0-9]+-[0-9]+-[0-9]+$ ]] || exit 2
mkdir -p "$work/current" "$work/target"

is_loop() {
    local dev=$1 image=$2
    [[ "$dev" =~ ^/dev/loop[0-9]+$ ]] &&
        [[ "$(losetup --list --noheadings --raw --output BACK-FILE "$dev")" == "$image" ]]
}
cleanup() {
    set +e
    local ok=1
    for target in "$work/current" "$work/target"; do
        if mountpoint -q "$target"; then
            umount "$target" || ok=0
        fi
    done
    if [[ $vg_created == 1 ]]; then
        if is_loop "$src" "$work/source.img" && is_loop "$dst" "$work/target.img"; then
            vgremove --devices "$src,$dst" -y "$vg" >/dev/null 2>&1 || ok=0
        else
            ok=0
        fi
    fi
    if [[ $ok == 1 ]]; then
        for pair in src dst; do
            local dev image
            if [[ "$pair" == src ]]; then dev=$src; image="$work/source.img"
            else dev=$dst; image="$work/target.img"; fi
            if [[ -n "$dev" ]]; then
                is_loop "$dev" "$image" && losetup -d "$dev" || ok=0
            fi
        done
    fi
    [[ $ok == 1 ]] && rm -rf -- "$work"
    return 0
}
trap cleanup EXIT

truncate -s 1G "$work/source.img"
src=$(losetup --find --show "$work/source.img")
is_loop "$src" "$work/source.img"
mkfs.xfs "$src" >/dev/null
mount "$src" "$work/current"
mkdir -p "$work/current/cache/objects" "$work/current/logs"
printf 'synthetic cached payload\n' > "$work/current/cache/objects/payload"
printf 'synthetic access log\n' > "$work/current/logs/access.log"
chmod 640 "$work/current/cache/objects/payload"
ln "$work/current/cache/objects/payload" "$work/current/cache/objects/payload-link"
ln -s payload "$work/current/cache/objects/symlink"
setfattr -n user.xcache-fixture -v verified "$work/current/cache/objects/payload"

geometry() {
    # Feed actual xfs_info output into the production parser without depending
    # on the fixture mount path matching the real appliance mount path.
    python3 -B - "$1" <<'PY'
import os, subprocess, sys
from importlib.machinery import SourceFileLoader
module = SourceFileLoader("storage_fixture", "appliance/console/xcache-storage").load_module()
mount=sys.argv[1]
print(module.xfs_data_bytes(lambda unused:subprocess.check_output(
    ["/usr/sbin/xfs_info",mount],text=True)))
PY
}
verify_data() {
    local m=$1
    [[ "$(cat "$m/cache/objects/payload")" == 'synthetic cached payload' ]]
    [[ "$(cat "$m/logs/access.log")" == 'synthetic access log' ]]
    [[ "$(stat -c %a "$m/cache/objects/payload")" == 640 ]]
    [[ "$m/cache/objects/payload" -ef "$m/cache/objects/payload-link" ]]
    [[ "$(readlink "$m/cache/objects/symlink")" == payload ]]
    [[ "$(getfattr --only-values -n user.xcache-fixture "$m/cache/objects/payload" 2>/dev/null)" == verified ]]
    [[ "$(sha256sum "$m/cache/objects/payload" | cut -d' ' -f1)" == "$expected" ]]
}
expected=$(sha256sum "$work/current/cache/objects/payload" | cut -d' ' -f1)
before=$(geometry "$work/current")
[[ $before -gt 0 && $before -le 1073741824 ]]
truncate -s 2G "$work/source.img"
is_loop "$src" "$work/source.img"
losetup -c "$src"
xfs_growfs "$work/current" >/dev/null
after=$(geometry "$work/current")
[[ $after -gt $before ]]
verify_data "$work/current"
echo 'Verified actual standalone XFS expansion and existing cached content.'

if ! dmsetup version >/dev/null 2>&1 || ! losetup --find >/dev/null 2>&1; then
    echo '::warning::Device mapper or additional loop device unavailable; LVM rehearsal unavailable.'
    exit 0
fi

# Stage a new *disposable fixture* disk; the original XFS is still intact.
truncate -s 2G "$work/target.img"
dst=$(losetup --find --show "$work/target.img")
is_loop "$dst" "$work/target.img"
pvcreate --devices "$dst" --yes "$dst" >/dev/null
vgcreate --devices "$dst" "$vg" "$dst" >/dev/null
vg_created=1
lvcreate --devices "$dst" --yes -l 100%FREE -n objects "$vg" >/dev/null
lv="/dev/$vg/objects"
[[ "$(lvs --devices "$dst" --noheadings -o vg_name,lv_name "$lv" | xargs)" == "$vg objects" ]]
is_loop "$dst" "$work/target.img"
mkfs.xfs "$lv" >/dev/null
mount "$lv" "$work/target"
rsync -aHAX --numeric-ids "$work/current/" "$work/target/"
[[ -z "$(rsync -aHAXnc --numeric-ids --delete --itemize-changes "$work/current/" "$work/target/")" ]]
verify_data "$work/target"
echo 'Verified migrated byte contents, permissions, hardlinks, symlink and xattr on new LVM/XFS.'

# Switch mount; verify old XFS is still a viable rollback via remount.
umount "$work/target"
umount "$work/current"
mount "$lv" "$work/current"
verify_data "$work/current"
umount "$work/current"
is_loop "$src" "$work/source.img"
mount -o ro "$src" "$work/current"
verify_data "$work/current"
umount "$work/current"
mount "$lv" "$work/current"
verify_data "$work/current"
prior=$(geometry "$work/current")
echo 'Verified switch and rollback with original source XFS intact.'

# Destructive source reclaim is ONLY a synthetic, exact backing-file-
# verified CI phase, never supported by the production Storage menu.
is_loop "$src" "$work/source.img"
is_loop "$dst" "$work/target.img"
[[ -z "$(lsblk --noheadings --output MOUNTPOINT "$src" | tr -d '[:space:]')" ]]
wipefs --all "$src" >/dev/null
pvcreate --devices "$src" --yes "$src" >/dev/null
vgextend --devices "$src,$dst" "$vg" "$src" >/dev/null
lvextend --devices "$src,$dst" --yes -l +100%FREE "$lv" >/dev/null
xfs_growfs "$work/current" >/dev/null
[[ $(geometry "$work/current") -gt $prior ]]
verify_data "$work/current"
echo 'Verified LVM extension across two disposable loop backing files, preserved cache data.'
