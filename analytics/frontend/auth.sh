#!/bin/sh
set -eu
case "${DASHBOARD_USER:-}" in ''|*[!a-zA-Z0-9_.-]*) echo 'Invalid DASHBOARD_USER' >&2; exit 1;; esac
setup=${DASHBOARD_SETUP_REQUIRED:-0}
case "$setup" in
    0) if [ "${#DASHBOARD_PASSWORD}" -lt 16 ] || [ "${#DASHBOARD_PASSWORD}" -gt 72 ]; then echo 'DASHBOARD_PASSWORD must be 16–72 characters' >&2; exit 1; fi ;;
    1) [ "$DASHBOARD_USER" = admin ] && [ "$DASHBOARD_PASSWORD" = xcache ] && [ "${XCACHE_DASHBOARD_BIND:-}" = 127.0.0.1 ] ||
       { echo 'Initial setup requires exact local-only installer state' >&2; exit 1; } ;;
    2) [ "$DASHBOARD_USER" = admin ] && [ "${#DASHBOARD_PASSWORD}" -ge 16 ] && [ "${#DASHBOARD_PASSWORD}" -le 72 ] && [ "${XCACHE_DASHBOARD_BIND:-}" = 127.0.0.1 ] ||
       { echo 'Initial candidate must stay local and strong' >&2; exit 1; } ;;
    *) echo 'Invalid DASHBOARD_SETUP_REQUIRED' >&2; exit 1 ;;
esac
umask 027
printf '%s\n' "$DASHBOARD_PASSWORD" | htpasswd -i -B -c /etc/nginx/dashboard.htpasswd "$DASHBOARD_USER"
chown root:nginx /etc/nginx/dashboard.htpasswd
chmod 640 /etc/nginx/dashboard.htpasswd

# Only a generated, strictly validated hexadecimal value is allowed in nginx.
# An empty relay keeps appliance operations disabled on the normal analytics stack.
relay=${XCACHE_OPS_RELAY:-}
if [ -n "$relay" ]; then
    case "$relay" in *[!0-9a-f]*) echo 'Invalid XCACHE_OPS_RELAY' >&2; exit 1;; esac
    [ "${#relay}" -eq 64 ] || { echo 'Invalid XCACHE_OPS_RELAY length' >&2; exit 1; }
fi
printf 'proxy_set_header X-XCache-Relay "%s";\n' "$relay" > /etc/nginx/xcache-ops-relay.conf
chmod 600 /etc/nginx/xcache-ops-relay.conf

# Bind session auth only to container loopback. Run without root or inherited secrets.
su-exec nginx:nginx env -i PATH=/usr/bin:/bin DASHBOARD_SETUP_REQUIRED="$setup" python3 -I -B /opt/xcache/session_auth.py &
auth_pid=$!
for _ in $(seq 1 30); do
    kill -0 "$auth_pid" 2>/dev/null || { echo "Dashboard session service exited" >&2; exit 1; }
    if wget -q -O /dev/null http://127.0.0.1:8090/health; then exit 0; fi
    sleep 1
done
echo "Dashboard session service not ready" >&2
exit 1
