# XCache appliance operations (opt-in)

The default analytics stack remains read-only. This optional extension adds XCache Maintenance in navigation (also linked from Alert settings): live service/container state, named service restart, host reboot, configuration backup, download and limited same-host restore, and recent audited job results. It requires the adaptive systemd appliance ([unified install guide](../../appliance/README.md)), Linux, systemd, a root-managed Docker daemon and standard analytics container UID/GID 10001. Do not enable it on an existing production server without testing in an isolated VM.

## One-time enablement

**Adaptive appliance shortcut:** after installing the root appliance on the isolated host, with its original adaptive systemd unit and local `.env` intact, run as root from its analytics directory:

```bash
bash appliance/prepare-operations.sh http://127.0.0.1:8088
# For a local forward from port 18088 to private server port 8088, use
# http://127.0.0.1:18088 instead. Origin is the browser's exact address.
# Once preparation is successful and maintenance is approved:
systemctl restart xcache-analytics.service
```

Preparation stages the relay, agent and Compose systemd drop-in but does not intentionally restart the running analytics containers. It applies at the next restart or boot. It refuses to modify a custom unit or existing relay, rolls back the local configuration on preparation failure, and leaves cache and database volumes intact. For a different deployment, use the manual steps below.


1. Install the adaptive appliance first; verify the existing `xcache-lancache.service` and `xcache-analytics.service` and normal cache health, then use the unified candidate's analytics code. Keep the existing analytics credentials, data volumes, clickhouse database and log paths. No default branch merge or production rollout occurs from this change.
2. On the appliance host, as root, from the analytics directory, run `bash appliance/install-host-agent.sh`. This installs the systemd host agent with a root-owned Unix socket and adds an ordering dependency to the analytics service. It refuses to use an unrelated existing GID 10001. It does not expose a TCP port.
3. Keep the dashboard on a private management network behind TLS, or bind to loopback and use an SSH local forward. Remote HTTP is not enabled by default; an explicitly listed private IP HTTP origin is read-only and should not be exposed beyond an isolated management LAN. Generate the dedicated relay token, without printing it, using `python3 appliance/configure-relay.py http://127.0.0.1:8088` or the exact external HTTPS origin. The existing root-owned `.env` must be mode 0600 and contain a single literal `DASHBOARD_USER`. The generated relay secret is **not** the dashboard password. Never commit, copy into a public issue, or log `.env`; avoid printing expanded `docker compose config`.
4. Include `-f docker-compose.operations.yml` at the end of **all** analytics Compose invocations, including both ExecStart and ExecStop of the adaptive appliance unit (preserve its existing generated memory-limit override). Build the analytics frontend/backend with that full Compose configuration; then restart the analytics systemd service in an approved maintenance window. Example when the adaptive memory override is at `/etc/xcache/analytics.generated.json`:

   ```bash
   docker compose -f docker-compose.yml -f /etc/xcache/analytics.generated.json -f docker-compose.operations.yml config -q
   docker compose -f docker-compose.yml -f /etc/xcache/analytics.generated.json -f docker-compose.operations.yml build
   # Update ExecStart/ExecStop to use the same three files before restarting.
   systemctl daemon-reload
   systemctl restart xcache-analytics.service
   ```

5. Open dashboard XCache Maintenance; verify the service list, create a configuration backup, wait for the **Backup ready** state, choose **Download latest backup (.zip)** (creation does not download automatically), and inspect the downloaded manifest; test a collector restart, and only if separately scheduled test reboot on the isolated VM. Monitor cache service through reboot. Admin must type REBOOT, confirm a second prompt and submit a fresh one-use challenge. Accepted is not succeeded. A reboot job is reconciled after a changed kernel boot ID; if the host remains up after 180 seconds the request is reported failed. Interrupted jobs are never automatically rerun.

For a **LANCache** restart, the agent invokes the adaptive LANCache and Analytics units together: this recreates the cache container with freshly calculated settings instead of re-running one-time entrypoint hooks in a modified container, and preserves the analytics dependency. The dashboard can disconnect temporarily. Other named analytics containers are restarted individually; the whole analytics stack is managed by its systemd unit. No restart deletes any cache data or database.

## Trust boundary

