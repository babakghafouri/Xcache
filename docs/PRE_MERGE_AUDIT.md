# XCache Pre-Merge Audit

Audit date: 2026-12-25 UTC. Repository: `babakghafouri/Xcache`.

This is a live GitHub metadata, changed-file, and CI audit. No PR was merged and no production deployment was performed. The integration candidate branch was created from PR #1's current head because PR #1 targets `main` and its current exact-head validation passed. This preserves `main` and provides the Analytics baseline needed by the XCC/GeoIP work.

## Current pull-request inventory

| PR | Head (short) | Base | Draft | Mergeability | Exact-head checks | Classification |
|---|---|---|---|---|---|---|
| #1 Analytics/MikroDash | `7814d12` | `main` | No | clean | Analytics #413 + Baseline #204 PASS | READY TO MERGE after review |
| #5 Frontend/API preflight | `2436ec1` | analytics branch | Yes | clean | Analytics #306 PASS (historical exact head) | NEEDS REVIEW / DRAFT |
| #9 XCC Control Center | `69bf358` | analytics branch | Yes | dirty | Analytics #412, Baseline #202, Eviction #53 PASS | NEEDS FIXES |
| #10 Appliance LAN/storage | `fc28869` | infrastructure | Yes | clean | frontend, backend, rust, docs, read-only inventory PASS | DRAFT / INCOMPLETE |
| #11 Appliance productization | `66aba0e` | infrastructure | Yes | clean | frontend, backend, rust, docs, inventory PASS | DRAFT / INCOMPLETE |
| #13 Debian 13 installer | `27dbdfa` | productization | Yes | clean | validate and ISO build PASS | DRAFT / INCOMPLETE |
| #15 Apple/Microsoft cache | `2300610` | storage engine | Yes | dirty | Rust Agent + Debian compatibility PASS | BLOCKED BY DEPENDENCY / CONFLICT |
| #16 ISP storage engine | `3711ca9` | monolithic single-node | Yes | clean | Rust Agent #168 + Debian compatibility PASS | DRAFT / INCOMPLETE |
| #17 DNS engine | `a2d0450` | analytics branch | Yes | dirty | No PR checks on exact head | NEEDS FIXES |
| #19 XCC live telemetry | `8767059` | XCC branch | No | clean | Analytics #416 PASS | READY TO MERGE after PR #9 |

## Confirmed dependency and conflict observations

- PR #1 is the Analytics base and targets `main`.
- PR #5 targets the Analytics feature branch but its recorded base SHA is older than the current Analytics head. GitHub currently reports clean mergeability; its check run #306 passed for the exact current PR head. Re-run checks after any base update.
- PR #9 targets Analytics and overlaps with PR #1 in shared API/auth/workflow files as well as analytics capacity/frontend files. GitHub reports `dirty`; it must be reconciled, not merged by selecting one side wholesale.
- PR #19 targets the XCC branch that is the head of PR #9. Its exact-head validation #416 passes, but PR #19 depends on the XCC base being reconciled first.
- PR #17 also targets an older Analytics base and is `dirty`. It changes shared API/auth files and DNS-specific files. Keep DNS isolated until a deliberate integration.
- PR #16 is based on `feature/isp-monolithic-single-node`; PR #15 is based on an older SHA of the storage-engine branch and is `dirty`. Rebase/resolve dependency before combining them.
- PR #10 and #11 both target infrastructure and both change appliance bootstrap/storage files. They are separate drafts with clean GitHub mergeability individually; their mutual conflict/duplication has not been simulated.
- PR #13 targets PR #11's productization branch. It should follow PR #11, not merge independently to infrastructure.

## Scope limits

The connected GitHub interface permits metadata, diff, file, commit and CI inspection but does not provide a local Git executable in the available workstation environment. A real three-way merge simulation of all PRs was therefore not claimed. GitHub's `mergeable_state` is reported as metadata only; it is not a substitute for integration builds. No changes were made to original PR branches.

## Security / safety observations

- The Analytics collector already uses local GeoLite2 City and ASN MMDB files, and does not send every client IP to an external GeoIP API.
- Analytics records cache-log observations, not all ISP traffic. Client IP counts are not subscriber/person counts.
- Existing API Basic authentication is enforced by the Analytics frontend proxy; no public unauthenticated detail endpoint is intended.
- Docker socket risk documented in the separate production readiness report remains a deployment concern.
