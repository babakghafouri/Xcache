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

echo "[1/6] Extracting Debian 13 netboot mini ISO"
xorriso -osirrox on -indev "$BASE_ISO" -extract / "$WORK/iso-root"
chmod -R u+w "$WORK/iso-root"

echo "[2/6] Staging Admin98 installer and XCache analytics source"
cp -a "$ROOT_DIR/appliance/." "$WORK/payload/"
mkdir -p "$WORK/payload/analytics"
cp -a "$ROOT_DIR/analytics/." "$WORK/payload/analytics/"
rm -f "$WORK/payload/build-iso.sh"
tar -C "$WORK/payload" -czf "$WORK/admin98-xcache-payload.tar.gz" .
PAYLOAD_BYTES="$(stat -c '%s' "$WORK/admin98-xcache-payload.tar.gz")"
echo "Installer payload: $PAYLOAD_BYTES bytes"
if (( PAYLOAD_BYTES > 100 * 1024 * 1024 )); then
  echo "ERROR: installer payload is unexpectedly larger than 100 MiB" >&2
  exit 1
fi

echo "[3/6] Embedding preseed and appliance payload into Debian installer initrd"
python3 - "$WORK/iso-root" "$ROOT_DIR/appliance/preseed.cfg" "$WORK/admin98-xcache-payload.tar.gz" "$WORK/initrd-paths.txt" <<'PY'
from pathlib import Path
import gzip
import re
import sys

root, preseed_path, payload_path, list_path = map(Path, sys.argv[1:])
preseed = preseed_path.read_bytes()
payload = payload_path.read_bytes()

def cpio_entry(name: str, data: bytes, ino: int) -> bytes:
    name_b = name.encode("ascii") + b"\\0"
    fields = [ino, 0o100644, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(name_b), 0]
    header = b"070701" + b"".join(f"{v:08x}".encode("ascii") for v in fields)
    out = header + name_b
    out += b"\\0" * ((-len(out)) % 4)
    out += data
    out += b"\\0" * ((-len(out)) % 4)
    return out

def cpio_archive(entries) -> bytes:
    out = bytearray()
    for ino, (name, data) in enumerate(entries, start=1):
        out.extend(cpio_entry(name, data, ino))
    out.extend(cpio_entry("TRAILER!!!", b"", len(entries) + 1))
    return bytes(out)

def cpio_names(raw: bytes):
    names = set()
    pos = 0
    while pos + 110 <= len(raw):
        if raw[pos:pos+6] != b"070701":
            nxt = raw.find(b"070701", pos + 1)
            if nxt < 0:
                break
            pos = nxt
        try:
            values = [int(raw[pos+6+i*8:pos+14+i*8], 16) for i in range(13)]
            filesize, namesize = values[6], values[11]
            name_start = pos + 110
            name_end = name_start + namesize
            name = raw[name_start:name_end-1].decode("utf-8", "replace")
            data_start = (name_end + 3) & ~3
            data_end = data_start + filesize
            pos = (data_end + 3) & ~3
            if name == "TRAILER!!!":
                continue
            names.add(name)
        except (ValueError, IndexError):
            break
    return names

# The official mini.iso is a netboot installer. Its installer does not rely on
# mounting the ISO as /cdrom, so both the preseed and payload are put in initrd.
candidates = []
for path in root.rglob("*"):
    if not path.is_file() or path.name.lower() not in {"initrd.gz", "initrd"}:
        continue
    try:
        data = path.read_bytes()
        if data[:2] == b"\\x1f\\x8b":
            candidates.append((path, data))
    except OSError:
        pass

if not candidates:
    raise SystemExit("ERROR: no gzip-compressed Debian installer initrd.gz/initrd found")

archive = cpio_archive([
    ("preseed.cfg", preseed),
    ("admin98-xcache-payload.tar.gz", payload),
])
updated = []
for path, compressed in candidates:
    try:
        raw = gzip.decompress(compressed)
    except OSError as exc:
        raise SystemExit(f"ERROR: cannot decompress installer initrd {path}: {exc}")
    rebuilt = gzip.compress(raw + archive, compresslevel=9, mtime=0)
    # Verify the exact bytes and both root-level cpio entries before writing.
    names = cpio_names(gzip.decompress(rebuilt))
    if "preseed.cfg" not in names or "admin98-xcache-payload.tar.gz" not in names:
        raise SystemExit(f"ERROR: initrd verification failed for {path}")
    path.write_bytes(rebuilt)
    updated.append(path.relative_to(root).as_posix())

