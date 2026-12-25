# GeoIP Privacy and Security

- Treat client IPs as potentially personal data. Restrict dashboard access through the existing authenticated Analytics frontend proxy.
- No external GeoIP API is called by the collector. Local GeoLite2 files are used where present.
- RDAP is disabled by default and is only requested for an explicit IP detail lookup when the administrator enables `XCA_RDAP_ENABLED`.
- Private, CGNAT, loopback, link-local, multicast, documentation and reserved addresses are classified locally and never sent to RDAP.
- The RDAP client accepts only HTTPS bootstrap/registry URLs, validates RIR host suffixes, refuses redirects, caps response size, applies bounded concurrency and caches results.
- RDAP registration country is not geographic location. Abuse-contact details and personal registrant data are not returned; only an indicator that an abuse role exists is surfaced.
- No exact client coordinates are generated or displayed.
- Existing access-log collection may still contain client IPs. Apply host-level retention, access control, backups and legal basis appropriate to the deployment. This feature does not yet add role-based authorization, per-role masking, export auditing, or configurable raw-IP retention.
- The observed cache traffic dataset is not a complete ISP traffic dataset. Do not use it to infer all subscriber browsing or individual identities.
- For GDPR deployments, document purpose, lawful basis, retention, access rights, data processor relationships, and whether external RDAP requests disclose client IPs to registry services.
