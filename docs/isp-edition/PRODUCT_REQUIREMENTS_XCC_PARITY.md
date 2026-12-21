# XCache ISP Edition — Product Requirements and XCC Capability Blueprint

Status: Product direction / implementation backlog
Reference product: XCC (Unveil Technology), public product description at https://xcc.unveiltech.com/
Target deployment: one Debian 13 VM on VMware ESXi; 100,000+ subscribers; 5,000 peak concurrent users; 10 Gbps aggregate throughput target.
Initial VM system disk: 10 GB VMDK. Cache capacity is added separately through new VMDKs attached in ESXi and admitted through the web Storage Center. The VM must never auto-format or consume its OS disk as cache.
Earlier reported physical hardware (Xeon E5-2620 v2, 96 GiB RAM, HPE 560FLR+ and 8 × 10 TB HDD RAID10) is a possible host/datastore context, not a requirement for the initial VM installer.

## 1. Product vision

Turn XCache from a collection of cache services and scripts into a complete ISP cache appliance:
- Installable and recoverable as a purpose-built appliance.
- Operated through a secure web console rather than routine shell access.
- Built around the upstream LanCache Monolithic engine where its behavior is suitable.
- Integrated with XCache DNS Engine and XCache Analytics.
- Safe by default: cache failure must not interrupt normal subscriber Internet access.
- Designed for ISP traffic, privacy, operational visibility and controlled change management.

The reference is used for capability inspiration and workflow comparison only. XCache must use its own branding, UI, copy, implementation and product identity; do not copy proprietary assets or source code.

## 2. Product areas

### 2.1 Overview dashboard
Required widgets:
- Cache-served throughput and bytes.
- Origin-fetched throughput and bytes.
- Cache hit/miss/bypass/stale rates.
- Current request rate and active connections.
- Active downloads / top cache domains (aggregate, privacy-aware).
- Cache capacity, free-space reserve and disk health.
- NIC throughput, errors and drops.
- CPU, memory, disk latency and I/O utilization.
- Estimated bandwidth saved, with calculation method visible.
- Health state for cache engine, DNS policy, storage, analytics and origin reachability.

Dashboard updates must be asynchronous. A dashboard or analytics outage must not affect the cache data path.

### 2.2 Storage Center
- Show logical RAID volume, filesystem, mountpoint, usable bytes, used/free bytes and inode use.
- Show physical drive inventory and SMART/vendor-controller health when available.
- Show RAID level, degraded/rebuild state, controller cache protection and rebuild progress when available.
- Configure cache ceiling and minimum free-space reserve with validation.
- Explain that the present 8-disk RAID10 appears to the application as a logical volume; XCache cannot independently place hot objects on individual physical HDDs unless the controller exposes separate logical devices or the storage layout is changed.
- Provide safe disk admission/removal workflows only after validation and backup checks.
- Never initialize, repartition, format, reshape RAID or discard cache data without explicit confirmation and maintenance workflow.
- Storage policy must be based on measured I/O latency and throughput, not arbitrary cache size assumptions.

Initial policy hypothesis for ~40 TB decimal usable: ~34 TB cache ceiling, ~4 TB reserve, remaining filesystem/metadata margin. These are configuration targets only; calculate from actual mounted filesystem capacity before applying.

### 2.3 DNS & Domain Center
- Manage approved cache-domain catalogs by platform.
- Show effective DNS policy and upstream resolver health.
- Support dry-run/preview before applying domain changes.
- Ensure unknown and unsupported domains resolve normally.
- Health-aware withdrawal / fail-open to normal origin when cache is unhealthy.
- Prevent open resolver behavior and unauthorized DNS redirection.
- Log policy changes with actor, timestamp and rollback revision.

### 2.4 Platform Catalog
Initial categories:
- PC game stores and launchers (e.g. Steam, Epic, Battle.net, Riot, EA, Ubisoft) where domain and protocol behavior is verified.
- Console update/download domains where supported.
- Microsoft Windows Update / Office / Edge where supported.
- Linux and BSD repositories.
- Antivirus and browser update catalogs where supported.

Each platform must have:
- Enabled/disabled state.
- Domain catalog version and last update.
- Cacheability/HTTPS caveats.
- Test status and last successful validation.
- Per-platform traffic and hit/miss metrics where domain attribution is reliable.

Do not claim a platform is cached merely because its DNS names are redirected. Verify actual HTTP cacheability. SNI passthrough does not decrypt HTTPS and does not cache encrypted payloads.

### 2.5 Prefill / Background Fetch
- Queue-based prefill for explicitly supported sources.
- Schedules and bandwidth caps.
- Subscriber traffic always has priority over background prefill.
- Pause/resume/cancel and retry controls.
- Per-job progress, bytes, speed, result and error.
- Do not implement platform account scraping or bypass publisher access controls.
- First release: only supported and verifiable prefill adapters; no generic arbitrary URL crawler.

