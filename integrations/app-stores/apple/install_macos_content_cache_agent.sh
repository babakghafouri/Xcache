#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

LABEL="com.xcache.apple-content-cache-collector"
PLIST="/Library/LaunchDaemons/$LABEL.plist"
APP_DIR="/Library/Application Support/XCache/AppStore"
TOKEN_DEST="/etc/xcache/apple-content-cache.token"
OUTPUT="/var/db/xcache/apple-content-cache-latest.json"
API_BASE=""
TOKEN_SOURCE=""
UNINSTALL=0

usage() {
  cat <<'EOF'
Install the XCache Apple Content Cache telemetry LaunchDaemon.

Install:
  sudo bash install_macos_content_cache_agent.sh \
    --api-base https://xcache.example.net \
    --token-file /path/to/xcache-agent-token

Uninstall:
  sudo bash install_macos_content_cache_agent.sh --uninstall

The daemon runs the read-only Apple Metrics.db collector every 5 minutes.
It does not enable Content Caching; use configure_macos_content_cache.sh separately.
EOF
}

while (($#)); do
  case "$1" in
    --api-base) [[ $# -ge 2 ]] || { usage; exit 2; }; API_BASE="$2"; shift 2 ;;
    --token-file) [[ $# -ge 2 ]] || { usage; exit 2; }; TOKEN_SOURCE="$2"; shift 2 ;;
    --uninstall) UNINSTALL=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage; exit 2 ;;
  esac
done

[[ $EUID -eq 0 ]] || { echo "Run with sudo." >&2; exit 1; }
[[ "$(uname -s)" == "Darwin" ]] || { echo "This agent installer must run on macOS." >&2; exit 1; }

if (( UNINSTALL == 1 )); then
  launchctl bootout system "$PLIST" >/dev/null 2>&1 || true
  rm -f "$PLIST"
  echo "LaunchDaemon removed. Collector, token and evidence files were preserved."
  exit 0
fi

[[ "$API_BASE" == https://* ]] || { echo "--api-base must be an HTTPS URL." >&2; exit 2; }
[[ -f "$TOKEN_SOURCE" && -r "$TOKEN_SOURCE" ]] || { echo "A readable --token-file is required." >&2; exit 2; }
[[ -s "$TOKEN_SOURCE" ]] || { echo "Token file is empty." >&2; exit 2; }

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
COLLECTOR="$SCRIPT_DIR/collect_macos_content_cache.py"
[[ -f "$COLLECTOR" ]] || { echo "Collector script not found beside installer." >&2; exit 1; }
PYTHON="$(command -v python3 || true)"
[[ -n "$PYTHON" ]] || { echo "python3 is required on the Mac." >&2; exit 1; }

install -d -o root -g wheel -m 0755 "$APP_DIR"
install -o root -g wheel -m 0755 "$COLLECTOR" "$APP_DIR/collect_macos_content_cache.py"
install -d -o root -g wheel -m 0700 /etc/xcache
install -o root -g wheel -m 0600 "$TOKEN_SOURCE" "$TOKEN_DEST"
install -d -o root -g wheel -m 0750 /var/db/xcache
install -d -o root -g wheel -m 0750 /var/log/xcache

TEMP_PLIST="$(mktemp)"
trap 'rm -f "$TEMP_PLIST"' EXIT
/usr/bin/python3 - "$PYTHON" "$APP_DIR/collect_macos_content_cache.py" "$API_BASE" "$TOKEN_DEST" "$OUTPUT" > "$TEMP_PLIST" <<'PY'
import plistlib
import sys
python, collector, api_base, token_file, output = sys.argv[1:]
payload = {
    "Label": "com.xcache.apple-content-cache-collector",
    "ProgramArguments": [
        python, collector,
        "--window-minutes", "10",
        "--upload",
        "--output", output,
    ],
    "EnvironmentVariables": {
        "XCACHE_API_BASE": api_base,
        "XCACHE_API_TOKEN_FILE": token_file,
    },
    "RunAtLoad": True,
    "StartInterval": 300,
    "ProcessType": "Background",
    "WorkingDirectory": "/Library/Application Support/XCache/AppStore",
    "StandardOutPath": "/var/log/xcache/apple-content-cache.log",
    "StandardErrorPath": "/var/log/xcache/apple-content-cache-error.log",
}
sys.stdout.buffer.write(plistlib.dumps(payload, fmt=plistlib.FMT_XML))
PY

launchctl bootout system "$PLIST" >/dev/null 2>&1 || true
install -o root -g wheel -m 0644 "$TEMP_PLIST" "$PLIST"
plutil -lint "$PLIST"
launchctl bootstrap system "$PLIST"
launchctl kickstart -k "system/$LABEL"

echo "Apple Content Cache telemetry LaunchDaemon installed."
echo "Schedule: at load and every 300 seconds."
echo "Latest local report: $OUTPUT"
echo "Logs: /var/log/xcache/apple-content-cache*.log"
echo "To remove the daemon without deleting evidence or the token:"
echo "  sudo bash $0 --uninstall"
