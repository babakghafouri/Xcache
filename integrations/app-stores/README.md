# Provider telemetry collectors

These collectors are read-only. They report platform-native state and counters to the
authenticated XCache API; they do not enable payload caching, modify platform policies,
intercept TLS, install certificates, rewrite signed URLs, or change Unbound/LANCache.

## XCache endpoint

The XCache agent accepts authenticated telemetry at:

`POST /api/v1/integrations/app-stores/telemetry`

Required JSON fields:

- `provider_id`: currently `apple-app-store`, `microsoft-store`, and `google-play`
- `agent_id`: 1–64 ASCII letters, digits, underscore or hyphen
- `observed_at`: UTC timestamp string
- `metrics`: non-empty allowlisted numeric/boolean counters

Example Google Play lab-presence payload (this does not validate app payload caching):

```json
{
  "provider_id": "google-play",
  "agent_id": "android-emulator-5554",
  "observed_at": "2026-12-23T15:00:00Z",
  "metrics": {
    "play_store_present": true,
    "google_services_present": true,
    "android_emulator": true
  }
}
```

Apple metrics are limited to `cache_activated`, `cache_used_bytes`, and
`cache_limit_bytes`. Microsoft metrics are limited to documented Delivery
Optimization counters. Google Play metrics currently describe lab-device readiness only.

Set `XCACHE_API_BASE` to an HTTPS base URL and `XCACHE_API_TOKEN` to the XCache API
Bearer token. The API stores only the latest accepted snapshot per provider in
`/var/lib/xcache/app-store-telemetry.json` by default. The Debian 13 installer provisions
this directory for the restricted `xcache` service account with systemd's
`StateDirectory=xcache`. Override with `XCACHE_APP_STORE_TELEMETRY_FILE` only when
the replacement path is writable by that account.

Telemetry receipt is not cache validation. The API always keeps `cache_enabled=false`
until a separate acceptance process proves local payload delivery.

## Apple Content Caching (macOS)

Run on the Mac that hosts Apple's built-in Content Caching service:

```sh
python3 integrations/app-stores/apple/collect_macos_content_cache.py
```

The collector invokes Apple's documented read-only `AssetCacheManagerUtil status`,
`settings`, and `isActivated` commands. It writes a local JSON evidence file.
Use `--upload` only after configuring HTTPS and the API token:

```sh
export XCACHE_API_BASE=https://xcache.example.net
export XCACHE_API_TOKEN='...'
python3 integrations/app-stores/apple/collect_macos_content_cache.py --upload
```

The activation metric is uploaded only if the utility's output matches a known explicit
true/false value. Otherwise, the report remains local and the upload is skipped. Cache
hit/served-byte metrics are not inferred.

## Microsoft Store / Delivery Optimization (Windows 10/11)

Run in PowerShell on a Windows client participating in the test network:

```powershell
.\integrations\app-stores\microsoft\Collect-DeliveryOptimization.ps1 -Output .\xcache-do.json
```

Optional upload:

```powershell
$env:XCACHE_API_BASE = 'https://xcache.example.net'
$env:XCACHE_API_TOKEN = '...'
.\integrations\app-stores\microsoft\Collect-DeliveryOptimization.ps1 -Upload
```

The collector uses `Get-DeliveryOptimizationPerfSnapThisMonth` and uploads only the
allowlisted counters that exist on the host. These counters are device-wide Delivery
Optimization totals and can include Windows Update and other DO-managed content; they
are not specific to Microsoft Store. They are not proof of XCache LANCache hits.

## Google Play / Android Emulator

Use an Android Studio emulator image that includes Google Play. After the emulator is
running and authorized by ADB:

```sh
bash integrations/app-stores/android/capture_google_play_lab.sh ./evidence/google-play-run-01
```

The helper captures build identity, Play Store package metadata and Android network
statistics before/after a manually controlled test run. Run it once before the test and
again after the test, using separate output directories. It does not attribute all
system download bytes to Play Store and does not assert cache hits.

Optional upload records only device-lab presence signals (Play Store installed, Google
Play services installed, emulator vs. physical device); it does not upload raw network
traffic or claim a payload cache hit:

```sh
export XCACHE_API_BASE=https://xcache.example.net
export XCACHE_API_TOKEN='...'
bash integrations/app-stores/android/capture_google_play_lab.sh ./evidence/google-play-run-01 --upload
```

A physical-device repeat test is still required before general availability.

## Provider validation gate

- Apple: verify the Mac reports Content Caching active and use Apple cache-served
  counters/diagnostics to prove a second eligible client download was served locally.
- Microsoft: verify Delivery Optimization peer/cache bytes using the official Windows
  status/performance cmdlets and confirm the test client received bytes from LAN peers
  or a configured Connected Cache. These are native DO results, not XCache proxy hits.
- Google Play: repeat the same eligible package/update from a second test client; prove
  local payload delivery with cache-engine counters and verify package signature
  normally. If the CDN/content is not cacheable, classify it as pass-through.
- Never equate DNS hits, CDN hostname observations, or lower WAN bytes alone with a
  payload cache hit.
