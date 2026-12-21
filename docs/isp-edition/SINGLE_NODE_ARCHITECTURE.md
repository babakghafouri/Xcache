# XCache ISP Edition — Single-Node Technical Design

Status: Draft / baseline for implementation
Target: 100,000+ subscribers, 5,000 peak concurrent users, 10 Gbps aggregate cache traffic, one physical server.
Upstream engine: `lancachenet/monolithic`
Implementation branch: `feature/isp-monolithic-single-node`

## 1. Design decisions

1. Keep the upstream Monolithic cache engine as the data plane. XCache adds ISP-specific configuration, lifecycle, observability and integration; do not rewrite Nginx or fork upstream behavior unnecessarily.
2. One physical host is the deployment boundary. Nginx, cache storage, local metrics/collector and optional local DNS policy integration may run on this host. Do not imply high availability: the host is a single point of failure.
3. Treat 10 Gbps as an aggregate throughput target to be demonstrated by repeatable tests, not a guaranteed result from configuration values.
4. Treat 100k as provisioned subscriber population and 5k as peak concurrent subscribers. These are not equivalent to 5k simultaneous HTTP requests; measure request concurrency, connection lifetime, hit ratio, object-size distribution and cacheable-domain mix.
5. Cache only explicitly supported/eligible domains and protocols. SNI passthrough does not decrypt HTTPS and does not make HTTPS payloads cacheable. Never transparently intercept TLS or install subscriber certificates.
6. On cache failure, ISP routing/DNS policy must fail open to the normal origin path. A cache outage must not become an Internet outage.

## 2. Upstream baseline findings

Reviewed upstream files at the time of this design:
- `Dockerfile`: defaults include `CACHE_INDEX_SIZE=500m`, `CACHE_DISK_SIZE=1000g`, `MIN_FREE_DISK=10g`, `CACHE_SLICE_SIZE=1m`, `NGINX_WORKER_PROCESSES=auto`.
- `overlay/etc/nginx/nginx.conf`: `worker_connections 4096`, `multi_accept on`, `epoll`, `aio threads`, `sendfile on`, `tcp_nopush on`, `tcp_nodelay on`, `keepalive_timeout 65`.
- `overlay/etc/nginx/conf.d/20_proxy_cache_path.conf`: one cache zone, `levels=2:2`, `loader_files=1000`, `loader_sleep=50ms`, `loader_threshold=300ms`, `use_temp_path=off`.
- `overlay/etc/nginx/sites-available/cache.conf.d/root/20_cache.conf`: 1 MiB slice default, cache lock enabled, stale-on-error behavior, revalidation enabled, and 40 GiB max temp file size.
- `overlay/etc/nginx/sites-available/30_metrics.conf`: Nginx stub status on port 8080.

These defaults are a starting point only. In particular, do not raise cache index size, worker connections, cache slice size or disk limits without memory, file-descriptor, storage and load-test evidence.

## 3. Logical architecture (one host)

- ISP subscriber network / BNG / edge router
- Policy DNS / domain steering: return the cache host only for approved cache domains; normal resolution remains the fallback.
- XCache ISP supervisor: validates configuration, starts/stops the container, checks health, exposes safe status and manages upgrades/rollback.
- Monolithic Nginx data plane: HTTP cache and SNI passthrough for supported traffic.
- Dedicated cache filesystem(s): directly mounted host filesystems bind-mounted into `/data/cache`; logs and metadata on separate paths.
- Local telemetry: Nginx status + structured access logs + host metrics; aggregate into XCache Analytics / ClickHouse without making ClickHouse part of the request path.

The analytics/control plane must never block the cache request path. If analytics is stopped, cache serving continues.

## 4. Provisional host design (must be validated against exact hardware)

- Bare-metal Linux host; avoid running the cache VM on a busy hypervisor for the 10 Gbps acceptance target.
- 25 GbE-capable NIC is preferred for headroom; 10 GbE is the minimum interface class. Confirm switch, optics/DAC, routing and upstream capacity.
- Modern high-clock server CPU with sufficient physical cores and NUMA awareness. Initial sizing hypothesis: 32–48 physical cores, subject to packet-rate and cache-hit benchmarks.
- ECC RAM. Initial sizing hypothesis: 128–256 GiB, subject to cache index size, OS page cache and analytics overhead.
- Enterprise NVMe storage with power-loss protection. Use multiple devices and a tested filesystem/layout; do not assume one consumer SSD can sustain 1.25 GB/s writes and mixed random I/O continuously.
- Separate boot, cache, and logs/telemetry storage where practical. Define usable cache capacity and free-space reserve only after the ISP supplies retention and budget requirements.
- Redundant power and cooling are recommended, but do not describe the single host as highly available.

These are planning ranges, not certified minimums. Final BOM depends on whether 10 Gbps means sustained egress, ingress, or full-duplex aggregate, cache hit ratio, average object size and write/read mix.

## 5. Nginx and OS engineering work

### 5.1 Connection and file descriptor budget
- Calculate required sockets as a function of active client connections, origin connections, health/metrics connections and safety margin.
- Set Nginx `worker_connections` and process `RLIMIT_NOFILE` together; also set container/systemd limits and host `fs.file-max`.
- Preserve `worker_processes auto` initially; inspect CPU/NUMA topology and benchmark before pinning workers or IRQs.
- Validate `worker_rlimit_nofile`, listen backlog, accept queue drops, conntrack capacity (if traffic is NATed/redirected) and NIC ring/queue configuration.
- Do not use a fixed connections-per-subscriber assumption as the final capacity proof.

