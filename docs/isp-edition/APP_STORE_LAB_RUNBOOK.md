# App Store Integration — Lab and Acceptance Runbook

This runbook separates development simulation from real provider validation. Never
promote a provider to cache-enabled based only on DNS observations, CI success, or a
single successful download.

## Current implementation state

- The Rust agent exposes authenticated `GET /api/v1/integrations/app-stores`.
- The Control Center displays provider capability and readiness cards.
- The API intentionally reports `cache_enabled=false` and `validation=not_run`
  until controlled provider-specific repeat-download evidence is accepted. Unmeasured
  WAN savings remain null / not measured, never fabricated as zero.
- TLS interception, client CA installation, and App Store DNS rewrites remain disabled.
- Apple requires a separate macOS Content Caching host; XCache now provides an
  opt-in bootstrap and a read-only native Metrics.db collector.
- Microsoft ISP caching requires Microsoft's Connected Cache for ISPs preview on a
  separate Ubuntu 24.04 host provisioned through Azure. XCache provides a health
  collector but does not issue Microsoft registration credentials.
- Google Play and other Android stores remain validation-only; no generic HTTPS cache
  or TLS interception is enabled.

## Lab strategy without buying devices

### A. Apple

Development can proceed without a Mac by testing the XCache API with a mock service
that returns the documented states: unavailable, reachable, unsupported, and
misconfigured. The mock must be clearly labelled as a simulator and must never count
as proof of Apple payload caching.

For provider acceptance, connect a real macOS host running Apple's built-in Content
Caching service. Verify from macOS that Content Caching is enabled and serving clients,
then confirm the expected cache activity using Apple's own status/usage information.
XCache should only report the external host as reachable when an explicit health
integration has been implemented and verified. Reachability alone is not a cache hit.

Suggested physical test:
1. Use a Mac on the same LAN/VLAN as the test Apple client.
2. Enable Content Caching once in macOS Sharing settings, then run the XCache
   opt-in bootstrap on the Mac with a chosen cache limit:
   `sudo bash configure_macos_content_cache.sh --cache-limit-gb 500 --activate`.
   The script preserves the prior plist and has a rollback command.
3. Ensure the network permits Apple content-cache discovery and required service
   traffic according to Apple's current deployment documentation.
4. Download the same eligible update/package from two supported test clients.
5. Run `collect_macos_content_cache.py --window-minutes 10` before and after the
   repeat download. Compare Apple's native `bytes_from_cache_to_client` counters.
6. Record package identity, client OS versions, timestamps, WAN bytes, and cache-served
   bytes. Do not collect Apple IDs or user credentials.

### B. Google Play

A Google Play-enabled Android Studio emulator is the first-line lab; a physical Android
device is a later confidence test, not a prerequisite for UI/API development.

1. Create an Android Virtual Device using a system image that includes Google Play.
2. Sign in with a dedicated test account; do not use a production user's account.
3. Place the emulator behind a controlled test gateway where XCache can observe
   aggregate DNS and byte counters. Do not install a custom CA or intercept TLS.
4. Select a repeatable, non-sensitive app update with a stable package/version.
5. Capture aggregate flow metadata and WAN byte counters for the first download.
6. Repeat the same operation from a second test client or a clean emulator snapshot.
7. Inspect CDN hostnames, response behavior and XCache/LANCache logs. A DNS cache hit
   is not a payload cache hit.
8. Count a payload cache hit only if XCache's cache engine reports serving the actual
   response bytes locally and the client verifies the package normally.
9. If URLs are signed, per-user, non-repeatable, or the CDN disallows shared caching,
   classify the flow as pass-through and leave cache disabled.

Emulator limitations: emulator behavior can differ from carrier networks, OEM builds,
Play Protect state, hardware-backed attestation, and production rollout cohorts.
Repeat the acceptance test on at least one physical device before general availability.

### C. Microsoft Store — ISP Connected Cache

For ISP-scale Microsoft Store app caching, use Microsoft Connected Cache for ISPs
(preview), not the Windows client's monthly Delivery Optimization counters as a proxy
for server-side cache hits.

1. Complete Microsoft's MCC for ISPs onboarding and create a cache node in Azure.
2. Use a separate Ubuntu 24.04 LTS server/VM; Debian 13 XCache is not the supported
   MCC host OS.
3. Attach and mount the cache storage before provisioning.
4. Configure the node's public IPv4 address, egress ceiling, storage folders and client
   routing CIDRs or BGP in the Azure portal.
5. Download and run the unique provisioning package/command from Azure. Do not copy
   registration keys into this repository or logs.
6. Verify the MCC module with `sudo iotedge list`, check the Azure node health, and
   run XCache's `collect_mcc_isp_health.sh --host <CACHE_NODE_IP>`.
7. Use a Windows 10/11 client with supported Delivery Optimization cloud discovery.
   Download an eligible Microsoft Store app/update, then repeat from a second client.
8. Confirm the request is served by MCC using Azure MCC monitoring and the client's
   supported diagnostics. The `/mscomtest/wuidt.gif` check proves the MCC test endpoint
   is reachable, not that a Store package was served from cache.
9. Record cache-served bytes and WAN bytes from MCC/portal evidence. Keep the provider
   disabled if only health is known but actual Store payload savings are not proven.

## Acceptance record

For each provider, record:

- Provider and integration mode.
- Client OS / version and test environment (emulator or physical).
- Exact package/update identifier and version (no user credentials).
- First-download WAN bytes.
- Second-download WAN bytes.
- Confirmed local cache-served bytes from the provider/cache engine.
- Client package/signature verification outcome.
- Timestamp, test operator, and evidence/log reference.
- Outcome: `pass`, `pass-through-only`, `unsupported`, or `inconclusive`.

## Promotion gate

A provider can move to `cache_enabled=true` only when all are true:

1. The provider explicitly supports the selected caching mechanism.
2. The same eligible content is served on repeat request from the local cache/peer.
3. The cache engine's own hit/byte counters confirm local payload delivery.
4. The operating system's package/update signature verification succeeds.
5. No TLS interception, client CA deployment, signed URL rewriting, or unsafe DNS
   redirection is used.
6. A regression test proves unknown endpoints remain pass-through.
7. A rollback switch disables the adapter without changing existing LANCache behavior.

Until then the runtime must report cache disabled and measured WAN savings as
not measured (null), not as an invented zero.
