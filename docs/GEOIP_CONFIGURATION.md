# GeoIP Configuration

## Current supported provider

The existing Analytics collector uses local MaxMind GeoLite2 files:

- `GeoLite2-City.mmdb`
- `GeoLite2-ASN.mmdb`

Place them under the configured `GEOIP_DIR` (default Compose path `./geoip`, mounted read-only at `/geoip`). The collector process runs as UID/GID 10001; the files must be readable by that account. The MMDB files are licensed data and must not be committed to Git or included in public artifacts.

The collector has a Python dependency on `geoip2`. When a database is absent or unreadable, it logs a warning and stores Unknown values rather than making an external request. Replace files atomically and restart the collector only after validating the new files. Existing historical events are not automatically re-enriched; a future explicit backfill/migration is required.

## RDAP

RDAP lookups are opt-in. Set `XCA_RDAP_ENABLED=true` in the backend environment and restart the backend to enable the detail lookup endpoint's RDAP section. Default is disabled. Calls use IANA IPv4/IPv6 bootstrap data and a fixed RIR host allowlist, HTTPS-only requests, no redirects, a 1 MiB response cap, bounded concurrency and positive/negative caching. Errors return an unavailable status rather than breaking cache analytics.

Do not enable RDAP for every observed IP. It is intended for explicit administrator lookup only. Validate egress policy and privacy requirements before enabling.

## Not yet supported

IP2Location BIN and DB-IP provider adapters, automatic scheduled downloads, provider selection UI, version/coverage display, atomic rollback management UI and database corruption recovery tests are not part of this initial implementation. Do not put paid keys or database files in the repository.
