#!/usr/bin/env bash
set -Eeuo pipefail
BASE_ISO="${1:?Usage: build-iso.sh debian-mini.iso output.iso}"
OUT_ISO="${2:?Usage: build-iso.sh debian-mini.iso output.iso}"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORK="$(mktemp -d)"
trap 'chmod -R u+w "$WORK" 2>/dev/null || true; rm -rf "$WORK" 2>/dev/null || true' EXIT
command -v xorriso >/dev/null || { echo "xorriso is required" >&2; exit 1; }
command -v python3 >/dev/null || { echo "python3 is required" >&2; exit 1; }
test -s "$BASE_ISO"
mkdir -p "$(dirname "$OUT_ISO")" "$WORK/iso-root" "$WORK/payload"
echo "[1/5] Extracting Debian netboot ISO tree"
xorriso -osirrox on -indev "$BASE_ISO" -extract / "$WORK/iso-root"
chmod -R u+w "$WORK/iso-root"
echo "[2/5] Staging Admin98 installer and XCache analytics source"
cp -a "$ROOT_DIR/appliance/." "$WORK/payload/"
mkdir -p "$WORK/payload/analytics"
cp -a "$ROOT_DIR/analytics/." "$WORK/payload/analytics/"
rm -f "$WORK/payload/build-iso.sh"
echo "[3/5] Enabling root-level preseed lookup in BIOS and UEFI boot menus"
python3 - "$WORK/iso-root" <<'PY'
from pathlib import Path
import sys
root = Path(sys.argv[1])
old = "preseed/file=/cdrom/admin98-xcache/preseed.cfg"
new = "preseed/file=/cdrom/preseed.cfg"
patched = 0
for path in root.rglob("*"):
    if not path.is_file() or path.name.lower() not in {"txt.cfg", "isolinux.cfg", "grub.cfg"}:
        continue
    try:
        text = path.read_text(errors="strict")
    except (UnicodeDecodeError, OSError):
        continue
    lines = []
    changed = False
    for line in text.splitlines():
        stripped = line.lstrip()
        if stripped.startswith(("append ", "linux ", "linuxefi ")):
            if old in line:
                line = line.replace(old, new)
                changed = True
            elif "preseed/file=" not in line:
                line = line.rstrip() + " " + new
                changed = True
        lines.append(line)
    if changed:
        path.write_text("\n".join(lines) + "\n")
        patched += 1
if patched == 0:
    raise SystemExit("ERROR: no BIOS/UEFI boot menu entry was patched")
print(f"Patched {patched} boot menu file(s)")
PY
echo "[4/5] Rebuilding hybrid ISO while preserving El Torito boot records"
args=(-indev "$BASE_ISO" -outdev "$OUT_ISO"
      -map "$WORK/payload" /admin98-xcache
      -map "$ROOT_DIR/appliance/preseed.cfg" /preseed.cfg)
while IFS= read -r -d '' cfg; do
  iso_path="/${cfg#"$WORK/iso-root/"}"
  args+=(-map "$cfg" "$iso_path")
done < <(find "$WORK/iso-root" -type f \( -name txt.cfg -o -name isolinux.cfg -o -name grub.cfg \) -print0)
args+=(-boot_image any replay -end)
xorriso "${args[@]}" >/dev/null

echo "[5/5] Verifying exact preseed content, boot parameters, and boot catalog"
xorriso -osirrox on -indev "$OUT_ISO" -extract /preseed.cfg "$WORK/verified-preseed.cfg" >/dev/null 2>&1
cmp -s "$ROOT_DIR/appliance/preseed.cfg" "$WORK/verified-preseed.cfg" || {
  echo "ERROR: ISO root /preseed.cfg is missing or differs from source" >&2; exit 1;
}
grep -Fq "cp -a /cdrom/admin98-xcache/." "$WORK/verified-preseed.cfg" || {
  echo "ERROR: preseed late_command does not use the mounted ISO payload path" >&2; exit 1;
}
xorriso -osirrox on -indev "$OUT_ISO" -extract /boot/grub/grub.cfg "$WORK/verified-grub.cfg" >/dev/null 2>&1
grep -Eq 'preseed/file=/cdrom/preseed\.cfg' "$WORK/verified-grub.cfg" || {
  echo "ERROR: UEFI/GRUB menu does not point to /cdrom/preseed.cfg" >&2; exit 1;
}
xorriso -osirrox on -indev "$OUT_ISO" -extract /txt.cfg "$WORK/verified-txt.cfg" >/dev/null 2>&1
grep -Eq 'preseed/file=/cdrom/preseed\.cfg' "$WORK/verified-txt.cfg" || {
  echo "ERROR: BIOS/ISOLINUX menu does not point to /cdrom/preseed.cfg" >&2; exit 1;
}
xorriso -indev "$OUT_ISO" -report_el_torito plain > "$WORK/eltorito.txt" 2>&1
grep -qi 'El Torito' "$WORK/eltorito.txt" || {
  echo "ERROR: El Torito boot catalog not detected" >&2; exit 1;
}
test -s "$OUT_ISO"
echo "Verified: /preseed.cfg matches source SHA256"
sha256sum "$WORK/verified-preseed.cfg" "$ROOT_DIR/appliance/preseed.cfg"
cat "$WORK/eltorito.txt"
echo "Built: $OUT_ISO"
du -h "$OUT_ISO"