- Opt-in only. Nginx Basic Auth identifies the one existing dashboard administrator and overwrites operator/relay headers with the validated server-side values. The unexposed backend refuses requests without the dedicated random relay secret and the configured operator. The backend requires an exact listed Host authority and matching browser Origin, JSON content type, same-origin fetch metadata (if provided) and a custom header for mutations. The host agent validates Linux peer UID/GID 10001 on its socket.
- The backend sees only a read-only mount of the agent socket directory, never the Docker socket, host root mount, SSH private keys or arbitrary root command endpoint. The root agent accepts a tiny literal action/target allowlist and invokes fixed absolute argv without a shell or user-controlled args. A confirmation binds the operator, action and target, expires in 60 seconds and is consumed before recording a job; one operation runs at a time. Agent failures are returned as errors, not simulated success.
- The existing Basic Auth dashboard is a single **fully trusted administrator** account, not a viewer/RBAC system. Do not expose this service to ISP subscribers, the public Internet, or users who should not have these operational privileges. Linux rootful Docker without user namespace remapping is required for the specified peer IDs. Compromise of the backend is a serious administrative risk; the narrow agent limits what can be done, not whether an already compromised privileged dashboard can restart services.
- State, job result and backup archives are root-only under /var/lib/xcache-ops. The agent logs accepted and completed operations to journald; jobs are persisted before execution with atomic replacement. Job metadata is bounded to 30 and retained configuration archives to 10. The frontend polls every five seconds and does not retry commands on a network failure. Check job status before repeating an operation.
- No factory reset, disk format, arbitrary Docker command, arbitrary upload, SSH console or DNS change is exposed. Restore is limited to the exact settings described below.

## Configuration backup is not a full data backup

The archive contains only a fixed allowlist of root-owned regular configuration files: adaptive tuning scripts, known XCache compose and hook, storage UUID configuration, the three adaptive systemd units, and the operations agent/Compose integration files. Each present file is listed with its SHA256 and missing files are reported in manifest.json. The agent refuses symlinks, untrusted ownership/permissions and oversized entries. The archive excludes `.env`, passwords, keys, cache objects, raw logs, ClickHouse database/state and all directory-recursive exports. Do not put credentials in the whitelisted scripts or compose files. Files may contain local storage identifiers or internal settings; treat the archive as private and store it on a protected backup destination. Download requires the same authenticated operator. The explicit download button requests the ZIP with same-origin authentication, validates its response type, size and ZIP signature, and starts the browser download; check the browser's Downloads list. History remains available and a direct-link fallback is shown. No download is triggered automatically by creating an archive. The archive is not portable without adjusting storage IDs and separately provisioning credentials.

For full server-loss recovery, verify manifest hashes, review file contents, re-create dashboard and relay secrets locally, enroll the intended cache filesystem and restore only the explicitly reviewed config files in a maintenance window. ClickHouse and collector state require their separate consistent backups described in the main analytics README. Never use `docker compose down -v` as a restart or backup operation.

Disable the feature by removing the operations override and relay variables from local deployment configuration, recreating the analytics stack under existing service management, removing the ops dependency drop-in and disabling/stopping xcache-ops.service. Preserve any backup archives needed before removing local state. No GitHub secrets or machine UUIDs are included in this branch.

## Select a downloaded backup for same-host restore (opt-in)

1. Open Maintenance → Configuration restore, select the downloaded ZIP, and choose **Preview restore**. The browser computes SHA-256 locally (HTTPS or trusted loopback required); only the digest and byte count go to the server. No archive bytes, extracted paths or arbitrary configuration are uploaded.
2. The root agent matches that exact digest and size to a retained successful backup for the authenticated operator, checks a strict 2 MiB archive/expanded-entry limit, exact member names and hashes, and the same-host signing key for new archives. Old unsigned schema-1 archives are eligible only as exact copies of a retained root-local archive. New schema-2 archives use branded logical names under `xcache/`; a fixed internal mapping translates names to known host paths. No archive chooses the destination.
3. Preview explicitly shows which files would change. Only the exact reviewed guarded-bridge cache Compose template SHA256 and storage JSON with the currently mounted XFS UUID are eligible. The reviewed active guard service and its exact pre/post dependency are required and rechecked. A retained authentic legacy host-network template can be previewed but never receives a restore token or writes configuration. No credential, executable, service definition, hook, database, log, object or disk formatting operation is restored by the web UI. The other entries are configuration references for a separately reviewed manual recovery. A custom Compose or incompatible disk must be reviewed manually. A matching archive with no changes needs no restore.
4. Type **RESTORE** and accept the confirmation. The token is actor-bound, expiring in 120 seconds, and single-use; the archive, mount and current config are rechecked before execution. The root agent stores a root-only rollback record first, atomically replaces each reviewed file as root-owned mode 0600 and verifies exact bytes, UUID and Compose configuration. On errors it rolls back and reports failure, including whether manual recovery is needed. No service is restarted automatically. Do not retry a request after a connection loss without checking its job result.
5. Up to five rollback records are retained; only verified successful or reverted records may be pruned, and a full set needing manual recovery blocks further restores. The signing key and rollback records remain under `/var/lib/xcache-ops`, mode 0600, never in the browser or Git. A process/host interruption during file replacement cannot guarantee a multi-file transaction: check the interrupted job and its rollback ID, inspect the root-only record, and recover in a maintenance window. No interrupted restore is rerun. Restoring a downloaded ZIP after loss of the server or expiry of the original retained archive is **not supported by this UI**; rebuild using the reviewed source and separately provision storage/credentials. Preserve required backups independently.

