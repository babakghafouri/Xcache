# XCache appliance operations (opt-in)

The default analytics stack remains read-only. This optional extension adds XCache Maintenance in navigation (also linked from Alert settings): live service/container state, named service restart, host reboot, configuration backup and download, and recent audited job results. It requires the adaptive systemd appliance ([unified install guide](../../appliance/README.md)), Linux, systemd, a root-managed Docker daemon and standard analytics container UID/GID 10001. Do not enable it on an existing production server without testing in an isolated VM.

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
3. Keep the dashboard on a private management network behind TLS, or bind to loopback and use an SSH local forward. An HTTP remote origin is intentionally rejected. Generate the dedicated relay token, without printing it, using `python3 appliance/configure-relay.py http://127.0.0.1:8088` or the exact external HTTPS origin. The existing root-owned `.env` must be mode 0600 and contain a single literal `DASHBOARD_USER`. The generated relay secret is **not** the dashboard password. Never commit, copy into a public issue, or log `.env`; avoid printing expanded `docker compose config`.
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

- Opt-in only. Nginx Basic Auth identifies the one existing dashboard administrator and overwrites operator/relay headers with the validated server-side values. The unexposed backend refuses requests without the dedicated random relay secret and the configured operator. The backend requires exact browser Origin, JSON content type, same-origin fetch metadata (if provided) and a custom header for mutations. The host agent validates Linux peer UID/GID 10001 on its socket.
- The backend sees only a read-only mount of the agent socket directory, never the Docker socket, host root mount, SSH private keys or arbitrary root command endpoint. The root agent accepts a tiny literal action/target allowlist and invokes fixed absolute argv without a shell or user-controlled args. A confirmation binds the operator, action and target, expires in 60 seconds and is consumed before recording a job; one operation runs at a time. Agent failures are returned as errors, not simulated success.
- The existing Basic Auth dashboard is a single **fully trusted administrator** account, not a viewer/RBAC system. Do not expose this service to ISP subscribers, the public Internet, or users who should not have these operational privileges. Linux rootful Docker without user namespace remapping is required for the specified peer IDs. Compromise of the backend is a serious administrative risk; the narrow agent limits what can be done, not whether an already compromised privileged dashboard can restart services.
- State, job result and backup archives are root-only under /var/lib/xcache-ops. The agent logs accepted and completed operations to journald; jobs are persisted before execution with atomic replacement. Job metadata is bounded to 30 and retained configuration archives to 10. The frontend polls every five seconds and does not retry commands on a network failure. Check job status before repeating an operation.
- No factory reset, disk format, arbitrary Docker command, arbitrary upload, SSH console, restore action or DNS change is exposed. Automatic restoration of a backup is intentionally absent.

## Configuration backup is not a full data backup

The archive contains only a fixed allowlist of root-owned regular configuration files: adaptive tuning scripts, known LANCache compose and hook, storage UUID configuration, the three adaptive systemd units, and the operations agent/Compose integration files. Each present file is listed with its SHA256 and missing files are reported in manifest.json. The agent refuses symlinks, untrusted ownership/permissions and oversized entries. The archive excludes `.env`, passwords, keys, cache objects, raw logs, ClickHouse database/state and all directory-recursive exports. Do not put credentials in the whitelisted scripts or compose files. Files may contain local storage identifiers or internal settings; treat the archive as private and store it on a protected backup destination. Download requires the same authenticated operator. The explicit download button requests the ZIP with same-origin authentication, validates its response type, size and ZIP signature, and starts the browser download; check the browser's Downloads list. History remains available and a direct-link fallback is shown. No download is triggered automatically by creating an archive. The archive is not portable without adjusting storage IDs and separately provisioning credentials.

For actual recovery, verify manifest hashes, review file contents, re-create dashboard and relay secrets locally, enroll the intended cache filesystem and restore only the explicitly reviewed config files in a maintenance window. ClickHouse and collector state require their separate consistent backups described in the main analytics README. Never use `docker compose down -v` as a restart or backup operation.

Disable the feature by removing the operations override and relay variables from local deployment configuration, recreating the analytics stack under existing service management, removing the ops dependency drop-in and disabling/stopping xcache-ops.service. Preserve any backup archives needed before removing local state. No GitHub secrets or machine UUIDs are included in this branch.