if not updated:
    raise SystemExit("ERROR: no installer initrd was modified")
Path(list_path).write_text("\\n".join(updated) + "\\n")
print("Embedded into initrd(s): " + ", ".join(updated))
print(f"Embedded preseed: {len(preseed)} bytes; payload: {len(payload)} bytes")
PY

echo "[4/6] Removing unsupported CD-ROM preseed boot parameters"
python3 - "$WORK/iso-root" <<'PY'
from pathlib import Path
import re
import sys
root = Path(sys.argv[1])
changed = 0
for path in root.rglob("*"):
    if not path.is_file() or path.name.lower() not in {"txt.cfg", "isolinux.cfg", "grub.cfg"}:
        continue
    try:
        original = path.read_text()
    except (UnicodeDecodeError, OSError):
        continue
    updated = re.sub(r"\\s+preseed/file=\\S+", "", original)
    if updated != original:
        path.write_text(updated)
        changed += 1
print(f"Removed stale CD-ROM preseed references from {changed} boot menu file(s)")
PY

echo "[5/6] Rebuilding hybrid ISO while preserving El Torito boot records"
args=(-indev "$BASE_ISO" -outdev "$OUT_ISO"
      -map "$WORK/payload" /admin98-xcache)
while IFS= read -r rel; do
  [[ -n "$rel" ]] || continue
  args+=(-map "$WORK/iso-root/$rel" "/$rel")
done < "$WORK/initrd-paths.txt"
while IFS= read -r -d '' cfg; do
  rel="${cfg#"$WORK/iso-root/"}"
  args+=(-map "$cfg" "/$rel")
done < <(find "$WORK/iso-root" -type f \\( -name txt.cfg -o -name isolinux.cfg -o -name grub.cfg \\) -print0)
args+=(-boot_image any replay -end)
xorriso "${args[@]}" >/dev/null

echo "[6/6] Verifying embedded preseed/payload and boot catalog from final ISO"
mkdir -p "$WORK/verified-iso"
xorriso -osirrox on -indev "$OUT_ISO" -extract / "$WORK/verified-iso" >/dev/null
python3 - "$WORK/verified-iso" "$WORK/initrd-paths.txt" "$ROOT_DIR/appliance/preseed.cfg" "$WORK/admin98-xcache-payload.tar.gz" <<'PY'
from pathlib import Path
import gzip
import sys

root, list_path, preseed_path, payload_path = map(Path, sys.argv[1:])
expected_preseed = preseed_path.read_bytes()
expected_payload = payload_path.read_bytes()

def cpio_files(raw: bytes):
    files = {}
    pos = 0
    while pos + 110 <= len(raw):
        if raw[pos:pos+6] != b"070701":
            nxt = raw.find(b"070701", pos + 1)
            if nxt < 0:
                break
            pos = nxt
        try:
            v = [int(raw[pos+6+i*8:pos+14+i*8], 16) for i in range(13)]
            size, namesize = v[6], v[11]
            ns, ne = pos + 110, pos + 110 + namesize
            name = raw[ns:ne-1].decode("utf-8", "replace")
            ds = (ne + 3) & ~3
            de = ds + size
            pos = (de + 3) & ~3
            if name != "TRAILER!!!":
                files[name] = raw[ds:de]
        except (ValueError, IndexError):
            break
    return files

paths = [x for x in list_path.read_text().splitlines() if x]
if not paths:
    raise SystemExit("ERROR: initrd verification list is empty")
for rel in paths:
    initrd = root / rel
    files = cpio_files(gzip.decompress(initrd.read_bytes()))
    if files.get("preseed.cfg") != expected_preseed:
        raise SystemExit(f"ERROR: embedded preseed mismatch in /{rel}")
    if files.get("admin98-xcache-payload.tar.gz") != expected_payload:
        raise SystemExit(f"ERROR: embedded payload mismatch in /{rel}")
print("Verified exact preseed.cfg and appliance payload in: " + ", ".join(paths))
PY
xorriso -indev "$OUT_ISO" -report_el_torito plain > "$WORK/eltorito.txt" 2>&1
grep -qi 'El Torito' "$WORK/eltorito.txt" || {
  echo "ERROR: El Torito boot catalog not detected" >&2; exit 1;
}
test -s "$OUT_ISO"
sha256sum "$OUT_ISO"
cat "$WORK/eltorito.txt"
echo "Built: $OUT_ISO"
du -h "$OUT_ISO"
