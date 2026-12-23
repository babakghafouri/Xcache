#!/usr/bin/env bash
set -euo pipefail

# Evidence-only Android/Google Play lab helper. It does not intercept TLS,
# install certificates, alter DNS, or claim a cache hit.
OUT="${1:-./xcache-google-play-lab}"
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
