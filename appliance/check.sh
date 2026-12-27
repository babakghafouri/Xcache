#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
bash -n install.sh hooks/90_xcache_tuning.sh
python3 -m py_compile bin/xcache-autotune bin/xcache-cache-profile bin/xcache-analytics-profile
