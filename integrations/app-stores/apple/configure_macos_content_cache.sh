#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

PLIST="/Library/Preferences/com.apple.AssetCache.plist"
BACKUP_DIR="/var/db/xcache-apple-content-cache-backups"
UTIL="$(command -v AssetCacheManagerUtil || true)"
MODE="configure"
CACHE_LIMIT_GB=""
ACTIVATE=0

usage() {
  cat <<'EOF'
XCache Apple Content Cache bootstrap (macOS)

Configure:
  sudo bash configure_macos_content_cache.sh --cache-limit-gb 500 [--activate]

Rollback:
  sudo bash configure_macos_content_cache.sh --rollback BACKUP_PLIST

This script only configures Apple's documented Content Caching settings.
It does not install certificates, intercept TLS, change DNS, or proxy traffic.
Without --activate, it performs a dry-run and makes no changes.
EOF
}

while (($#)); do
  case "$1" in
    --cache-limit-gb)
      [[ $# -ge 2 ]] || { usage; exit 2; }
      CACHE_LIMIT_GB="$2"; shift 2 ;;
    --activate)
      ACTIVATE=1; shift ;;
    --rollback)
      [[ $# -ge 2 ]] || { usage; exit 2; }
      MODE="rollback"; ROLLBACK_FILE="$2"; shift 2 ;;
    -h|--help)
      usage; exit 0 ;;
    *)
      echo "Unknown argument: $1" >&2; usage; exit 2 ;;
  esac
done

[[ $EUID -eq 0 ]] || { echo "Run with sudo." >&2; exit 1; }
[[ "$(uname -s)" == "Darwin" ]] || { echo "This installer must run on macOS." >&2; exit 1; }
[[ -n "$UTIL" ]] || { echo "AssetCacheManagerUtil is unavailable on this macOS host." >&2; exit 1; }

if [[ "$MODE" == "rollback" ]]; then
  [[ -f "$ROLLBACK_FILE" ]] || { echo "Backup file not found: $ROLLBACK_FILE" >&2; exit 1; }
  cp -p "$ROLLBACK_FILE" "$PLIST"
  "$UTIL" reloadSettings
  echo "Restored Apple Content Caching preferences from $ROLLBACK_FILE."
  echo "Current status:"
  "$UTIL" status
  exit 0
fi

[[ "$CACHE_LIMIT_GB" =~ ^[1-9][0-9]{0,5}$ ]] || {
  echo "--cache-limit-gb must be a positive integer (1..999999)." >&2
  usage; exit 2;
}
CACHE_LIMIT_BYTES=$((CACHE_LIMIT_GB * 1024 * 1024 * 1024))

if ! id _assetcache >/dev/null 2>&1; then
  echo "The _assetcache service account is not present. Enable Content Caching once in System Settings, then rerun." >&2
  exit 1
fi

echo "Apple Content Caching preflight"
echo "macOS: $(sw_vers -productVersion)"
echo "Cache limit: $CACHE_LIMIT_GB GiB ($CACHE_LIMIT_BYTES bytes)"
echo "Current settings:"
"$UTIL" settings || true
echo "Current status:"
"$UTIL" status || true

if (( ACTIVATE == 0 )); then
  cat <<EOF

DRY RUN ONLY. No changes were made.
To apply the documented shared-content cache settings and activate Apple's service:
  sudo bash "$0" --cache-limit-gb $CACHE_LIMIT_GB --activate

The script preserves the previous plist before changing settings.
The default Apple cache data path remains in use. If you need a separate data volume,
select it in System Settings > General > Sharing > Content Caching > Options before
production use; do not move a live cache directory manually.
EOF
  exit 0
fi

CAN_ACTIVATE="$("$UTIL" canActivate 2>&1)" || {
  echo "Apple reports that Content Caching cannot be activated: $CAN_ACTIVATE" >&2
  exit 1
}
if ! printf '%s' "$CAN_ACTIVATE" | grep -Eiq '(^|[^[:alpha:]])(true|yes)([^[:alpha:]]|$)|^[[:space:]]*1[[:space:]]*
echo "canActivate: $CAN_ACTIVATE"

install -d -o root -g wheel -m 0700 "$BACKUP_DIR"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_FILE="$BACKUP_DIR/com.apple.AssetCache.$STAMP.plist"
[[ -f "$PLIST" ]] || {
  echo "Apple Content Caching preferences do not exist yet. Enable the service once in System Settings, then rerun." >&2
  exit 1
}
cp -p "$PLIST" "$BACKUP_FILE"
chmod 0600 "$BACKUP_FILE"

# These are documented Apple Content Caching keys. Keep personal iCloud
# caching off on a shared ISP cache while allowing shared app/update content.
sudo -u _assetcache /usr/bin/defaults write "$PLIST" AllowSharedCaching -bool true
sudo -u _assetcache /usr/bin/defaults write "$PLIST" AllowPersonalCaching -bool false
sudo -u _assetcache /usr/bin/defaults write "$PLIST" CacheLimit -int "$CACHE_LIMIT_BYTES"

"$UTIL" reloadSettings
"$UTIL" activate

sleep 2
ACTIVATED="$("$UTIL" isActivated 2>&1)" || {
  echo "Could not verify activation. Roll back with:" >&2
  echo "  sudo bash $0 --rollback $BACKUP_FILE" >&2
  exit 1
}
if ! printf '%s' "$ACTIVATED" | grep -Eiq '(^|[^[:alpha:]])(true|yes|activated)([^[:alpha:]]|$)|^[[:space:]]*1[[:space:]]*

echo "Apple Content Caching is active."
echo "Backup: $BACKUP_FILE"
echo "Verify in Activity Monitor > Cache and with the XCache read-only collector."
"$UTIL" status
; then
  echo "Apple reports Content Caching cannot be activated: $CAN_ACTIVATE" >&2
  exit 1
fi
echo "canActivate: $CAN_ACTIVATE"

install -d -o root -g wheel -m 0700 "$BACKUP_DIR"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_FILE="$BACKUP_DIR/com.apple.AssetCache.$STAMP.plist"
[[ -f "$PLIST" ]] || {
  echo "Apple Content Caching preferences do not exist yet. Enable the service once in System Settings, then rerun." >&2
  exit 1
}
cp -p "$PLIST" "$BACKUP_FILE"
chmod 0600 "$BACKUP_FILE"

# These are documented Apple Content Caching keys. Keep personal iCloud
# caching off on a shared ISP cache while allowing shared app/update content.
sudo -u _assetcache /usr/bin/defaults write "$PLIST" AllowSharedCaching -bool true
sudo -u _assetcache /usr/bin/defaults write "$PLIST" AllowPersonalCaching -bool false
sudo -u _assetcache /usr/bin/defaults write "$PLIST" CacheLimit -int "$CACHE_LIMIT_BYTES"

"$UTIL" reloadSettings
"$UTIL" activate

sleep 2
ACTIVATED="$("$UTIL" isActivated 2>&1)" || {
  echo "Could not verify activation. Roll back with:" >&2
  echo "  sudo bash $0 --rollback $BACKUP_FILE" >&2
  exit 1
}
case "$(printf '%s' "$ACTIVATED" | tr '[:upper:]' '[:lower:]')" in
  true|yes|1|activated|"is activated") ;;
  *)
    echo "Apple Content Caching did not report an active state: $ACTIVATED" >&2
    echo "Rollback: sudo bash $0 --rollback $BACKUP_FILE" >&2
    exit 1
    ;;
