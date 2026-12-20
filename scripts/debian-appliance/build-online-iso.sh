#!/usr/bin/env bash
set -Eeuo pipefail
VERSION=13.8.0
ARCH=amd64
MAX_BYTES=700000000
BASE_URL="https://cdimage.debian.org/debian-cd/$VERSION/$ARCH/iso-cd"
WORK_DIR="${WORK_DIR:-$PWD/.debian-appliance-build}"
OUTPUT="${OUTPUT:-$PWD/XCache-Debian-13.8-Online-amd64.iso}"
BASE_ISO="$WORK_DIR/debian-$VERSION-$ARCH-netinst.iso"
for cmd in curl xorriso python3 sha256sum; do command -v "$cmd" >/dev/null || { echo "$cmd required" >&2; exit 2; }; done
mkdir -p "$WORK_DIR"
curl -fL "$BASE_URL/debian-$VERSION-$ARCH-netinst.iso" -o "$BASE_ISO"
curl -fL "$BASE_URL/SHA256SUMS" -o "$WORK_DIR/SHA256SUMS"
(cd "$WORK_DIR"; grep " debian-$VERSION-$ARCH-netinst.iso$" SHA256SUMS | sha256sum -c -)
xorriso -osirrox on -indev "$BASE_ISO" -extract /isolinux/txt.cfg "$WORK_DIR/txt.cfg" -extract /boot/grub/grub.cfg "$WORK_DIR/grub.cfg"
# Keep Debian Installer udebs; remove only regular .deb payloads to slim the online ISO.
xorriso -osirrox on -indev "$BASE_ISO" -extract /pool "$WORK_DIR/pool"
chmod -R u+w "$WORK_DIR/pool"
find "$WORK_DIR/pool" -type f -name '*.deb' -delete
UDEB_COUNT="$(find "$WORK_DIR/pool" -type f -name '*.udeb' | wc -l)"
if (( UDEB_COUNT == 0 )); then echo "Debian Installer udebs missing from source ISO" >&2; exit 1; fi
chmod u+w "$WORK_DIR/txt.cfg" "$WORK_DIR/grub.cfg"
python3 - "$WORK_DIR/txt.cfg" "$WORK_DIR/grub.cfg" <<'PY'
from pathlib import Path
import sys
args = " auto=true priority=critical preseed/file=/cdrom/xcache/preseed.cfg"
for name in sys.argv[1:]:
    p = Path(name)
    if not p.exists(): continue
    lines = p.read_text(errors="replace").splitlines()
    out = []
    for line in lines:
        if line.lstrip().startswith(("append ", "linux ", "linuxefi ")): line += args
        out.append(line)
    p.write_text("\n".join(out) + "\n")
PY
mkdir -p "$(dirname "$OUTPUT")"; rm -f "$OUTPUT"
xorriso -indev "$BASE_ISO" -outdev "$OUTPUT" \
 -rm_r /pool -- \
 -map "$WORK_DIR/pool" /pool \
 -map "$WORK_DIR/txt.cfg" /isolinux/txt.cfg \
 -map "$WORK_DIR/grub.cfg" /boot/grub/grub.cfg \
 -map scripts/debian-appliance/preseed.cfg /xcache/preseed.cfg \
 -map scripts/debian-appliance/firstboot.env /xcache/firstboot.env \
 -map scripts/debian-appliance/xcache-firstboot-install.sh /xcache/xcache-firstboot-install.sh \
 -map scripts/debian-appliance/xcache-firstboot.service /xcache/xcache-firstboot.service \
 -boot_image any replay -commit
SIZE="$(stat -c %s "$OUTPUT")"
if (( SIZE > MAX_BYTES )); then echo "ISO exceeds 700 MB: $SIZE bytes" >&2; rm -f "$OUTPUT"; exit 1; fi
sha256sum "$OUTPUT" > "$OUTPUT.sha256"
printf 'ISO size: %s bytes\nSHA256: ' "$SIZE"; cut -d' ' -f1 "$OUTPUT.sha256"
