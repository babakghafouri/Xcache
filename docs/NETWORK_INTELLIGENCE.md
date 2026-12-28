# XCache Network Intelligence

## Implemented in this feature branch

- Existing Analytics already stores cache-log-derived `country`, `region`, `city`, `asn` and `isp` dimensions.
- Existing collector enriches records offline with MaxMind GeoLite2 City and ASN MMDB files. It caches lookup results in process memory and skips addresses for which Python's `ipaddress.is_global` is false.
- Added a privacy-conscious IP classification module for IPv4/IPv6, RFC1918 private, RFC6598 CGNAT, IPv6 ULA, loopback, link-local, multicast, documentation, reserved and public addresses.
- Added authenticated `GET /api/network-intelligence/ip?ip=...&period=24h` detail endpoint. It returns classification, cache-log-observed GeoIP/ASN/traffic aggregates, and optional RDAP metadata.
- Added an IP lookup panel to the existing Geography/ASN view.
- RDAP is disabled by default. It is not called in the collector's cache request ingestion path and private/non-public IPs are never sent to RDAP.

## Important boundaries

This is an incremental foundation, not the complete world-map and ISP intelligence product requested in the design brief. The current branch does not yet ship a world choropleth, local GeoJSON map assets, virtualized IP table, CSV export, RBAC/role model, IP masking/retention controls, NetFlow/IPFIX/sFlow, IP2Location or DB-IP provider adapters, GeoIP database management UI, or real-time GeoIP deltas. Do not claim these features are complete.

The currently supported local database provider is MaxMind-compatible GeoLite2 City/ASN MMDB through the existing collector. Registration country from RDAP is kept separate from estimated geographic country. ASN organization is not necessarily the subscriber's retail ISP.

## Data definitions

All traffic and client counts in the Geography view are derived from LANCache access logs. They do not represent total ISP traffic, DNS activity, router flows, or a verified count of people/subscribers. IP geolocation is approximate and no individual coordinates are exposed.