### 2.6 Traffic Policy and Access Controls
- Global origin-fetch bandwidth cap and schedules.
- Separate limits for background prefill.
- Emergency pause for background jobs.
- Approved network ranges for management access.
- Service/domain block controls only where contractually and operationally authorized.
- No per-subscriber billing/accounting in first release.
- Aggregate analytics by default; minimize retention of subscriber IP addresses and identifiers.

### 2.7 Analytics and Reports
- Time ranges: live, 1h, 24h, 7d, 30d and custom.
- Hit ratio with clear denominator and exclusion rules.
- Bytes served from cache vs origin.
- Estimated transit/bandwidth savings with configurable cost assumptions.
- Top platforms/domains by bytes and requests (aggregate).
- Peak-hour profile and historical comparison.
- Storage growth and eviction history.
- Export PDF/CSV.
- Keep ClickHouse/analytics off the synchronous cache request path.

### 2.8 Appliance Setup and Lifecycle
- First-boot wizard: management IP, DNS mode, storage detection, cache limits, platform selection, health check.
- Validate config before applying; atomic config writes and rollback on invalid state.
- Service status, restart and diagnostic bundle.
- Signed release metadata and artifact verification.
- Staged update, health verification and automatic rollback.
- Backup/restore configuration and platform policy.
- Separate appliance OS updates from cache-engine updates.
- No silent destructive storage operations.

## 3. ISP-specific operational requirements

- Single-node first release is not highly available. The ISP router/DNS must bypass cache when the host is unhealthy.
- Do not promise 10 Gbps until sustained tests pass on the actual Xeon/HDD/RAID/NIC hardware.
- Measure cache-hit reads and cache-miss writes separately; HDD RAID10 may become the I/O bottleneck.
- Keep admin and metrics interfaces on management-only networks.
- Authentication, role-based access, audit log and secure session handling are required.
- Do not expose Nginx stub_status publicly.
- Avoid TLS interception and subscriber certificate installation.
- Document data collection, retention and access controls.

## 4. UI navigation proposal

1. Overview
2. Live Traffic
3. Platforms
4. DNS & Domains
5. Storage
6. Prefill
7. Analytics & Reports
8. Network & Bandwidth
9. System & Services
10. Updates & Backup
11. Audit & Diagnostics

The UI should be responsive, dark/light capable, multilingual-ready and usable on desktop. Prioritize information density and operational clarity over decorative animations.

## 5. Delivery roadmap

### P0 — Product foundation
- Confirm current XCache repository architecture and service boundaries.
- Define API contracts, authentication and audit events.
- Define telemetry schema and health-state model.
- Keep current production appliance and branches untouched.

### P1 — ISP appliance foundation
- Single-node service supervisor and health model.
- Storage discovery/read-only inventory.
- Management-only metrics endpoint.
- Fail-open integration contract for DNS/router policy.
- Safe configuration validation and rollback.

### P2 — Operator console
- Overview dashboard.
- Storage Center.
- DNS & Domain Center.
- Platform Catalog.
- System/Services and diagnostics.

### P3 — Analytics and controls
- Asynchronous telemetry pipeline to ClickHouse.
- Historical reports and exports.
- Bandwidth caps and scheduled prefill.
- Audit and role-based access.

### P4 — Cache correctness and integrity
- Cache-domain validation suite.
- Range/Slice and concurrent same-object tests.
- Cache object integrity strategy only where origin checksums/signatures are available.
- Disk health and scheduled non-destructive checks.

### P5 — Release engineering
- Reproducible appliance image.
- Signed update artifacts.
- Backup/restore and rollback.
- Hardware acceptance suite and 10 Gbps qualification report.

### Deferred
- Multi-node shared cache / cluster membership / member failover.
- Cross-node object placement and shared address.
- Live hardware migration.
These are not part of the initial single-node release. Design APIs so they can be added later without pretending one server already provides cluster resilience.

## 6. Acceptance criteria

- A new operator can complete first-boot setup without routine shell commands.
- Cache service continues if analytics/dashboard is unavailable.
- Cache failure returns normal subscriber DNS/routing behavior within a defined health-detection interval.
- UI shows accurate cache/origin bytes, hit ratio, storage capacity and service health.
- No storage destructive action occurs without explicit confirmation and verified preconditions.
- Platform status reflects tested cacheability, not just enabled DNS records.
- Signed updates reject invalid artifacts and rollback after failed health checks.
- Performance qualification reports sustained throughput, request rate, latency percentiles, CPU, NIC and disk behavior under representative hit/miss mixes.
- 10 Gbps is marked qualified only after the actual hardware passes the agreed sustained test profile.

## 7. Immediate implementation order

1. Inventory existing XCache web/API/backend/analytics services before changing them.
2. Build the read-only Storage Center inventory and hardware health API.
3. Build the health/fail-open state machine.
4. Build the Overview dashboard on real metrics.
5. Add DNS and Platform Catalog controls with preview and rollback.
6. Add Analytics reports and prefill only after data correctness and priority controls are proven.
