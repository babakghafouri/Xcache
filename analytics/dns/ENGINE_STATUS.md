# DNS Engine implementation status

## Safe baseline
- The source snapshot is pinned by SHA-256 and preserves 346 local-zone and 347 local-data names, including the orphan local-data for `pdn.sharezilla.ir`.
- The active XCC profile (131 domains) remains unavailable until its exact export is recovered. A historical 138-domain catalog is not a substitute.
- Cache target is injected at runtime; no historic LANCache, Unbound, MikroTik, upstream or public DNS address is promoted to a new operational default.

## Implemented primitives
- Read-only `/api/dns/catalog` and `/api/dns/listeners` endpoints are available behind the dashboard's existing authenticated reverse-proxy boundary. They report the verified 346/347 snapshot, preserve the `pdn.sharezilla.ir` orphan, and explicitly expose the 131-domain XCC profile as unavailable. Listener state remains unknown when procfs is unavailable; no socket is opened.
- Internal and external modes are explicit; external mode is read-only.
- Authenticated HTTPS client requires a runtime bearer token and default TLS verification, uses ETag/304 caching, and rejects schema-invalid data.
- Preview is side-effect-free and reports source overlap and catalog counts.
- Apply/revert use a thread lock plus an OS file lock (cross-process), same-directory temporary files, fsync, atomic rename, backups, validation, reload and health callbacks. Failed apply restores the previous bytes and attempts to reload the restored configuration.
- Listener state is deliberately reported as unknown unless a read-only procfs snapshot is available. The listener inspector does not bind or modify port 53.
- A 60-second catalog poller now refreshes the authenticated catalog and keeps a last-good preview. It marks failed refreshes stale, retains the last valid preview, and never applies changes automatically.
- The 131-domain XCC profile remains explicitly unavailable; the poller will include it only after an exact export is supplied and the caller marks its provenance verified.

## Not yet implemented / not production-ready
- Exact active-XCC profile export and its provenance.
- Authenticated API routes and RBAC integration for preview, apply, revert, and persistent audit; only read-only catalog/listener endpoints exist so far.
- Runtime wiring of the poller with deployment-provided secret/configuration.
- Safe, platform-specific port-conflict integration and cache-target TCP 80/443 checks.
- UDP/TCP DNS query integration tests in isolated network namespaces.
- Persistent audit history and restart-safe rollback metadata.
- Operator dashboard and end-to-end DNS tests.
- Production host validation remains an operator-owned task; no host was accessed or changed.
