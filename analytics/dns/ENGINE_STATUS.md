# DNS Engine implementation status

## Safe baseline
- The source snapshot is pinned by SHA-256 and preserves 346 local-zone and 347 local-data names, including the orphan local-data for `pdn.sharezilla.ir`.
- The active XCC profile (131 domains) remains unavailable until its exact export is recovered. A historical 138-domain catalog is not a substitute.
- Cache target is injected at runtime; no historic LANCache, Unbound, MikroTik, upstream or public DNS address is promoted to a new operational default.

## Implemented primitives
- Internal and external modes are explicit; external mode is read-only.
- Authenticated HTTPS client requires a runtime bearer token and default TLS verification, uses ETag/304 caching, and rejects schema-invalid data.
- Preview is side-effect-free and reports source overlap and catalog counts.
- Apply/revert use a thread lock plus an OS file lock (cross-process), same-directory temporary files, fsync, atomic rename, backups, validation, reload and health callbacks. Failed apply restores the previous bytes and attempts to reload the restored configuration.
- Listener state is deliberately reported as unknown; the engine does not bind or modify port 53.

## Not yet implemented / not production-ready
- Exact active-XCC profile export and its provenance.
- Periodic 60-second scheduler and automated reconciliation.
- A concrete authenticated XCC API contract/route and RBAC integration.
- Safe, platform-specific listener inspection (IPv4/IPv6, UDP/TCP), target TCP 80/443 and DNS query integration tests.
- Persistent audit history and restart-safe rollback metadata.
- Operator dashboard and end-to-end DNS tests in isolated network namespaces.
- Dedicated multi-process contention tests for the file lock.
- Production host validation remains an operator-owned task; no host was accessed or changed.
