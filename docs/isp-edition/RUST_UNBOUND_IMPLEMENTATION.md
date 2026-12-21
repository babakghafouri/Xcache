# XCache ISP Edition — Rust + Unbound Implementation Baseline

## Product direction
- Rust/Axum is the appliance control-plane API and local agent.
- Unbound is the dedicated DNS recursive resolver and DNS cache.
- LanCache Monolithic remains the HTTP cache data plane.
- React/TypeScript is the operator UI.
- ClickHouse is asynchronous analytics storage; it is not in the cache request path.

## First implementation slice (v0.1)
- Debian 13 bootstrap installer.
- Rust API bound to loopback only.
- Bearer token authentication for management endpoints.
- Read-only block-device inventory via lsblk JSON.
- Cache filesystem capacity via df.
- Unbound service status and optional unbound-control statistics.
- Responsive first-party XCache Storage Center UI.
- No disk writes, partitioning, formatting, LVM mutation, DNS policy changes or cache-engine reconfiguration.

## Safety boundary
Storage expansion is intentionally not enabled in v0.1. The next iteration must implement a preview/confirmation workflow and verify:
1. Stable /dev/disk/by-id identity and whole-disk type.
2. OS/root backing device rejection.
3. No partitions, filesystem signatures, mountpoints, swap, RAID membership or existing LVM PV.
4. Explicit destructive confirmation and audit event.
5. Existing cache volume/filesystem type and supported online growth path.
6. Rollback/operational recovery guidance.
7. For multi-disk expansion, a clear warning that linear LVM has no redundancy and loss of one member can make the whole filesystem unavailable.

## DNS boundary
- Unbound remains an independent system service.
- Existing Unbound configuration is preserved by the installer.
- XCache reports service state; it does not yet rewrite Unbound config or redirect subscriber DNS.
- DNS policy changes require preview, syntax validation (unbound-checkconf), atomic deployment, reload and rollback.
- Cache failure must fall back to ordinary DNS/origin resolution; do not make Unbound dependent on Monolithic health.

## Network exposure
- API binds to 127.0.0.1:8787.
- Remote administration must be provided through the authenticated HTTPS management gateway.
- Never expose the API or Unbound recursive resolver directly to the public Internet.
- Subscriber-facing resolver access must be explicitly restricted to ISP-managed source networks.

## Known implementation limits
- Device SMART/RAID health is not yet surfaced.
- unbound-control statistics require a separately configured control socket/key; lack of that configuration is not a service failure.
- Storage API is read-only and reports host block devices, not a fully modeled LVM topology.
- Monolithic integration, live traffic metrics, platform catalog, prefill and ClickHouse dashboards are future slices.