An existing host must explicitly update the root-owned agent and service unit (which permits atomic file replacement only within the configuration directory) before the UI exposes restore. Review the exact release, preserve previous agent/unit and local config, and use the normal maintenance deployment process. The default Analytics stack remains unchanged. Do not enable on an operational cache without an isolated rehearsal.

### Future product path migration

The branded archive layout deliberately does not rename `/opt/lancache` or upstream container/service identifiers. A future canonical `/opt/xcache/` layout requires a clean-install contract and an explicit, reversible migration across systemd, Compose, generated profiles, mounts, backup compatibility and legacy deployment paths. No existing host directory is renamed by this release.

## Multiple explicit management origins (HTTPS preferred)

Keep the existing secure primary `XCACHE_OPS_ORIGIN` (including its loopback tunnel port). To authorize another exact HTTPS origin on this same appliance, run as root in the verified analytics checkout:

```bash
python3 appliance/configure-relay.py --add-origins https://192.168.50.10:8443
# Example only: use a real, configured HTTPS name when TLS is ready.
# python3 appliance/configure-relay.py --add-origins https://management.example
```

This updates only the additional-origin setting (`XCACHE_OPS_ORIGINS`), preserves the relay/operator/password/primary origin, uses the shared root-only password lock and refuses a pending password recovery. `--set-additional-origins` replaces only the extra list; without arguments it clears that list. Recreate only the backend with the existing approved Compose project/overrides to apply the environment (build new backend and frontend images first for a software upgrade). Do not restart or rebind cache/collector/database services. Never print expanded Compose config or .env.

A separate TLS management reverse proxy must preserve the actual browser Host including its port and forward Origin unchanged. Host and Origin are matched exactly, with no wildcard or trust in client-supplied X-Forwarded-Proto/Host. Up to eight distinct exact authorities are supported. HTTPS with a trusted certificate or an HTTP loopback tunnel is required for operations, backup downloads and alert setting changes. An explicitly agreed RFC1918 private-IP HTTP origin may be configured for read-only access, but Basic Auth over plain HTTP is unencrypted and should not be made public. Prefer the already-private TLS proxy; no port or firewall changes are automatic. A browser that does not consider a certificate trusted may disable sensitive UI actions even on an HTTPS URL.


## Change dashboard password from Maintenance

When the reviewed shared dashboard password helper is installed, **XCache Maintenance → Change dashboard password** offers masked current/new/repeat inputs. A trusted HTTPS origin or the secure local tunnel is required. The current and new passwords must follow the console helper's 16–72 ASCII character contract (letters, digits and `._~!@%+=,:/-`); the new value must differ and the confirmation must match. Existing non-conforming passwords require separately reviewed local recovery.

The authenticated same-origin operation issues an actor-bound, expiring 60-second nonce. The backend accepts a bounded JSON body without echoing validation inputs; the root agent starts only the fixed `/usr/local/sbin/xcache-dashboard-password --stdin` helper, passing the current/new values in ephemeral stdin, never arguments, environment variables, job state or logs. At most three accepted attempts per operator in five minutes; no automatic retry. The helper validates the current configured credential and active bcrypt hash, uses the shared root-only lock and a durable rollback marker, atomically changes the root-owned local configuration, recreates **only the frontend**, and verifies the new hash and old password rejection. Backend, cache, database, collector and Linux/SSH credentials are unchanged.