### 5.2 Cache correctness and storage
- Keep the existing cache key and cache-lock behavior until correctness tests prove a change is safe.
- Benchmark slice sizes 1 MiB, 4 MiB and 8 MiB using representative object sizes and range requests; retain 1 MiB if larger slices hurt concurrency, cache reuse or latency.
- Size `keys_zone` from measured cached-object count and Nginx metadata needs; monitor cache loader duration and memory pressure.
- Use `max_size` and `min_free` aligned with real filesystem capacity. Reserve free space for filesystem health and logs.
- Test restart/recovery, cache loader behavior, eviction, disk-full handling, inode exhaustion and abrupt power loss.
- Verify that cache files and logs are on persistent bind mounts, not the container writable layer.

### 5.3 Network path
- Measure throughput and packets per second separately. A 10 Gbps large-file test does not prove small-object/packet-rate capacity.
- Validate RSS/multiqueue, IRQ distribution, NUMA locality, MTU end-to-end, TCP retransmits, drops and CPU softirq saturation.
- Enable/adjust offloads only after testing with the actual NIC/driver/switch path.
- Avoid enabling transparent interception of arbitrary HTTPS traffic.

## 6. ISP integration and safety

- Use DNS policy only for approved cache-domain lists and supported protocols.
- Do not redirect arbitrary domains or all subscriber traffic to the cache.
- Health-based DNS/route withdrawal must have a short, bounded failure-detection window and a normal-origin fallback.
- Port 8080 metrics must bind to loopback or a management-only interface and be firewalled; never expose stub_status to subscribers or the public Internet.
- Keep admin APIs on a separate management interface with authentication and least privilege.
- Minimize subscriber identifiers in logs. Prefer aggregate metrics; define lawful basis, retention and access controls before storing source IPs or per-subscriber history.
- Rate-limit management endpoints and protect the origin path against cache-miss stampedes.

## 7. Observability requirements

Collect at minimum:
- Request count, status class, cache status (HIT/MISS/BYPASS/EXPIRED/STALE), bytes served and response time.
- Inbound/outbound throughput, packets per second, retransmits, drops and interface errors.
- Active connections, accepted/dropped connections, worker CPU and file-descriptor use.
- Cache filesystem used/free bytes, inode use, I/O latency, IOPS and throughput.
- Cache index memory, cache loader progress, eviction activity and error-log rate.
- Health state and last successful origin fetch.

Expose aggregate dashboards and alerts. Keep telemetry asynchronous and buffered so analytics backpressure cannot stall Nginx.

## 8. Acceptance test plan

1. Functional: approved domains cache correctly; unsupported domains bypass; HTTPS SNI passthrough remains end-to-end encrypted.
2. Correctness: Range/Slice, query strings, cache keys, revalidation, stale behavior and cache-lock under concurrent same-object requests.
3. Load: ramp 500 → 1,000 → 2,500 → 5,000 concurrent simulated clients; run both large sequential objects and small-object mixes.
4. Throughput: demonstrate 10 Gbps aggregate in the defined direction(s), with CPU, disk, NIC and latency recorded. Test cache-hit and cache-miss separately.
5. Endurance: sustained mixed load, cache fill, eviction and restart; check thermal throttling and SSD write endurance indicators.
6. Failure: stop Nginx, stop container, fill cache disk, stop analytics, break DNS health check and simulate origin timeout. In all cases, normal subscriber Internet access must continue.
7. Security: metrics not public, admin auth, no TLS interception, no open resolver, no unintended DNS redirection.

No production rollout until the 10 Gbps target and fail-open behavior pass on the actual hardware and ISP traffic profile.

## 9. Implementation phases

- P0 — Freeze baseline and inventory: pin upstream image/source version, capture current configs and define rollback.
- P1 — ISP profile: add a separate configuration profile, safe resource-limit controls, management-only metrics and validation scripts.
- P2 — Telemetry: structured access log fields and host/Nginx metrics; asynchronous ingestion into XCache Analytics.
- P3 — DNS/health integration: approved-domain policy, cache health probe and fail-open withdrawal.
- P4 — Benchmark and tune: automated functional/load/endurance/failure tests; tune only from measured results.
- P5 — Release: versioned image, migration notes, reproducible build, SBOM, checksums and rollback procedure.

## 10. Required inputs before final tuning

1. Exact server CPU model, physical core count, RAM and NUMA layout.
2. NIC model, port speed, driver, switch path and whether 10 Gbps is egress-only or full-duplex aggregate.
3. Number/type/capacity of cache disks, RAID/controller and filesystem.
4. Expected cacheable domain list and traffic mix (large downloads vs many small objects).
5. Required usable cache capacity and retention policy.
6. Whether DNS is already controlled by the ISP and how BNG/routers will fail open.

## 11. Non-goals for the first release

- Multi-node clustering and distributed cache coherence.
- Decrypting or intercepting subscriber HTTPS.
- Per-subscriber billing/accounting.
- Predictive prefetch until cache-domain policy, legal review and traffic telemetry are in place.
