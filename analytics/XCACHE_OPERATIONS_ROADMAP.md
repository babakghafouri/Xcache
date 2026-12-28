# XCache operations roadmap

Independent design based on observed operator workflows. This branch builds on the existing XCache analytics, not the serving engine. It does not import vendor code, central datasets, license mechanisms or service definitions.

## Delivered by PR #38 (pending CI and deployment)
- Cache control center: selected-range HTTP delivery split, clear cache share, and live CPU/RAM/disk activity driven by real telemetry. Existing capacity, interface throughput and alerts remain intact.
- Service performance: per service HIT requests, delivered HIT/MISS+ bytes, cache share and traffic share separately. Per-service on-disk occupancy is not yet measured and is not estimated from delivered bytes.
- Realtime logs: GeoIP/ASN, service, cache status, and byte-based metrics for the bounded visible buffer. Preserve existing filters and clients detail.
- AI Assistant: opt-in external model analysis of a bounded aggregate snapshot only. No raw request data, credentials, subscriber addresses, command execution or automatic production modifications.

## Next stages (not implemented by this PR)
1. DNS catalog validation and export: compare against the real Unbound allowlisted zones, check A/AAAA routes without changing resolver, show service coverage and distinct HTTP/HTTPS proxy behavior. Staged DNS changes require validation, backup, rollback and explicit scope; avoid broad DNS wildcard interception.
2. Prefill/Replica: rank immutable public objects from local aggregate demand and actual successful cache misses. Apply incremental schedules, bandwidth caps, disk reserve, foreground request priority, origin integrity checks and deduplication. No speculative downloads of authenticated or mutable objects and no downloading copyrighted media.
3. Storage health: use real per-device capacity and read/write counters; evaluate safe checksum validation and controlled refresh of corrupt public objects, low-priority scrub windows, device-health reporting. Do not silently format, erase or modify a production cache disk.
4. Portable encrypted configuration export/import with checksummed manifests, explicit scope, dry run and rollback. Exclude object storage by default; ensure protected settings and machine-specific identities are managed separately.
5. Multiple sites and cache peers: authenticated encrypted pairing, per-site metrics, independent failure behavior; evaluate peer object reuse and cluster membership in an isolated testbed before allowing any production sharing.
6. Apple Content Caching: use vendor-supported Mac capability; design the ISP/public-address topology versus private-address topology and explicit routing preview, enrollment, registration, health and measured App Store hits. No interception of TLS, no automatic changes to MikroTik or the Mac's disk encryption. Pilot before buying hardware; the Linux cache alone does not establish Apple's content cache.
7. Operations: dedicated read-only roles, stronger sign-in, scoped monitoring metrics, alerting, signed updates and a maintenance-window/rollback design. No traffic relay or route changes until validated and explicitly scoped.

## Verification
Every change must preserve Nginx delivery, subscriber DNS and cache data. Validate on a test environment and CI, then deploy only the intended analytics components with backup and rollback. Use actual HIT bytes and comparable observation periods, not request counts, to evaluate cache efficiency; whole-ISP bandwidth savings need an independently measured denominator.