The browser may temporarily disconnect and require a new sign-in. Accepted does not mean succeeded: inspect recent operation state after reconnecting. If failure or interruption leaves a recovery marker, further rotations are blocked until reviewed local console recovery; do not retry blindly. Existing operations state never stores credential values. The host agent's unit grants filesystem write access to the exact analytics configuration directory for the helper's atomic .env update, while the web containers remain unprivileged and have no Docker socket or root filesystem access.

For existing enabled deployments, explicitly install the reviewed helper and updated root agent/unit together, reload/restart only that agent, and build/recreate the reviewed backend and frontend during an appropriate maintenance window. The helper is shared with the TUI and is not removed by disabling either UI. No password change is performed by installing this feature. Test only with approved credentials on an isolated appliance.

## Administrator Storage and Network

When the shared, reviewed console helpers are installed, Maintenance displays
administrator Storage and Network panels in the compact, single-open Maintenance accordion over an authenticated approved HTTPS
origin or secure local tunnel. Storage shows measured capacity, system/cache/
additional roles, and independently eligible new-disk readiness (not assigned
capacity). The only web mutation is growth of the **existing enrolled XFS
cache disk** after its backing VMDK has been enlarged. The root helper produces
a verified growth preview with exact device, geometry, irreversible-growth
warning and typed UUID confirmation. The browser receives a separate
actor-bound 120-second one-use nonce; the privileged helper token is retained
only in agent memory. The helper consumes its root-only token, serializes with
the terminal console and rechecks geometry immediately before growth. It
runs the existing managed restart/profile path and verifies new capacity;
a disconnect is possible while cache/analytics restart. Check the persisted
operation result and refreshed capacity before any retry. XFS cannot shrink.
Independent add, remove, format, migration and shrink remain unavailable here.

Network shows the actual detected interface, runtime/configured IPv4 mode,
address, gateway and DNS, and a validated DHCP/static preview. There is
**no remote network apply endpoint**. The shared helper only validates a
disposable Netplan candidate for the web. A local same-address timed trial
remains gated by the reviewed physical-console process; an arbitrary IP
change could strand the bound TLS proxy, certificate and exact origins.
Do not enable a local network trial without the separate recovery setup and
approval documented in the console guide.

Both panels use the same fixed root-only helper entry points as the terminal
console. The agent installer verifies managed markers, installs the exact
reviewed helpers and storage tmpfiles definition, creates/checks
`/run/xcache-storage` root:root mode 0700, and preserves it on boot via
systemd-tmpfiles before the agent starts. The revised unit only adds the
necessary enrolled-mount/runtime write scope and AF_NETLINK for read-only
network discovery, explicitly dropping CAP_NET_ADMIN and CAP_NET_RAW. It
does not give the web container a Docker socket, shell, Netplan write path
or device mutation capability. For existing opt-in installations, stage
the reviewed helper/unit/agent update, daemon-reload and explicitly restart
the host agent in a maintenance window, then recreate the reviewed backend
and frontend. Installing these features does not grow any disk or change
any IP address.


## Update Center (read-only)

Management → Update Center reports the actual host's /etc/os-release, candidates
from the **existing local APT package indexes** and allowlisted running Docker
containers, their immutable image IDs and local tag candidates. Cached package
indexes may be stale; their newest package-list timestamp is informational, not
a freshness guarantee. Missing indexes, failed probes and unmatched output are
explicitly unavailable or incomplete, never a fabricated zero. Image differences
do not establish version order. Repo digests and XCache build revisions are shown
when available in local Docker metadata. No registry or XCache release query is
performed; latest online versions remain unknown.

The authenticated HTTPS/approved sensitive-management-origin GET route uses the
existing relay and the bounded local agent, never the Docker socket in the web
container. It permits fixed read-only local commands only, no request-supplied
targets, no package-index refresh, no image pull, no OS upgrade, no reboot, and
no write or apply route. Inventory is cached for 30 seconds; concurrent calls
are refused. This requires an updated, compatible enabled host agent; the old
legacy deployment without this agent explicitly shows unavailable.

To upgrade, an operator must separately review trusted package sources/release
notes, exact versions/digests, dependencies, service downtime and reboot
requirements, backup and recovery verification, health checks and rollback before
approving execution in a maintenance session. A future executor must bind
confirmation to the precise reviewed plan; it is deliberately not implemented
by this read-only release. No automatic update or upgrade is enabled.
