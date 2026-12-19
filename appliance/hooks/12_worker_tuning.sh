#!/bin/bash
set -euo pipefail
CONF="/etc/nginx/nginx.conf"
echo "Applying Admin98 Nginx worker tuning"
sed -i '/^events[[:space:]]*{/,/^}/ s/worker_connections[[:space:]][0-9][0-9]*;/worker_connections 16384;/' "$CONF"
grep -A 8 '^events {' "$CONF" | grep -q 'worker_connections 16384;'
grep -A 8 '^events {' "$CONF" | grep -q 'multi_accept on;'
grep -A 8 '^events {' "$CONF" | grep -q 'use epoll;'
if grep -Eq '^[[:space:]]*thread_pool[[:space:]]+default[[:space:]]' "$CONF"; then
  sed -i -E 's/^[[:space:]]*thread_pool[[:space:]]+default[[:space:]].*;/thread_pool default threads=16 max_queue=65536;/' "$CONF"
else
  sed -i '/^events[[:space:]]*{/i thread_pool default threads=16 max_queue=65536;' "$CONF"
fi
grep -q '^thread_pool default threads=16 max_queue=65536;' "$CONF"
for conf in /etc/nginx/sites-available/cache.conf.d/10_root.conf /etc/nginx/sites-available/upstream.conf.d/10_resolver.conf /etc/nginx/stream-available/10_sni.conf; do
  if [ -f "$conf" ]; then
    sed -i 's|resolver 1.1.1.1 8.8.8.8 ipv6=off;|resolver 127.0.0.11 ipv6=off;|' "$conf"
  fi
done
for conf in /etc/nginx/sites-available/10_cache.conf /etc/nginx/stream-available/10_sni.conf; do
  if [ -f "$conf" ]; then
    sed -i -e 's|access_log /data/logs/access.log cachelog;|access_log /data/logs/access.log cachelog buffer=256k flush=1s;|' -e 's|access_log /data/logs/stream-access.log stream_basic;|access_log /data/logs/stream-access.log stream_basic buffer=256k flush=1s;|' "$conf"
  fi
done
echo "Admin98 Nginx tuning applied"
