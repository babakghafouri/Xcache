# XCache Control Center — XCC capability parity roadmap

## Product direction

Extend the existing XCache Analytics / MikroDash-inspired interface into an operational XCache Control Center. Preserve the current shell, navigation language, typography, visual tokens, responsive layout, and existing analytics pages. Do not redesign the dashboard or replace the current UI.

This roadmap uses the public XCC product description as a capability reference, not as a source-code or branding template:
- https://xcc.unveiltech.com/
- https://xcc.unveiltech.com/blog/xcc-vs-lancache.html
- https://xcc.unveiltech.com/blog/one-cache-several-machines.html
- https://xcc.unveiltech.com/blog/users-first.html

## Repository baseline discovered

The analytics branch already contains:
- Traffic overview, Apps Usage, Gaming CDN, Clients, Geography/ASN, Live logs, Collector health, 30-day report, and persistent alert settings/history.
- A separate FastAPI + ClickHouse analytics service, fronted by Nginx Basic Auth. Its APIs are predominantly read-only analytics APIs.
- The analytics frontend currently has no authenticated integration with the main LANCache Manager control API.

The main application already contains substantial operational functionality that must be reused rather than reimplemented:
- Prefill daemons and persistent sessions for supported platforms.
- Scheduled prefill configuration and schedule execution/history.
- Game/cache inventory and cache-removal workflows with operation tracking and conflict gates.
- Corruption detection, scan history, and progress reporting.
- Datasource configuration, storage/mount capacity probes, and disk/storage management UI.
- Account, access, API-key, and session controllers.
- Provider/game mapping controllers for supported platforms.

Important architectural boundary: the analytics stack uses its own Basic Auth boundary; the main manager APIs use application authorization policies. Do not call privileged main-manager APIs directly from browser JavaScript, expose manager credentials in the frontend, or weaken either authentication boundary. Design and test a server-side, least-privilege integration/authentication path before enabling control actions.

## XCC capability map and gaps

### Existing or substantially present — integrate into the retained UI
- Traffic, HIT/MISS, clients, service and CDN analytics.
- 30-day reporting and browser PDF export.
- Persistent alert settings and event history.
- Prefill sessions and schedules in the main manager.
- Game/cache inventory and controlled removal workflows.
- Corruption detection workflows and history.
- Disk/datasource capacity and mount-health observations.
- Existing account/session/API-key controls and provider mappings.

### Remaining product work — do not label as shipped until acceptance tests pass
1. **Unified control surface:** expose existing manager capabilities inside the MikroDash shell through a secure, authenticated API bridge. Begin with read-only views; then add narrowly scoped actions with confirmation, audit records, idempotency, and operation progress.
2. **Download bandwidth policy:** configurable upstream/download rate cap, schedule windows, safe defaults, and clear separation between user-request traffic and background prefill/maintenance. Verify actual shaping at the cache data path; a UI-only setting is not sufficient.
3. **Cache integrity:** distinguish structural/log-derived corruption detection from full content verification. Add per-piece and whole-object verification only where a trustworthy publisher checksum/manifest exists; quarantine or refetch damaged objects safely. Never claim integrity from a log-only signal.
4. **Multi-disk cache operations:** per-device health and measured I/O, capacity-aware placement/balancing, explicit mount identity, and safe handling of missing/read-only/full devices. No automatic formatting, wiping, or destructive migration.
5. **Cluster / remote nodes:** durable node registry, one-time pairing, mutual TLS enrollment and certificate lifecycle, authenticated heartbeats, capability/version reporting, stale/offline states, shared object ownership/routing, and failure/recovery behavior. No remote write or cache mutation until the protocol is threat-modelled and tested.
6. **Source selection:** measure and select upstream publisher endpoints where technically supported; keep it separate from client-facing cache delivery and provide a safe fallback.
7. **Security and access:** least-privilege roles, trusted-network policy, sign-in/attack audit, secret redaction, and rate limits. Preserve owner recovery and existing authorization behavior.
8. **Signed updates and rollback:** verify release signatures and compatibility before installation; staged/rolling update, health gate, automatic rollback, and documented recovery. Never auto-update the production host before explicit rollout approval.

## Delivery sequence

### Phase 0 — baseline and architecture gate
- Keep this branch stacked on the current Analytics PR branch until that base is merged or deliberately retargeted.
- Record exact API contracts and ownership for every reused main-manager capability.
- Add contract tests for authentication, authorization, error mapping, and operation progress.
- Confirm all new work runs in CI and does not touch production services.

### Phase 1 — secure control-plane integration
- Implement server-side integration with the existing manager APIs.
- Add read-only Cache, Prefill, Storage, and Operations views to the existing shell.
- Show truthful source, freshness, permission, and unavailable states.
- Add one reversible, low-risk action only after the read-only contract tests pass.

### Phase 2 — bandwidth and prefill operations
- Add upstream bandwidth policy and scheduled windows.
- Integrate existing prefill schedules/sessions rather than creating duplicate schedulers.
- Test user traffic priority, cancellation, restart persistence, and rate-limit enforcement.

### Phase 3 — disk and integrity
- Extend existing per-datasource health.
- Implement evidence-backed object verification and safe repair/refetch workflow.
- Test missing mounts, read-only media, full disks, interrupted scans, and recovery.

### Phase 4 — cluster and remote-node security
- Threat model, pairing, mTLS, certificate rotation/revocation, authenticated heartbeats, and read-only node registry first.
- Add distributed cache ownership and failover only after protocol and fault-injection tests.

### Phase 5 — signed updates and release readiness
- Signed artifacts, staged rollout, health gates, rollback and backup/restore drills.
- Load, soak, security, upgrade and recovery tests on a non-production target.
- Separate approval required before production deployment.

## Non-negotiable safety and UX rules

- Preserve the current MikroDash visual design and existing analytics pages.
- Do not duplicate main-manager services or schedulers when an established API/service already exists.
- Do not invent live progress, cache inventory, integrity, bandwidth savings, node health, or failover status.
- All destructive actions require explicit scope, preview, confirmation, operation tracking, and auditability.
- No changes to production LANCache, Unbound, DNS redirection, or host networking during development.
- No merge of the existing Analytics PR and no production deployment merely because this feature branch passes its own CI.
- Mark a capability complete only with implementation, automated tests, and documented operational evidence.

## First implementation target

Start Phase 1 with a secure read-only control-plane integration. The current analytics app's standalone Basic Auth must not be treated as authorization to invoke the main manager's AccountHolder APIs. First establish a least-privilege server-to-server identity or a shared authenticated session design, then expose read-only Cache/Storage/Prefill/Operations summaries in the existing MikroDash navigation.
