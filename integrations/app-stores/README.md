# Provider telemetry collectors

The telemetry collectors are read-only. The separate Apple bootstrap is opt-in and
activates Apple's own Content Caching service only when explicitly passed --activate.
The Microsoft MCC health collector monitors an already provisioned Microsoft cache node.
None of these tools intercept TLS, install client certificates, rewrite signed URLs,
or change XCache Unbound/LANCache DNS policy.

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

Apple metrics include native Content Caching served-byte counters from Apple's local
Metrics.db. Microsoft metrics include MCC module/test-endpoint health plus optional
device-wide Delivery Optimization counters. Google Play metrics currently describe
lab-device readiness only; they are not payload-cache evidence.

Set `XCACHE_API_BASE` to an HTTPS management gateway that forwards to the XCache
agent's loopback API (`127.0.0.1:8787`), and `XCACHE_API_TOKEN` to the XCache API
Bearer token. Do not expose the loopback agent port or Unbound directly to the public
Internet. The API stores only the latest accepted snapshot per provider in
`/var/lib/xcache/app-store-telemetry.json` by default. The Debian 13 installer provisions
this directory for the restricted `xcache` service account with systemd's
`StateDirectory=xcache`. Override with `XCACHE_APP_STORE_TELEMETRY_FILE` only when
the replacement path is writable by that account.

Telemetry receipt is not cache validation. The API always keeps `cache_enabled=false`
until a separate acceptance process proves local payload delivery.

## Apple App Store — native Content Caching on macOS

Apple's supported App Store cache is Apple's own Content Caching service on macOS.
It is a separate Mac host; the Debian 13 XCache VM cannot run this service. The Mac's
registered region must match the client Apple Account region, and not every region or
content type is eligible.

First, enable Content Caching once in System Settings > General > Sharing so macOS
creates its service account and preferences. Then copy this repository's Apple scripts
to the Mac.

Dry-run the proposed shared-content cache configuration (no changes):

```sh
sudo bash configure_macos_content_cache.sh --cache-limit-gb 500
```

To explicitly apply it and activate Apple's service:

```sh
sudo bash configure_macos_content_cache.sh --cache-limit-gb 500 --activate
```

The script backs up `/Library/Preferences/com.apple.AssetCache.plist`, enables shared
app/update caching, disables personal iCloud caching for this shared ISP cache, sets
the requested cache limit and activates Apple's native service. It leaves the default
Apple cache data path unchanged. To use a dedicated data volume, select it in macOS
Content Caching > Options before production use. The backup path is printed; restore
with `--rollback BACKUP_PLIST`.

Collect native usage evidence on the Mac:

```sh
python3 collect_macos_content_cache.py --window-minutes 10
```

The collector reads Apple's local Core Data Metrics.db in SQLite read-only mode and
reports `bytes_from_cache_to_client`, `bytes_from_origin_to_client`,
`bytes_from_parent_to_client`, `bytes_from_peer_to_client`, bytes served to clients,
and a cache-byte ratio for the selected window. It does not modify the database.
Apple documents that these host-wide metrics are written about once per minute and
that the underlying model may change between macOS releases. If the schema is unknown
or no fresh rows exist, the collector reports an error instead of inventing zeroes.

Optional upload to XCache:

```sh
export XCACHE_API_BASE=https://xcache.example.net
export XCACHE_API_TOKEN='...'
python3 collect_macos_content_cache.py --window-minutes 10 --upload
```

For continuous monitoring, install the root-only LaunchDaemon. It copies the collector
and token into protected system paths and runs the collector at load and every five
minutes:

```sh
sudo bash install_macos_content_cache_agent.sh \
  --api-base https://xcache.example.net \
  --token-file /path/to/xcache-agent-token
```

Remove only the scheduled job (preserving the token and local evidence) with:

```sh
sudo bash install_macos_content_cache_agent.sh --uninstall
```

These are Mac-wide Content Caching counters, not per-app counters. To prove App Store
savings, record a controlled repeat download window from eligible Apple clients and
compare the Mac's cache-served bytes before and after the second client download.
Do not collect Apple IDs or user credentials.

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

## Microsoft Store — Microsoft Connected Cache for ISPs

For an ISP, the supported server-side path is Microsoft Connected Cache for ISPs
(currently preview), not a Debian LANCache DNS rewrite. Microsoft's current
prerequisites specify Ubuntu 24.04 LTS, an Azure subscription and a node created and
provisioned from the Microsoft Connected Cache resource in Azure. The portal creates
the per-node provisioning package and configures client routing by CIDR or BGP.
Microsoft lists Store apps and updates among supported cached content.

High-level deployment:

1. Complete Microsoft's MCC for ISPs onboarding and create a cache node in Azure.
2. Enter the node's publicly reachable IPv4 address, maximum egress and mounted cache
   storage in the portal.
3. Configure the client CIDR ranges manually or establish the documented BGP peering.
4. Download the unique provisioning package/script from that node's Azure portal page.
5. Run Microsoft's provisioning command on a separate Ubuntu 24.04 LTS host. Do not
   run it on the Debian 13 XCache appliance.
6. Wait for the MCC module to deploy, then verify the node in Azure and with Microsoft's
   documented `/mscomtest/wuidt.gif` endpoint.
7. Configure/verify Windows Delivery Optimization clients through Microsoft's supported
   cloud discovery and policy path.

The repository does not contain or fabricate Azure customer IDs, registration keys or
provisioning secrets. Those are issued per node by Microsoft.

Run the XCache health collector on the provisioned Ubuntu 24.04 MCC node:

```sh
sudo bash collect_mcc_isp_health.sh --host <CACHE_NODE_IP>
```

Optional upload:

```sh
export XCACHE_API_BASE=https://xcache.example.net
export XCACHE_API_TOKEN='...'
sudo --preserve-env=XCACHE_API_BASE,XCACHE_API_TOKEN \
  bash collect_mcc_isp_health.sh --host <CACHE_NODE_IP> --upload
```

The collector checks the IoT Edge MCC module and Microsoft's documented test asset.
This confirms node health, not the volume of Microsoft Store bytes served. Use Azure
portal monitoring and a controlled Store app repeat-download test to establish actual
cache delivery and savings. The separate PowerShell collector below reports
device-wide Delivery Optimization counters; those counters may include Windows Update
and other DO-managed content and are not Microsoft Store-specific.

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

- Apple: verify the Mac reports Content Caching active and compare native
  `bytes_from_cache_to_client` counters during a controlled repeat-download window.
- Microsoft: verify the MCC node in Azure, its module/test endpoint, then confirm
  Store-app delivery and measured savings using Azure MCC monitoring and a controlled
  Windows client repeat-download test.
- Google Play: repeat the same eligible package/update from a second test client; prove
  local payload delivery with cache-engine counters and verify package signature
  normally. If the CDN/content is not cacheable, classify it as pass-through.
- Never equate DNS hits, CDN hostname observations, or lower WAN bytes alone with a
  payload cache hit.
