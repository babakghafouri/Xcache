# XCache Console

Optional keyboard-driven terminal user interface for the XCache adaptive
appliance. It uses Python 3's standard-library curses module, not a web or
SSH proxy. The green/white status view displays a numbered, boxed menu,
aligned service/container status tables, and resource bars for CPU load,
RAM and enrolled XFS capacity. Running/Healthy is green, Active blue/cyan,
Stopped/Failed red, and transitions amber; textual labels also convey status.
CPU is one-minute load normalized by logical CPUs, not utilization; values
over 100% indicate excess load. Unknown measurements show as unavailable.
The single-column dashboard shows resource and numbered menu panels at 60
columns by 24 rows; taller terminals (38 rows) also show the full status table.
Smaller windows show a compact menu down to 46 columns by 12 rows. BBR and fq
status, RAM/swap and sample time reflect the host readings on refresh. It can
show bounded, credential-redacted cache/Analytics/maintenance/kernel journals.

## Install on an approved appliance

Review the exact tested commit first. From its checked-out repository:

```bash
sudo bash appliance/console/install.sh --install
```

This enables automatic launch for **root** on interactive Bash SSH logins.
To also enable a named, existing local operator account:

```bash
sudo bash appliance/console/install.sh --install xcache
```

An operator without root privileges can view accessible status/logs but cannot
change services from the console. To administer using the host's existing
sudo policy, exit to the shell and run `sudo /usr/local/sbin/xcache-console`.
The installer does not grant passwordless sudo, modify sshd, expose a port, set
a login shell, change any container, or restart/reboot the server.

Reconnect to the appliance using an interactive SSH terminal (PuTTY is fine).
The console launches from a managed Bash profile hook, not a forced command.
The hook checks interactive shell flags, SSH TTY and stdin/stdout TTY, TERM,
selected account and a launch-once guard, and returns to a normal shell when
the console exits. Noninteractive commands, SCP/SFTP, forced commands, and
non-SSH sessions do not launch the console. **Q or Esc** exits at the main
menu; run `/usr/local/sbin/xcache-console` to open it again. For a one-time
bypass, set `XCACHE_NO_TUI=1` before sourcing the hook; the console never
replaces/execs the normal shell. If the terminal is too small, enlarge it.

## Controls

- `1`: read-only status details.
- `2`: choose a log, scroll with arrow/PgUp/PgDn, refresh with R.
- `3`: choose a fixed, named service restart. Type **RESTART** to confirm.
- `4`: reboot the appliance. Type **REBOOT** to confirm. Only perform this in
  an approved maintenance window. The SSH session normally disconnects.
- `5`: open Storage Manager (enrolled-volume growth and independent disk preflight; see below).
- `6`: change the dashboard password using hidden entry and current-password verification.
- `7`: return to the existing authenticated Linux SSH shell.
- `8`: Network settings: inspect the primary interface, current IPv4/prefix, gateway and DNS; preview DHCP/static.
- `R`: refresh live resource/service state. `Q`: return to the shell.

An accepted systemd restart/reboot request is **queued in systemd**, not a completion
claim. Named Analytics container restarts run the fixed Docker restart command
and report only its exit result; health still requires verification. Refresh to verify actual state; the console does not imply a failed or
unavailable service is healthy. Cache restart coordinates the cache and
Analytics service units. Actions require effective UID 0; no arbitrary
commands, disk formatting, credential access, or DNS cutover are exposed.
Log views are limited to fixed paths/units, 80 lines and 64 KiB of collected
output; query strings/control characters and credential-like lines are
suppressed. Private network information may still appear in administrator
logs, so keep the console private.

## Rollback

```bash
sudo bash appliance/console/install.sh --uninstall
```

Only its managed login files are removed. The shared dashboard password and network helpers remain installed because web Maintenance can also use them. Existing shell startup configuration,
SSH service, sudo policy, analytics, cache objects and database stay intact.
If an existing unmanaged target/profile/configuration file conflicts, the
installer refuses to overwrite it. No reboot is needed for either workflow.

## Tests

```bash
bash -n appliance/console/install.sh
bash -n appliance/console/login.sh
python3 -B -m unittest discover -s appliance/console/tests -v
```

