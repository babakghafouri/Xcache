# App Store Cache Integration (XCache / LANCache)

## Goal

Add a safe, observable integration layer for application-store updates across Apple,
Microsoft, Google Play and other Android stores. The goal is to reduce repeated WAN
downloads where the platform exposes a supported local cache or peer-delivery mechanism.

This feature is **not** a promise that every store can be transparently cached by the
existing LANCache nginx proxy. DNS redirection alone cannot turn HTTPS traffic into
cacheable HTTP, and this project must not weaken client TLS validation.

## Current repository boundary

The ISP branch's Debian 13 installer installs the XCache Rust agent and Unbound.
It does not install Apple's macOS Content Caching service or Windows Delivery
Optimization. The repository also contains the LANCache Manager, which reads the
LANCache domain list; that list must not be polluted with domains whose payloads
cannot safely be served by the configured cache.

## Implementation status (current branch)

Implemented:
- Machine-readable provider registry for Apple, Microsoft, Google Play and other Android stores.
- Authenticated capability API: `GET /api/v1/integrations/app-stores` and telemetry ingestion via `POST /api/v1/integrations/app-stores/telemetry`.
- Runtime readiness labels and next-step guidance; all providers remain
  `cache_enabled=false` and `validation=not_run` until real provider tests pass. WAN savings remain `null` / `not_measured` until measured counters are available.
- Control Center cards showing provider readiness, telemetry scope, native platform
  counters and validation state; WAN savings remain not measured until a controlled
  payload acceptance test proves them.
- Opt-in macOS bootstrap for Apple's native Content Caching service, with rollback.
- Read-only Apple Metrics.db collector for cache-served and origin-served client bytes.
- Microsoft Connected Cache for ISPs health collector for an Azure-provisioned MCC node.
- Lab and acceptance procedure in `APP_STORE_LAB_RUNBOOK.md`.

Not yet implemented:
- Automated Apple cache host discovery/remote lifecycle management and per-test
  package attribution; current Apple metrics are host-wide.
- Automated MCC Azure provisioning and portal metrics ingestion; provisioning remains
  an explicit Microsoft portal operation and the current collector reports node health.
- Google Play payload attribution and a supported server-side cache path.
- Final provider-specific repeat-download acceptance and measured savings pipeline.

CI validates Rust formatting, compilation, Clippy, unit tests and Debian 13
compatibility. CI success does not count as provider payload-cache validation.

## Provider feasibility

| Provider | Supported integration path | Debian XCache node | LANCache transparent payload cache |
| --- | --- | --- | --- |
| Apple App Store / Mac App Store | Native Apple Content Caching service on a separate macOS host; XCache bootstrap + Metrics.db collector | Debian 13 cannot host Apple's service | Apple native cache handles supported payloads; no DNS redirect |
| Microsoft Store | Microsoft Connected Cache for ISPs (preview) + Delivery Optimization clients | Separate Ubuntu 24.04 MCC node required | Official MCC cache path; Azure provisioning and payload acceptance required |
| Google Play | No generic ISP cache path validated without provider support | Not validated | Pass-through; no DNS rewrite or TLS interception |
| Other Android stores | Per-provider adapter after CDN and integrity validation | Not validated | Disabled until repeat-download proof |

## Non-negotiable safety rules

1. Never perform TLS interception, install a custom CA on clients, or alter certificate
   validation.
2. Never add an App Store hostname to the LANCache DNS rewrite list merely because it
   appears in a packet capture.
3. Keep provider metadata and cache eligibility separate. A domain can be observed
   without being eligible for cache redirection.
4. Unknown providers and unknown endpoints default to observe-only.
5. Preserve signed package/update verification performed by the operating system.
6. Do not change the existing LANCache cache-domain source or Unbound configuration
   automatically in this initial integration.

## Implementation stages

### Stage 1 — capability registry (this commit)

- Add a machine-readable provider registry at
  `integrations/app-stores/providers.json`.
- Record the actual host runtime, supported integration mechanism, and whether the
  existing Debian XCache node can host it.
- Explicitly default all unvalidated LANCache DNS redirects to disabled.

### Stage 2 — XCache control-plane API

- Add authenticated, read-only provider capability and health endpoints.
- Report configured / reachable / unsupported / not-validated distinctly.
- Keep secrets, client identities and per-device update history out of the public
  status response.
- Do not mutate Unbound or LANCache domain files in this stage.

### Stage 3 — supported platform adapters

- Apple: provision and monitor an external macOS Content Cache; validate native served-byte metrics.tor reachability
  and DNS TXT prerequisites. Do not attempt to install Apple's service on Debian.
- Microsoft: provide exportable Windows Delivery Optimization policy guidance and
  report peer-cache configuration where a Windows management agent is available.
- Google Play and third-party Android stores: run passive endpoint discovery and
  controlled repeat-download tests; only promote a provider to cache-enabled after
  proving cache hit behavior and preserving TLS end-to-end.

### Stage 4 — integration tests and UI

- Add unit tests for provider registry parsing and safe defaults.
- Add integration tests proving unknown/HTTPS-only endpoints are never redirected.
- Add UI cards with support level, host requirement, last validation time and measured
  WAN bytes saved. Never estimate savings when no counter is available.

## Acceptance criteria

- The four provider families appear in the capability registry.
- Apple and Microsoft integrations are represented as native platform mechanisms,
  not falsely advertised as Debian LANCache features.
- Google Play and third-party Android providers remain disabled until validated.
- No TLS interception, custom CA deployment, or unverified DNS redirection is added.
- Existing Steam/Epic/Battle.net/Xbox/Riot cache behavior remains unchanged.
- The feature can be disabled without changing the existing LANCache configuration.

## Primary references

- Apple: https://support.apple.com/en-ie/guide/mac-help/mchl3b6c3720/27/mac/27
- Apple content cache settings and network requirements:
  https://support.apple.com/en-euro/guide/mac-help/mchleaf1e61d/27/mac/27
- Apple enterprise network requirements:
  https://support.apple.com/en-us/HT210060
- Microsoft Store distribution and update mechanisms:
  https://learn.microsoft.com/en-us/windows/apps/package-and-deploy/choose-distribution-path
- Microsoft Delivery Optimization:
  https://learn.microsoft.com/en-us/windows/deployment/do/waas-delivery-optimization
