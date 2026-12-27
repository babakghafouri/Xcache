#!/bin/sh
set -eu
case "${DASHBOARD_USER:-}" in ''|*[!a-zA-Z0-9_.-]*) echo 'Invalid DASHBOARD_USER' >&2; exit 1;; esac
if [ "${#DASHBOARD_PASSWORD}" -lt 16 ] || [ "${#DASHBOARD_PASSWORD}" -gt 72 ]; then echo 'DASHBOARD_PASSWORD must be 16–72 characters' >&2; exit 1; fi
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