The tests cover root gating and literal operation allowlist, confirmation
cancellation, failed/unknown service state, mounted-disk gate, bounded log
output, redaction, noninteractive shell guard, a real pseudo-terminal curses
session (full, compact and tiny terminal dimensions), real resource labels
and color escape sequences, and an isolated profile-hook fixture returning to shell. Tests never
restart a real service or reboot a machine. Pilot login on the approved
Ubuntu VM remains a separate deployment check.


## Storage Manager (key 5)

The Storage menu now distinguishes the two different hypervisor operations:

1. **Storage status**: lists whole disks only, labels the system/EFI disk
   **PROTECTED**, and identifies the existing XCache objects volume. An
   additional disk is explicitly marked **NOT assigned**.
2. **Expand current cache disk** (**supported**): in ESXi Edit Settings,
   increase the capacity of the existing cache VMDK (not the boot disk or a
   new virtual disk). After Linux sees the increased device size, select this
   number. The menu compares the real XFS data geometry (block count and
   block size), not statvfs usable bytes, with the backing device, so XFS
   metadata overhead alone cannot trigger a false growth prompt. A typed
   UUID is requested only when meaningful new backing capacity is detected.
   The preview verifies the mounted UUID against enrollment and on-disk
   metadata, rejects duplicate UUIDs, root or read-only/multiply mounted
   devices and unsupported layouts, and re-verifies identity before acting.
   Pressing Enter cancels normally. Growth briefly restarts cache and
   analytics, preserves cached files, and recalculates the cache limit/index
   from actual capacity and RAM. It cannot be reversed by shrinking XFS.
   If a command fails or times out, inspect state before retrying.
3. **Check new disk for adding** (**read-only**): in ESXi Add New Device,
   add a separate virtual Hard Disk with intended size, then refresh this
   option. It shows a numbered list of eligible unused candidates only,
   with exact stable identifier, device size, existing data size and
   capacity reserve. System/EFI and the current cache disk are never listed
   as candidates. Other blocked devices are counted but hidden. No manual
   device path entry is accepted. A candidate is NOT enrolled, formatted or
   mounted by this release: a separate disk requires the migration below.
4. **Remove/shrink guidance** (**read-only**): XFS cannot shrink; never
   detach the current objects disk or remove a disk currently holding
   cache data. Future removal needs validated evacuation, capacity checks,
   rollback and specific approval. There is deliberately no removal executor.

The supported current layout is one explicitly enrolled whole-disk XFS
filesystem. Internal mount paths remain unchanged; operator text shows
XCache objects volume, including sanitized errors. The menu is also available
as `sudo /usr/local/sbin/xcache-storage` in an interactive terminal.

### Independent-disk roadmap

XFS grows into free blocks on its existing block device; it cannot absorb a
second independent filesystem. The pilot has an existing whole-disk XFS
volume, not an expandable LVM filesystem. Calling pvcreate on that existing
disk would destroy its contents and is explicitly prohibited. A second disk
requires deliberate storage architecture work.

A conservative multi-volume design would keep the original XFS filesystem,
mount path and Nginx cache zone unchanged. New dedicated XFS volumes would
have individually enrolled UUIDs, mounts, size limits and cache zones.
Existing services would keep their original cache placement; new service
groups could be assigned deterministically to new zones, with a durable
mapping persisted independently of changing disk counts. This preserves
existing object lookup and bytes, though capacity for an already assigned
service does not automatically expand across volumes. Changing hash weights
or modulus to include a new disk can cause avoidable misses for existing
objects; it is not transparent expansion.

Before implementing enrollment, require a root agent with read-only
inventory and bounded preview, stable device identifier, exact size,
duplicate UUID/holder/partition/root ancestry/mount checks, and independently
verified no-signature evidence (wipefs --no-act and blkid -p). Explicit
typed device identity confirmation, a config rollback point, mount-by-UUID
verification and fail-closed cache service dependencies are mandatory.
No formatting or mounting based on a UI-supplied path. Existing volumes
must never be reformatted; disallow automatically adopting a device with
unknown metadata or active holders. Test failed mounts, reboots, duplicate
UUIDs, untrusted requests, concurrent enrollment, unchanged HITs on old
services, successful HITs on the new zone, per-zone memory budgeting, and
rollbacks on isolated virtual disks before exposing the operation in the web
or terminal UI. For transparent expansion of the existing zone, an alternative
is to migrate to LVM using verified offline copy and a tested recovery plan
before changing the old device; do not in-place initialize the old XFS disk.

