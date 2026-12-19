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
echo "[3/5] Enabling preseed payload handoff in boot menus"
python3 - "$WORK/iso-root" <<'PY'
from pathlib import Path
import sys
root = Path(sys.argv[1])
token = "preseed/file=/cdrom/admin98-xcache/preseed.cfg"
patched = 0
for path in root.rglob("*"):
    if not path.is_file() or path.name not in {"txt.cfg", "isolinux.cfg", "grub.cfg"}:
        continue
    try:
        text = path.read_text(errors="strict")
    except (UnicodeDecodeError, OSError):
        continue
    lines = []
    changed = False
    for line in text.splitlines():
        stripped = line.lstrip()
        if (stripped.startswith("append ") or stripped.startswith("linux ")
                or stripped.startswith("linuxefi ")) and token not in line:
            line = line.rstrip() + " " + token
            changed = True
        lines.append(line)
    if changed:
        path.write_text("\n".join(lines) + "\n")
        patched += 1
print(f"Patched {patched} boot menu file(s)")
PY
echo "[4/5] Rebuilding hybrid ISO while preserving El Torito boot records"
args=(-indev "$BASE_ISO" -outdev "$OUT_ISO" -map "$WORK/payload" /admin98-xcache)
while IFS= read -r -d '' cfg; do
  iso_path="/${cfg#"$WORK/iso-root/"}"
  args+=(-map "$cfg" "$iso_path")
done < <(find "$WORK/iso-root" -type f \( -name txt.cfg -o -name isolinux.cfg -o -name grub.cfg \) -print0)
args+=(-boot_image any replay -end)
xorriso "${args[@]}" >/dev/null
echo "[5/5] Verifying boot catalog and output"
xorriso -indev "$OUT_ISO" -report_el_torito plain 2>&1 | grep -E "El Torito|Boot img|Platform|Bootable" || true
test -s "$OUT_ISO"
echo "Built: $OUT_ISO"
du -h "$OUT_ISO"
