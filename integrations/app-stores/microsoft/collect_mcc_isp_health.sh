#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

CACHE_HOST=""
UPLOAD=0
API_BASE="$(printenv XCACHE_API_BASE 2>/dev/null || true)"
AGENT_ID="$(printenv XCACHE_AGENT_ID 2>/dev/null || printf 'mcc-%s' "$(hostname -s)")"

usage() {
  cat <<'EOF'
XCache Microsoft Connected Cache (ISP) health collector

Usage:
  sudo bash collect_mcc_isp_health.sh --host <cache-node-ip-or-dns> [--upload]

Run on the separately provisioned Microsoft Connected Cache for ISPs node.
The node must be provisioned by Microsoft from the Azure portal; this script does
not install MCC or create a registration key.
EOF
}

while (($#)); do
  case "$1" in
    --host)
      [[ $# -ge 2 ]] || { usage; exit 2; }
      CACHE_HOST="$2"; shift 2 ;;
    --upload)
      UPLOAD=1; shift ;;
    -h|--help)
      usage; exit 0 ;;
    *)
      echo "Unknown argument: $1" >&2; usage; exit 2 ;;
  esac
done

[[ -n "$CACHE_HOST" ]] || { usage; exit 2; }
[[ "$CACHE_HOST" =~ ^[A-Za-z0-9._:-]+$ ]] || { echo "Invalid cache host." >&2; exit 2; }
[[ "$(uname -s)" == "Linux" ]] || { echo "Run on the Microsoft Connected Cache Linux node." >&2; exit 1; }
[[ -r /etc/os-release ]] || { echo "Cannot identify operating system." >&2; exit 1; }
. /etc/os-release
[[ "$ID" == "ubuntu" && "$VERSION_ID" == "24.04" ]] || {
  echo "Microsoft Connected Cache for ISPs currently requires Ubuntu 24.04 LTS." >&2
  exit 1
}
command -v iotedge >/dev/null 2>&1 || { echo "iotedge CLI not found; provision MCC using Microsoft's portal package first." >&2; exit 1; }
command -v curl >/dev/null 2>&1 || { echo "curl is required." >&2; exit 1; }

IOTEDGE_OUTPUT="$(sudo iotedge list 2>&1)" || {
  echo "Unable to query IoT Edge modules: $IOTEDGE_OUTPUT" >&2
  exit 1
}
printf '%s\n' "$IOTEDGE_OUTPUT" | grep -Eiq '(^|[[:space:]])MCC([[:space:]]|$).*[[:space:]]running([[:space:]]|$)' \
  && MCC_RUNNING=true || MCC_RUNNING=false

TEST_URL="http://$CACHE_HOST/mscomtest/wuidt.gif?cacheHostOrigin=au.download.windowsupdate.com"
if curl --fail --silent --show-error --max-time 20 -o /dev/null "$TEST_URL"; then
  TEST_OK=true
else
  TEST_OK=false
fi

export MCC_RUNNING TEST_OK AGENT_ID
REPORT="$(python3 - <<'PY'
import datetime as dt
import json
import os
print(json.dumps({
    "provider_id": "microsoft-store",
    "agent_id": "".join(c for c in os.environ["AGENT_ID"] if c.isalnum() or c in "-_")[:64],
    "observed_at": dt.datetime.now(dt.timezone.utc).isoformat(),
    "metrics": {
        "mcc_module_running": os.environ["MCC_RUNNING"].lower() == "true",
        "mcc_test_asset_http_ok": os.environ["TEST_OK"].lower() == "true"
    }
}, indent=2))
PY
)"
printf '%s\n' "$REPORT"

if [[ "$UPLOAD" == "1" ]]; then
  [[ "$API_BASE" == https://* ]] || { echo "XCACHE_API_BASE must use HTTPS." >&2; exit 1; }
  TOKEN="$(printenv XCACHE_API_TOKEN 2>/dev/null || true)"
  [[ -n "$TOKEN" ]] || { echo "XCACHE_API_TOKEN is required." >&2; exit 1; }
  API_URL="$(printf '%s' "$API_BASE" | sed 's:/*$::')/api/v1/integrations/app-stores/telemetry"
  printf '%s' "$REPORT" | curl --fail --silent --show-error --max-time 15 \
    -H "Authorization: Bearer $TOKEN" \
    -H "Content-Type: application/json" \
    --data-binary @- \
    "$API_URL"
  echo
fi

if [[ "$MCC_RUNNING" != "true" || "$TEST_OK" != "true" ]]; then
  echo "MCC health check failed. Review iotedge list, module logs and Azure portal diagnostics." >&2
  exit 1
fi
echo "Microsoft Connected Cache module and documented test endpoint are healthy."
echo "This is an MCC health check, not yet a measured App Store byte-savings report."
