# XCache ISP Edition — Single-Node Technical Design

Status: Draft / baseline for implementation
Target: 100,000+ subscribers, 5,000 peak concurrent users, 10 Gbps aggregate cache traffic, one Debian 13 VM on VMware ESXi. First install has a 10 GB OS VMDK; cache capacity is added later by attaching additional VMDKs through ESXi and admitting them through the XCache web console.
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

## 4. Initial ESXi VM design and dynamic cache storage

- Install XCache on a clean Debian 13 VM with a 10 GB OS VMDK. Keep OS, application binaries, container layers and logs on this system disk.
- Add cache VMDKs later through VMware ESXi. The Storage Center discovers newly attached devices and presents them for explicit admission; no disk is automatically initialized.
- Use stable device identity (prefer /dev/disk/by-id), whole-disk checks, and an explicit preview/confirmation workflow before any destructive operation.
- The first storage implementation uses read-only inventory. Dynamic disk admission, LVM extension and XFS growth are a subsequent milestone and must not be enabled until safeguards and recovery tests are complete.
- Proposed cache layout: dedicated LVM volume group and logical volume mounted at /srv/xcache/cache, bind-mounted into Monolithic. Keep this cache mount independent from the 10 GB OS disk.
- Linear LVM can concatenate multiple VMDKs but provides no redundancy. Failure of any member may make the complete cache filesystem unavailable. The ESXi datastore must therefore have an appropriate redundant storage design; RAID underneath the datastore is not visible as individual RAID disks inside the VM.
- 10 Gbps is a qualification target, not a guarantee. VMDK provisioning mode, datastore latency/IOPS, controller queue depth, ESXi CPU scheduling and virtual NIC configuration must be benchmarked.
- Do not assume the previous 8 × 10 TB physical RAID10 profile applies to the new VM-first product baseline. It may be used as an underlying datastore design only if separately confirmed.

CPU and RAM values above are planning ranges, not certified minimums. The currently reported host is Xeon E5-2620 v2, 96 GiB RAM, 10GbE-class HPE 560FLR+ (exact SKU/port configuration to confirm), and 8 × 10 TB 7,200 RPM HDD RAID10. The storage array provides about 40 TB decimal usable before filesystem overhead. This hardware is a development/benchmark baseline; 10 Gbps sustained performance is not assumed. Final tuning depends on whether the target is egress-only or full-duplex, cache hit ratio, object-size distribution and read/write mix.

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
- For the reported 40 TB decimal RAID10 usable capacity, start with a conservative cache ceiling around 34 TB decimal and retain roughly 4 TB as a free-space reserve plus additional filesystem/metadata margin; treat these as initial policy values, not fixed partition sizes. Set Nginx `max_size` and `min_free` only after confirming the mounted filesystem's actual usable bytes.
- Do not set `CACHE_DISK_SIZE=40t` blindly: filesystem overhead, RAID metadata, reserved blocks and the chosen free-space policy reduce the safe cache ceiling.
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
5. Endurance: sustained mixed load, cache fill, eviction and restart; check HDD temperature, SMART health, RAID patrol/rebuild activity, controller cache status and latency degradation during sustained mixed I/O.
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

## 12. Confirmed storage profile — 8-disk HDD RAID10

Reported by the operator:
- 8 HDDs, 10 TB each, 7,200 RPM.
- RAID level: RAID10.
- Raw capacity: 80 TB decimal.
- Expected RAID10 usable capacity: approximately 40 TB decimal (about 36.4 TiB), before filesystem and metadata overhead.

Initial logical allocation policy (not a partitioning instruction):
- Cache data ceiling: approximately 34 TB decimal.
- Free-space reserve: approximately 4 TB decimal.
- Remaining margin: filesystem metadata, reserved blocks and operational uncertainty.

Important: RAID10 improves redundancy and parallelism but does not guarantee 10 Gbps throughput. A single failed disk is normally tolerated per mirror pair; simultaneous failure of both members of the same mirror can destroy the array. RAID is not a backup. Confirm controller model, battery/flash-backed write cache, stripe size, drive model, filesystem and mount options. Never change RAID level or initialize/rebuild the array as part of routine tuning without a verified backup and an explicit maintenance plan.

Storage benchmark gates:
1. Record iostat -x, SMART/vendor RAID health, filesystem free bytes and inode use at idle.
2. Measure sequential read/write throughput with non-destructive test files on the mounted filesystem (never raw-device tests on a production array).
3. Measure random read/write IOPS and p50/p95/p99 latency at several queue depths.
4. Run mixed cache-hit reads and cache-miss writes while monitoring await, utilization, queue depth, CPU iowait and Nginx response time.
5. Test a disk failure/rebuild only in a maintenance window with a verified backup and controller/vendor procedure.

If disk latency or utilization saturates before network throughput reaches target, the next upgrade should be a separate enterprise SSD/NVMe hot tier or a larger/faster storage design—not arbitrary Nginx buffer increases.

## 13. Updated product deployment baseline

The VM-first dynamic-storage model above supersedes the earlier bare-metal-first hardware assumptions for the initial XCache product installer. The initial system disk is 10 GB and must never be expanded, reformatted or consumed as cache storage by automatic routines. Cache VMDKs are attached in ESXi and added later through an operator-approved Storage Center workflow. The application must report the cache volume as “not provisioned” until a dedicated cache filesystem is mounted.
