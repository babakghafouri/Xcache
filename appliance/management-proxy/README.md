# Optional XCache private HTTPS management

The dashboard's existing Compose frontend remains on **127.0.0.1:8088**.
This opt-in helper adds an HTTPS-only private management listener, not a
public DNS/CDN setup, reverse proxy for cache content, or firewall change.
It does not modify the XCache cache listeners on TCP 80/443, DNS, backend,
frontend container, or existing dashboard authentication.

## Install

On the appliance, verify the dashboard is already healthy and the chosen
RFC1918 IPv4 is statically configured on a local management interface.
Choose the actual private interface address; there is deliberately no default
bind or wildcard. Only TCP 8443 on that exact IP is used.

For an explicitly accepted self-signed leaf with an IP subject alternative
name (example address, not an appliance default):

    sudo python3 appliance/management-proxy/install.py install --bind 192.168.10.50 --tls selfsigned

A new leaf is generated locally for 365 days; key and certificates remain
under /etc/xcache/management-https, never in the Git repository. The command
prints the public certificate path. Import that leaf as a trusted certificate
on the administrator's device after independently verifying its fingerprint.
Do not ignore TLS certificate warnings. The leaf is preserved on repeat
installation for the same address/mode, including frontend image replacement;
a near-expiry leaf fails closed rather than silently rotating. Explicit
remove/reinstall of the self-signed variant creates a new leaf.

For an administrator-supplied certificate with the exact private IP SAN,
prepare the fixed input directory on the appliance:

    sudo install -d -o root -g root -m 700 /etc/xcache/management-https-input

Copy the certificate/full chain to tls.crt (root-owned, not writable by
group/others) and unencrypted matching private key to tls.key (root-owned,
0600). If using a private CA, copy its public trust chain to trust.crt.
Input paths are fixed; symlinks are refused. The supplied TLS chain and
IP identity must validate under the supplied trusted CA or system trust,
and the certificate must remain valid for at least seven days.

    sudo python3 appliance/management-proxy/install.py install --bind 192.168.10.50 --tls provided

If maintenance control is enabled, add the exact HTTPS management origin
using the separate audited relay configuration workflow (when the
additional-origin support is installed):

    cd /opt/xcache-analytics/analytics
    sudo python3 appliance/configure-relay.py --add-origins https://192.168.10.50:8443

Apply the backend-only restart/recreate defined by the appliance operations
documentation so the new origin is loaded. Do not broaden the allowlist to
an entire subnet, wildcard, or untrusted domain. The TLS helper itself does
not edit that configuration or restart any dashboard service. The exact
Host header including port and original Origin are preserved. Other Host
authorities are rejected (421). Public domain TLS/Arvan configuration is
separate and not performed by this installer.

## Safety and verification

- Uses the exact immutable image ID of the installed running XCache frontend,
  not a Docker tag or remote image pull; preflight requires its only 8080
  host binding is 127.0.0.1:8088.
- Separate nginx process runs as UID/GID 101, no Docker entrypoint auth script,
  no capabilities, read-only root filesystem, bounded tmpfs, memory and PID
  limits, host-network exact private bind, no Docker socket or credentials.
  Host-network mode means the interface is reachable only if the existing
  routing/firewall permits it; configure management ACLs separately.
- TLS 1.2/1.3, explicit IP SAN and certificate/key match, no plaintext remote
  listener; authorization, Host/Origin and websocket upgrade reach the
  existing authenticated frontend unchanged. Internal relay headers from
  external clients are dropped; no access logging.
- Validates nginx configuration in a temporary container without starting a
  listener. Starts/replaces only the dedicated proxy container. HTTPS /health
  must return 200, unauthenticated root must return a login page, login redirect,
  or legacy Basic challenge (200/302/401), and protected dashboard KPI and
  appliance APIs must both return 401 without credentials, using normal TLS
  verification (no insecure bypass). Old managed container
  remains available for rollback until these checks pass. An unmanaged
  pre-existing container or unresolved rollback is refused without replacing it.
- Repeating the same active configuration is idempotent and rechecks certificate,
  live health and authentication. Changes remain serialized with a root-owned
  lock. Previous certificate generations are retained locally and should be
  cleaned by an administrator only after confirming they are no longer used.
  A failed rollback is reported rather than silently retrying. Do not alter
  the cache or other container during rollback.

Remove the optional managed proxy only:

    sudo python3 appliance/management-proxy/install.py remove

Removal preserves configuration/certificate generations for administrator
review and leaves dashboard loopback and cache services unchanged. To stop
permitted maintenance on the removed HTTPS URL, separately remove exactly
that origin from the relay configuration and recreate the backend.

## Validation

    python3 -B -m unittest discover -s appliance/management-proxy/tests -v

These tests simulate Docker and command responses; they do not touch an
existing server. TLS validation is also exercised using temporary test
certificate fixtures. The deployment itself always performs actual nginx
syntax, HTTPS certificate and auth health checks before considering the
optional proxy active.
