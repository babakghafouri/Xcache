# XCache Integration Test Report

Audit date: 2026-12-25 UTC. No merge or deployment performed.

## Exact-head CI evidence

| PR | Workflow | Run | Result |
|---|---|---:|---|
| #1 | XCache analytics validation | #413 | PASS |
| #1 | XCache baseline CI | #204 | PASS |
| #5 | XCache analytics validation | #306 | PASS |
| #9 | XCache analytics validation | #412 | PASS |
| #9 | Eviction removal full CI | #53 | PASS |
| #9 | XCache baseline CI | #202 | PASS |
| #10 | Appliance workflow jobs | latest head checks | PASS |
| #11 | Appliance workflow jobs | latest head checks | PASS |
| #13 | Debian appliance validation / ISO build | latest head checks | PASS |
| #15 | Rust Agent / Debian 13 compatibility | latest head checks | PASS |
| #16 | XCache Rust Agent CI | #168 | PASS |
| #19 | XCache analytics validation | #416 | PASS |
| #17 | Exact PR head | — | No workflow run returned |

Links:
- [PR #1 Analytics #413](https://github.com/babakghafouri/Xcache/actions/runs/51746062108)
- [PR #1 Baseline #204](https://github.com/babakghafouri/Xcache/actions/runs/51746062046)
- [PR #9 Analytics #412](https://github.com/babakghafouri/Xcache/actions/runs/51745961422)
- [PR #9 Baseline #202](https://github.com/babakghafouri/Xcache/actions/runs/51745961365)
- [PR #16 Rust Agent #168](https://github.com/babakghafouri/Xcache/actions/runs/51761377804)
- [PR #19 Analytics #416](https://github.com/babakghafouri/Xcache/actions/runs/51762513241)

## What these results do not prove

- The checks above validate individual PR heads, not a merged integration candidate.
- No local Docker Compose, Playwright, Chromium, .NET, Python or Rust command was executed in this session.
- PR #17 has no CI run on its current head.
- PR #15 is dirty despite green component checks.
- No real ISP-scale performance test, RDAP external-service test, GeoIP database update/rollback test, Debian install/upgrade test or cache-throughput regression benchmark was executed.

## Network Intelligence branch tests

The feature branch contains focused unit tests for IPv4/IPv6 classification, RFC6598 CGNAT, ULA, loopback, link-local, multicast, documentation ranges and IPv4-mapped IPv6. CI execution is pending the review PR.
