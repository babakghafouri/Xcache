# App Store Integration — Lab and Acceptance Runbook

This runbook separates development simulation from real provider validation. Never
promote a provider to cache-enabled based only on DNS observations, CI success, or a
single successful download.

## Current implementation state

- The Rust agent exposes authenticated `GET /api/v1/integrations/app-stores`.
- The Control Center displays provider capability and readiness cards.
- The API intentionally reports `cache_enabled=false`, `validation=not_run`, and
  zero measured WAN savings for every provider until a real validation pipeline exists.
- TLS interception, client CA installation, and App Store DNS rewrites remain disabled.
- Apple requires a separate macOS Content Caching host. Microsoft requires a supported
  Windows Delivery Optimization deployment. Google Play and other Android stores are
  validation-only.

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
2. Enable Content Caching using macOS Sharing settings.
3. Ensure the network permits Apple content-cache discovery and required service
   traffic according to Apple's current deployment documentation.
4. Download the same eligible update/package from two supported test clients.
5. Compare the Mac's cache-served data counters before and after the second download.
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

### C. Microsoft Store

Use a Windows 10/11 test client and a supported Delivery Optimization configuration.
Where a Windows Connected Cache deployment is required, use the appropriate supported
Windows/Edge/enterprise infrastructure rather than pretending Debian LANCache is a
native Delivery Optimization server.

Verify peer/cache delivery using Windows' supported Delivery Optimization status and
diagnostic counters. XCache may monitor a documented external agent in a later stage;
the current API does not claim that this integration is installed.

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

Until then the runtime must report cache disabled and measured WAN savings as zero.
