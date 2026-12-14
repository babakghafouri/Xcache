# XCache Manager — clean rebuild

Upstream: https://github.com/regix1/lancache-manager
Pinned starting commit: `07b150b14f6b6bd5956240cbc87bd7ecc1fcc4dd`.
Preserve upstream history, license (AGPL-3.0), copyright notices and existing functionality. No production deployment until tests pass.

## Implementation milestones

1. Import upstream and establish a reproducible build and CI baseline.
2. Add independent structured Nginx telemetry with rotation-aware, bounded Rust ingestion and durable checkpoints.
3. Implement distinct downstream, upstream, HIT, MISS, MIXED and unknown byte/request metrics; verify slice accounting.
4. Add traffic dashboard, client and destination analytics, object inventory with bounded disk I/O, and read-only APIs.
5. Add optional MikroTik IPFIX and Unbound DNSTAP collectors; distinguish pre/post NAT, DNS redirection and CDN endpoints.
6. Add live flow telemetry, infrastructure health, benchmarks, integration tests, and deployment documentation.

No destructive cache operations by default. Never include credentials, full query strings, or actual customer IP addresses in this public repository. Retain existing upstream services and isolate observability from the cache data path.

## Progress checklist (2026-12-14)

- [x] Bootstrap and targeted Rust telemetry CI (run 48407547689, commit 7614b95).
- [x] Bounded line framing, record offsets, file identity, copytruncate witness helpers, and SHA-256 checkpoint witness; verified by the passing infrastructure baseline.
- [x] Rust all-target baseline with isolated PostgreSQL and frontend lint/test/build.
- [x] Backend baseline restored and verified: 7,215 passed, 2 skipped in XCache baseline CI run 49176930276.
- [x] Infrastructure push validation: Rust, backend, and frontend jobs all passed in run 49176930276.
- [ ] Pull-request validation for infrastructure PR #2 (run 49226169295 was triggered; check its final result before treating the PR as validated).
- [ ] Full end-to-end runtime integration and operational HTTP telemetry ingestion, bounded queue, transactional PostgreSQL checkpoint, idempotency, and retention.
- [ ] Slice accounting and authenticated analytics dashboard/API; object explorer; live flows and IPFIX/NAT.
- [ ] DNSTAP and DNS sync dry-run, validation and rollback.
- [ ] Security, load tests, Compose documentation and verified GHCR manifest/digest.

No production deployment or release readiness is implied by a green targeted CI run.

## Admin Console roadmap (2026-12-13)

User-requested workstreams A–F. This is a gap checklist, not a claim that the features are complete. Preserve upstream behavior and build on existing APIs/services instead of duplicating them.

### Initial architecture audit

- **A — Cache Servers:** `DatasourceService` manages named cache/log path pairs; the existing multiple-datasource documentation explicitly supports combining several LANCache instances when their paths are mounted and accessible to the manager. `ILancacheServerLocator` resolves the expected cache IP(s) and verifies the heartbeat, but is a discovery/probe contract, not a remote-node registry or multi-node management API. The new panel must distinguish datasource/mount from remote server node. No remote destructive operations in the first version.
- **B — Disk health:** the Storage section already manages cache objects, datasources and disk actions. Prometheus documentation lists cache capacity, used and free byte metrics. Keep configured/logical cache size, cache object bytes and filesystem free space distinct. PR #2 now reports per-datasource inode totals/availability, the containing mount path, whether the datasource root is itself a mount point, and read-only state on 64-bit Linux. Missing paths, permission denial, stale I/O/remote-mount errors, invalid paths and unsupported platforms have explicit states. I/O latency/throughput and alert thresholds remain separate work (B2).
- **C — Gaming CDN:** the app already has game/service detection lists, service cards, Steam/Epic/Xbox mapping controllers and provider-specific prefill/auth services. Build a unified provider/service view over those contracts; do not recreate provider clients or expose stored credentials.
- **D — Users/access:** account, access-mode, API-key, session and identity-audit services/controllers already exist. Audit current role/policy coverage and UI workflows before changing them; preserve main-admin recovery, lockout, sign-in mode transitions and secret redaction.
- **E — Alerts/reporting:** Status Check, SignalR operation notifications and Prometheus metrics already exist. A durable alert-rule/event lifecycle (deduplication, cooldown, acknowledgement, firing/resolved history) and exportable reports still require a focused audit and implementation.
- **F — Readiness:** the current PR #1 Analytics head (`daa4aa5`) passed Unit and Chromium integration in workflow run `49158265822`. The current PR #2 Infrastructure head (`6c283ff`) passed Rust, backend, frontend and strict documentation jobs in workflow run `49284433879`. CI is green for both reviewed heads; production readiness still requires security review, representative load testing and deployment validation.

### Acceptance checklist

- [x] A1: documented the distinction between datasource, cache instance and remote node, with durable IDs, endpoint validation, heartbeat freshness and capability reporting in docs-site/content/cache-server-model.en.md (and Chinese translation).
- [x] A2: documented the authenticated read-only protocol, one-time enrollment, mTLS, certificate rotation, SSRF controls and explicit unknown/stale states. Agent and registry implementation remain future work.
- [ ] A3: implement a read-only cache-instance inventory from the persisted Status Check snapshot; keep verified endpoints separate from expected-only IPs and datasource mounts, and label snapshot freshness honestly.
- [x] B1: filesystem total/free/used bytes and percentage, inode availability, containing mount path/mount-point identity, read-only state, and explicit missing/invalid/permission-denied/stale/unsupported health states are implemented in PR #2. Inode and mount metadata are Linux-specific; other platforms report `unsupported` rather than guessing.
- [ ] B2: measured I/O latency/throughput where supported; configurable thresholds, hysteresis/cooldown and deterministic tests for missing mounts, zero capacity and overflow.
- [ ] C1: unified provider/service inventory with mapping/domain validation, sync freshness, game/depot counts and supported enable/disable controls.
- [ ] C2: mock/contract tests for provider APIs, rate limits and credential redaction.
- [ ] D1: documented least-privilege RBAC matrix; account lifecycle, role/policy changes, session revocation and API-key rotation/revocation.
- [ ] D2: audit coverage for sensitive changes; tests for authorization boundaries, owner recovery and secret/hash redaction.
- [ ] E1: persistent alert rules/events with severity, deduplication, cooldown, acknowledgement and firing/resolved lifecycle.
- [ ] E2: alert history and CSV/JSON reporting with tests for restart persistence, recovery, clock skew and repeated events.
- [ ] F1: repeatable load/stress/soak and concurrency baselines for ingest, API, UI, DB and queue; record actual environment and measured results.
- [ ] F2: threat-model and automated tests for authn/authz, CSRF, SSRF, path traversal, injection, rate limits, CORS, security headers and secret handling.
- [ ] F3: dependency/container scans, backup/restore and migration rollback tests; install/upgrade/rollback, sizing, ports/firewall and incident documentation.
- [ ] F4: all required CI jobs green, Docker image built and verified by immutable digest before any production-readiness claim. No merge or production deployment without separate explicit authorization.

Implementation order: A → B → C → D → E → F. Each change must be small, tested, committed to `feature/xcache-infrastructure-v1`, and reflected here with its commit and evidence. Do not mark an item complete from a successful build alone.
