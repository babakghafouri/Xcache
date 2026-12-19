# XCache Control Center — capability roadmap

## Product direction

Extend the existing XCache Analytics / MikroDash-inspired interface into a unified XCache Control Center. Preserve the current shell, navigation, typography, visual tokens, responsive layout, and analytics pages. Do not redesign the dashboard.

**Architecture correction:** this repository is the XCache product. There is no separately installed LANCache Manager service in the target deployment. The Control Center must use XCache's own FastAPI backend, host telemetry, LANCache log collector, read-only filesystem probes, and explicitly implemented local control services. Do not add a dependency on an external Manager URL, credentials, cookies, or API.

## Current verified foundation

- Traffic overview, Apps Usage, Gaming CDN, Clients, Geography/ASN, Live logs, Collector health, 30-day report, and persistent alert settings/history.
- FastAPI + ClickHouse analytics API and same-origin Nginx authentication boundary.
- Read-only LANCache access-log collection.
- Host resource, network, storage-I/O telemetry.
- Optional cache-capacity probe with explicitly configured path.
- ClickHouse data-filesystem capacity endpoint.
- Control Center page now consumes only these local APIs and labels each data source and its scope.

## Critical data-truth rules

- Access logs describe requests and cache outcomes; they do not provide a complete inventory of cached objects.
- ClickHouse disk capacity is analytics-database capacity, not LANCache content-cache capacity.
- Storage-I/O telemetry is device activity, not per-cache-file accounting.
- A cache-capacity probe is valid only when explicitly pointed at the real cache filesystem and its mount identity is verified.
- No feature may be labelled complete until implementation and acceptance tests demonstrate the behavior on the target host.

## Capability gaps and delivery plan

### Phase 0 — architecture and baseline
- Remove all external Manager client code, credentials, environment variables, and misleading API references.
- Keep this branch stacked on the current Analytics base until the base PR is merged or deliberately retargeted.
- Keep production deployment separate from CI; no automatic production changes.

### Phase 1 — truthful local control surface
- Finish the local telemetry Control Center and source/freshness/error states.
- Add an explicit cache-volume probe that verifies mount identity, filesystem, free/total bytes, inode availability, and read-only/missing states.
- Add backend contract tests for unavailable probes, permission errors, missing mounts, and stale samples.

### Phase 2 — prefill engine
- Design a local job queue with persistent state, bounded concurrency, per-provider adapters, cancellation, retry policy, and restart recovery.
- Do not invent publisher download APIs or claim prefill works until each provider adapter is verified and integration-tested.
- Separate background prefill bandwidth from client-serving traffic and verify shaping at the actual network path.

### Phase 3 — cache inventory and integrity
- Build inventory only from authoritative filesystem/index sources; log-derived estimates must be labelled estimates.
- Verify objects against trusted publisher manifests/checksums where available.
- Quarantine/refetch must be explicit, auditable, reversible where possible, and protected against concurrent cache activity.
- Never format, wipe, or destructively migrate cache disks automatically.

### Phase 4 — multi-disk operations
- Identify disks by stable mount/device identity, not transient device names.
- Add measured capacity/I/O, missing/read-only/full-device handling, and safe placement policies.
- Test mount loss, disk full, permissions, reboot, and rollback.

### Phase 5 — DNS, node and cluster operations
- Start with read-only Unbound health/config validation and safe configuration diff.
- For remote nodes, threat-model pairing, mTLS enrollment/rotation/revocation, authenticated heartbeats, version/capability reporting, and offline behavior before enabling remote writes.
- No DNS reload or remote cache mutation without explicit authorization, audit and recovery tests.

### Phase 6 — signed updates and release
- Verify signed artifacts and compatibility before installation.
- Stage updates, run health gates, retain rollback artifacts, and document recovery.
- Never automatically update the production host without explicit rollout approval.

## Acceptance criteria

- Existing MikroDash pages and interactions remain unchanged.
- The Control Center uses only same-origin local XCache APIs.
- No external Manager URL, credential, session cookie, or Manager login flow remains.
- Data labels distinguish cache capacity, analytics storage, and storage I/O.
- Unavailable data is displayed as unavailable, never as zero or fabricated values.
- CI covers API contracts, frontend build, browser smoke tests, and security boundaries.
- Target-host validation occurs on a safe test deployment before production rollout.