esac

echo "Apple Content Caching is active."
echo "Backup: $BACKUP_FILE"
echo "Verify in Activity Monitor > Cache and with the XCache read-only collector."
"$UTIL" status
; then
  echo "Apple Content Caching did not report an active state: $ACTIVATED" >&2
  echo "Rollback: sudo bash $0 --rollback $BACKUP_FILE" >&2
  exit 1
fi

echo "Apple Content Caching is active."
echo "Backup: $BACKUP_FILE"
echo "Verify in Activity Monitor > Cache and with the XCache read-only collector."
"$UTIL" status
; then
  echo "Apple reports Content Caching cannot be activated: $CAN_ACTIVATE" >&2
  exit 1
fi
echo "canActivate: $CAN_ACTIVATE"

install -d -o root -g wheel -m 0700 "$BACKUP_DIR"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_FILE="$BACKUP_DIR/com.apple.AssetCache.$STAMP.plist"
[[ -f "$PLIST" ]] || {
  echo "Apple Content Caching preferences do not exist yet. Enable the service once in System Settings, then rerun." >&2
  exit 1
}
cp -p "$PLIST" "$BACKUP_FILE"
chmod 0600 "$BACKUP_FILE"

# These are documented Apple Content Caching keys. Keep personal iCloud
# caching off on a shared ISP cache while allowing shared app/update content.
sudo -u _assetcache /usr/bin/defaults write "$PLIST" AllowSharedCaching -bool true
sudo -u _assetcache /usr/bin/defaults write "$PLIST" AllowPersonalCaching -bool false
sudo -u _assetcache /usr/bin/defaults write "$PLIST" CacheLimit -int "$CACHE_LIMIT_BYTES"

"$UTIL" reloadSettings
"$UTIL" activate

sleep 2
ACTIVATED="$("$UTIL" isActivated 2>&1)" || {
  echo "Could not verify activation. Roll back with:" >&2
  echo "  sudo bash $0 --rollback $BACKUP_FILE" >&2
  exit 1
}
case "$(printf '%s' "$ACTIVATED" | tr '[:upper:]' '[:lower:]')" in
  true|yes|1|activated|"is activated") ;;
  *)
    echo "Apple Content Caching did not report an active state: $ACTIVATED" >&2
    echo "Rollback: sudo bash $0 --rollback $BACKUP_FILE" >&2
    exit 1
    ;;
esac

echo "Apple Content Caching is active."
echo "Backup: $BACKUP_FILE"
echo "Verify in Activity Monitor > Cache and with the XCache read-only collector."
"$UTIL" status