References:
- [Red Hat: increasing XFS filesystem size](https://docs.redhat.com/en/documentation/red_hat_enterprise_linux/10/html/managing_file_systems/increasing-the-size-of-an-xfs-file-system)
- [NGINX proxy cache configuration](https://nginx.org/en/docs/http/ngx_http_proxy_module.html#proxy_cache_path)
- [NGINX cache placement strategies](https://blog.nginx.org/blog/cache-placement-strategies-nginx-plus)

The root Storage screen additionally runs independent-disk migration preflight.
It rejects mounted, partitioned, removable, read-only, holder-backed or
unidentifiable devices; verifies the kernel block identity, persistent
/dev/disk/by-id identifier, blockdev size, and absence of detectable signatures
using two independent probes; and checks whether the existing live data can
fit with a conservative reserve. This is informational only: absence of a
detected signature is not proof a disk is disposable, and no LVM creation,
copy, mount switch or reclaim executor is installed. A migration rehearsal
must verify the full stopped-writer tree, metadata and checksums, stable
persistent mount/UUID, cache HIT, reboot, and rollback with the old disk
intact; source PV initialization remains a separate irreversible operation
requiring separate exact authorization after successful migration.


## Dashboard password (key 6)

The root-only shared helper `/usr/local/sbin/xcache-dashboard-password --interactive`
prompts for the **current dashboard password**, the new password twice (input
hidden), then typed CHANGE confirmation. This is not a Linux/SSH credential.
Use 16–72 ASCII letters/digits or the safe punctuation `._~!@%+=,:/-` to avoid
ambiguity in the Compose dotenv file. An already logged-in nonroot operator
can use the existing sudo policy, not a new passwordless privilege.

The helper validates the root-owned private environment file, exact running
Compose project and layers, health and current active password hash. It uses
a shared filesystem lock, updates the password line atomically, and recreates
**only the frontend** without building/pulling or restarting cache/collector/
backend/database. It verifies the new active bcrypt hash and rejection of the
old credential. On failure it restores the prior protected configuration and
recreates/validates the frontend with the old password. The dashboard connection
can briefly disappear; reconnect using the new password only after success.
No password is put in command-line arguments, logs, or returned messages.

A web host agent can use fixed argv
`/usr/local/sbin/xcache-dashboard-password --stdin` with bounded JSON
`{"current_password":"...","new_password":"..."}` via stdin, handled as a
privileged local task. The result is a fixed message and an exit status, not
credential data. Web requests must be separately authenticated and protected
against cross-origin mutation, and must not store password bodies in job
state or logs. Allow time for frontend recreation and possible rollback.

In an interrupted or failed recovery, the root-only local rollback marker
`/opt/xcache-analytics/analytics/.env.password-rollback` prevents further
rotation. It contains private configuration: do not display, copy into an
archive, commit, or send it. A root administrator must verify which credential
and configuration are active, restore from the retained marker if appropriate,
verify frontend health/authentication, and remove that marker only after
recovery. Never overwrite an unrelated changed environment file automatically.
The helper will refuse an unrecognized deployment or unsupported old format
instead of attempting to guess.

### Migration design and isolated rehearsal

For a single expandable cache namespace, the recommended future product
layout is an LVM logical volume with XFS. For an existing standalone XFS
appliance, migrate only onto a specifically approved new disk with enough
capacity for existing objects, logs and metadata plus reserve. Keep the
original disk intact during the copy, verify hashes and metadata with
writers stopped, switch persistent UUID mount, test service boot and cache
HITs, and keep the original as rollback until independent explicit
authorization to reclaim it. Then add it to the LVM volume group and expand
the LV and XFS; future blank approved disks can be staged similarly.
A failed copy, verification, mount, boot or HIT test must restore the
original UUID/mount and services, never initialize the original drive.
Linear LVM increases capacity but does not guarantee aggregate disk
throughput at 10Gbps; measure storage latency, IO queueing and cache HITs
under realistic concurrent traffic. Separate Nginx cache zones can spread
traffic but need durable placement and per-zone budgets to avoid avoidable
HIT loss and full disks.

The dedicated XCache storage rehearsal CI job uses only disposable sparse
loop-backed images on an ephemeral GitHub Actions runner. It checks actual
standalone XFS growth with the production geometry parser, verifies
synthetic contents/hash, permissions, hardlink, symlink and xattr after
staging a new LVM/XFS volume, simulates rollback by remounting the original
source read-only, and only then reclaims that exact verified loop image and
extends the LV/XFS. If loop devices or device mapper are unavailable, CI
explicitly reports the rehearsal as unavailable; it never tries real disks.
This test is not a production migration executor and does not establish
performance or recovery readiness for the real appliance. The menu remains
read-only for additional disks until a full appliance-specific implementation
and planned rehearsal are approved.


## Network settings (key 8)

The shared root-only helper `/usr/local/sbin/xcache-network --interactive`
automatically discovers a unique primary IPv4 default-route Ethernet and reads
the installed Netplan configuration. It supports a simple single installer-owned
networkd YAML with one IPv4 address, gateway and one to four DNS IP addresses.
IPv6 settings are not changed. Advanced routes, multiple candidate files,
cloud-managed configuration, ambiguous routes, multiple IPv4 addresses,
mixed static/DHCP settings, and unsupported layouts are refused. No raw YAML
or credential values are displayed.

Choose **Preview DHCP** or **Preview static IPv4**. A static preview requires
the CIDR prefix, a different same-subnet gateway, and valid unicast DNS addresses.
The helper changes only the selected Ethernet block in a candidate and verifies
the unrelated configuration is unchanged. The actual generated Netplan syntax
is validated with `netplan generate --root-dir` on a disposable directory; the
real YAML and runtime network remain untouched. Web Maintenance and SSH use
this read-only preview. There is deliberately **no remote apply endpoint**.
The unauthenticated physical kiosk remains read-only and has no network settings.

### Future local trial, explicitly gated

There is a local authenticated tty1–tty6 transaction implementation, but it
is **disabled by default** pending an actual isolated VM runtime rehearsal.
The install process never creates the approval marker. Staging the reviewed
boot recovery service using

```bash
sudo bash appliance/console/install-network-recovery.sh --install
```

only enables a recovery unit; it does not change networking or authorize a
trial. After a successful isolated physical-VM rehearsal and separate approval,
the gated trial permits a same-address DHCP/static mode change only. It
requires the exact reservation/exclusion confirmation (the current IP must not
be issued to another client), current gateway and management reachability,
same settings preview, a root-only original-file rollback marker and a separate
timer. Netplan asks for confirmation with a 120-second timeout. Post-verification
checks the exact address/prefix, gateway, DNS and same management listener; any
mismatch/cancellation restores the former file and verifies runtime recovery.
An interrupted trial retains a rollback marker and local boot recovery.
If recovery fails or there is an unexpected external edit, the marker remains
and the administrator must use the authenticated physical console.

Do not approve the local apply capability until actual runtime Netplan
activation, timeout/cancellation, kill/interruption, reboot recovery and local
management/SSH reconnect have been rehearsed on an isolated VM. The current
release intentionally exposes preview only. Offline Netplan generation and
mocked runtime tests do NOT establish this runtime gate.

### Arbitrary IP, gateway or DNS changes

The direct TLS dashboard may be bound to the old interface address, with an
IP-SAN certificate and an exact allowed web origin. Moving the address without
reconfiguring those dependencies can strand HTTPS management. Switching to
DHCP may assign a different address. The current release never applies an
arbitrary address/gateway/DNS change remotely or locally. A next revision must
preflight address availability and route/DNS, stage a reviewed new proxy binding,
certificate and exact origin (without weakening TLS or removing the old verified
recovery path prematurely), verify new-address TLS/authentication/SSH under a
local physical-console timeout, and rollback both network and management
configuration together if any check fails. No proxy/certificate/origin is
changed by the current network preview.
