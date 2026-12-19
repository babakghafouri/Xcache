#!/usr/bin/env bash
set -Eeuo pipefail
if [[ $EUID -ne 0 ]]; then echo "Run as root" >&2; exit 1; fi
echo "Detected block devices:"
lsblk -o NAME,SIZE,TYPE,FSTYPE,MOUNTPOINT,MODEL,SERIAL
echo
read -r -p "Enter an EXISTING formatted partition to mount as /mnt/lancache (e.g. /dev/sdb1): " DEV
[[ -b "$DEV" ]] || { echo "Not a block device: $DEV" >&2; exit 1; }
TYPE="$(lsblk -dnro TYPE "$DEV")"
[[ "$TYPE" == part ]] || { echo "Select a partition, not a whole disk. No changes made." >&2; exit 1; }
FSTYPE="$(blkid -o value -s TYPE "$DEV" || true)"
[[ -n "$FSTYPE" ]] || { echo "No filesystem found. Nothing was formatted; create a filesystem explicitly first." >&2; exit 1; }
UUID="$(blkid -o value -s UUID "$DEV")"
[[ -n "$UUID" ]] || { echo "Could not read UUID" >&2; exit 1; }
mkdir -p /mnt/lancache
if findmnt -rn /mnt/lancache >/dev/null; then echo "/mnt/lancache is already mounted; refusing to replace it."; exit 1; fi
grep -qE "^[^#]*UUID=$UUID[[:space:]]" /etc/fstab && { echo "UUID already exists in fstab"; exit 1; }
printf 'UUID=%s /mnt/lancache %s defaults,nofail,noatime 0 2\n' "$UUID" "$FSTYPE" >> /etc/fstab
mount /mnt/lancache
mkdir -p /mnt/lancache/cache /mnt/lancache/logs
echo "Mounted $DEV at /mnt/lancache. No formatting or data deletion occurred."
