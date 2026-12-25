# XCache Performance Report

## Benchmark status

No reproducible ISP-scale benchmark was executed as part of this repository audit. Therefore no throughput, concurrency, cache hit-rate, latency, or 10/25/40/100-Gbps support claim is made.

## Observations

- Rust CI now includes workspace Clippy, tests, and release build gates; these are correctness/quality checks, not throughput benchmarks.
- Cargo and NuGet dependency caches were added to reduce repeat build setup time. npm and pip caches remain configured.
- The Rust cache/log modules contain substantial existing code and formatting/lint debt; the strict Clippy run surfaced findings in structural scanning, filesystem helpers, content scan, log purge, and regression tests.
- Storage discovery in PR #16 invokes bounded read-only system utilities. It should be benchmarked with increasing disk counts and concurrent dashboard requests before production rollout.
- The sample manager Compose file mounts the Docker socket; security isolation must be resolved before performance tests using a production-like deployment profile.

## Required benchmark plan

Run only in isolated test VMs with disposable virtual disks and synthetic cache fixtures:

1. Record CPU model, vCPU topology, RAM, filesystem, virtual/physical disk topology, kernel, Docker and Rust/.NET versions.
2. Benchmark cache read/write throughput and p50/p95/p99 latency with warm and cold working sets.
3. Measure concurrent HTTP requests, open connections, CPU saturation, RAM pressure, disk queue depth and cache hit/miss behavior.
4. Run log ingestion and storage discovery concurrently; record I/O amplification and backpressure.
5. Repeat each case at least three times and publish raw results, scripts, configuration and confidence ranges.

## Current conclusion

Performance readiness is **unverified**. No production capacity target should be advertised until the benchmark plan is executed on representative hardware.
