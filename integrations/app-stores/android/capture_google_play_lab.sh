#!/usr/bin/env bash
set -euo pipefail

# Evidence-only Android/Google Play lab helper. It does not intercept TLS,
# install certificates, alter DNS, or claim a cache hit.
OUT="./xcache-google-play-lab"
UPLOAD=0
for arg in "$@"; do
  if [[ "$arg" == "--upload" ]]; then UPLOAD=1; else OUT="$arg"; fi
done
ADB="${ADB:-adb}"
mkdir -p "$OUT"

command -v "$ADB" >/dev/null 2>&1 || { echo "adb not found" >&2; exit 1; }
DEVICE="$("$ADB" devices | awk 'NR>1 && $2=="device" {print $1; exit}')"
[[ -n "$DEVICE" ]] || { echo "No authorized Android emulator/device found" >&2; exit 1; }

"$ADB" -s "$DEVICE" shell pm path com.android.vending >/dev/null 2>&1 || {
  echo "Google Play Store package com.android.vending is not present on the selected device." >&2
  exit 1
}

{
  echo "device=$DEVICE"
  echo "observed_at=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "build_fingerprint=$("$ADB" -s "$DEVICE" shell getprop ro.build.fingerprint | tr -d '\r')"
  echo "android_release=$("$ADB" -s "$DEVICE" shell getprop ro.build.version.release | tr -d '\r')"
  echo "play_store_package:"
  "$ADB" -s "$DEVICE" shell dumpsys package com.android.vending | grep -E 'versionName=|versionCode=' | head -n 4 || true
} > "$OUT/device-info.txt"

"$ADB" -s "$DEVICE" shell dumpsys netstats > "$OUT/netstats.txt"
"$ADB" -s "$DEVICE" shell dumpsys package com.android.vending > "$OUT/play-store-package.txt"
sha256sum "$OUT"/*.txt > "$OUT/SHA256SUMS"
cat <<EOF
Evidence captured in: $OUT
This is device/network diagnostic evidence only. Android netstats may include shared
system download traffic and does not prove Google Play bytes were served from XCache.
A payload-cache hit requires independent cache-engine byte/hit counters and successful
normal package signature verification.
EOF

if [[ "$UPLOAD" == "1" ]]; then
  [[ "${XCACHE_API_BASE:-}" == https://* ]] || { echo "XCACHE_API_BASE must use HTTPS" >&2; exit 1; }
  [[ -n "${XCACHE_API_TOKEN:-}" ]] || { echo "XCACHE_API_TOKEN is required" >&2; exit 1; }
  PLAY_PRESENT=true
  GMS_PRESENT=false
  EMULATOR=false
  if "$ADB" -s "$DEVICE" shell pm path com.google.android.gms >/dev/null 2>&1; then GMS_PRESENT=true; fi
  if [[ "$("$ADB" -s "$DEVICE" shell getprop ro.kernel.qemu | tr -d '\\r')" == "1" ]]; then EMULATOR=true; fi
  python3 - "$DEVICE" "$PLAY_PRESENT" "$GMS_PRESENT" "$EMULATOR" <<'PY' | curl --fail --silent --show-error --max-time 15 \
    -H "Authorization: Bearer ${XCACHE_API_TOKEN}" \
    -H "Content-Type: application/json" \
    --data-binary @- "${XCACHE_API_BASE%/}/api/v1/integrations/app-stores/telemetry"
import datetime as dt
import json
import sys
device, play, gms, emulator = sys.argv[1:]
print(json.dumps({
    "provider_id": "google-play",
    "agent_id": "android-" + "".join(c for c in device if c.isalnum() or c in "-_")[:48],
    "observed_at": dt.datetime.now(dt.timezone.utc).isoformat(),
    "metrics": {
        "play_store_present": play.lower() == "true",
        "google_services_present": gms.lower() == "true",
        "android_emulator": emulator.lower() == "true"
    }
}))
PY
fi
