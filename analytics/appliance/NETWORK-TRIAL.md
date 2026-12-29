# Network Settings: timed web trials (opt-in)

The default remains read-only/validated preview. The source now includes a gated
web execution path for a single installer-owned Netplan YAML with a uniquely
identified physical primary Ethernet and one IPv4 default route. It preserves
MAC/set-name, unrelated NICs, DHCPv6 and the legacy Ubuntu installer
`dhcp4-overrides: {use-dns: false}` / `dhcp6-overrides: {use-dns: false}` flags.
Existing custom DHCP DNS can be edited without flattening those flags.
Complex topologies, multiple configuration files, cloud-init, incompatible
runtime/configuration, unknown origins and unsupported settings are refused.
The DHCP trial requires a reservation for the existing address; unexpected
lease addresses fail and restore the original configuration.

## Before enrollment

Use an isolated VM with a snapshot covering the system disk and independent
hypervisor console; verify trial expiry and boot recovery by actually losing
the management connection. Provision the **direct** target HTTPS IP origin,
proxy/listener binding, a trusted TLS certificate with the target IP SAN and
the exact additional management origin in `XCACHE_OPS_ORIGINS`. Do not bypass
certificate checks. Check Docker published addresses, NAT, routing, firewall,
DHCP reservation, cache DNS mapping and guard health. The helper does not
rewrite these external dependencies. A public reverse-proxy hostname is not
proof that a new host IP works. Do not enroll production until these
prerequisites and both adaptive and legacy runtime tests pass.

Install/enable the existing boot recovery service with the reviewed
`appliance/console/install-network-recovery.sh --install` after installing the
matching helper. Root then deliberately creates a root-owned regular file
(mode 0600, trusted parents), `/etc/xcache/network-web-apply-approved.json`,
using a **reviewed target** like this documentation-only example:

```json
{"schema":1,"origin":"https://192.0.2.20:8443","out_of_band_verified":true}
```

This is not an installer default. Never create it just because the user opened
an admin page. Confirm from a new direct HTTPS connection at the enrolled IP.
The source honors existing authentication and exact origin checks. It does not
automatically change an Arvan reverse proxy, certificates, router, cache port
bindings or production credentials.

## Timed trial

Preview validates using Netplan generation in a disposable root. The host
agent issues a one-use actor-bound nonce; applying requires typed APPLY.
The host agent's existing sandbox is unchanged. For the two reviewed web
transitions only, PID 1 starts the fixed root helper as a short constrained
one-shot service with a writable `/etc/netplan`, private temporary directory,
no NET_ADMIN capability, and bounded stdin/stdout. Read-only status/preview
still run inside the ordinary agent sandbox. Root helper deployment and boot
recovery unit installation are required; never relax the main agent sandbox.
The helper rechecks exact source bytes, candidate fingerprint and live
network, writes a durable original-config marker, and arms an independent
180-second rollback timer before scheduling the worker. The worker applies
Netplan, checks actual address/gateway/DNS and management connectivity, and
only then makes a KEEP token available through the enrolled HTTPS origin.
Open that direct address in a new tab, sign in, reopen Network Settings and
type KEEP. If the browser loses connectivity, the worker fails, the token
expires, or the host reboots without confirmation, the original YAML is
restored by timer/boot recovery. Never retry an unacknowledged apply until
actual status is checked. The rollback marker is retained on recovery failure
or external file mutation for a local operator. No other host mutations are
accepted through the agent while recovery is pending.

CI fixtures test the policy and rollback logic; the offline Ubuntu Netplan
generator validates YAML with the real executable. These do not prove a
production connection-loss rehearsal. Actual runtime trial and rollback on a
disposable VM, including TLS and cache-service health, remain prerequisites
for live enrollment.
