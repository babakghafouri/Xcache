# XCache DNS Engine — implementation contract

Status: design baseline; this document does not change a DNS listener, host configuration, or production service.

## Scope and separation

The DNS Engine is a new XCache-owned control plane. It is separate from the existing read-only Status Check flow and does not assume a separately installed LANCache Manager API.

Two explicit modes are supported:

- **External DNS**: XCache talks to a customer-selected existing Unbound endpoint. Discovery is read-only. The engine never edits that server's files, sends reload signals, binds port 53, or changes its service state.
- **Internal DNS**: a separately provisioned Unbound instance owned by XCache. It may only be enabled after an explicit preflight proves that requested IPv4/IPv6 UDP and TCP bind addresses are free. It never adopts or overwrites an existing listener or configuration.

Mode changes are explicit, versioned operations. Unknown state is reported as unknown; it is never interpreted as an available listener.

## Domain catalog contract

The catalog is a union of three independently attributed inputs:

1. repository-shipped defaults;
2. domains from enabled XCC service profiles;
3. customer-managed custom domains.

Every item retains its source, enabled state, canonical name, record type, target, and provenance. Canonicalization is lowercase IDNA ASCII with a single trailing root dot. Wildcards are accepted only in source formats that explicitly permit them and are not silently converted into ordinary names.

Duplicates are reported with all source references. Conflicting zone policy or record data is a blocking conflict requiring explicit resolution. No input is deleted or overwritten as a side effect of union. The importer must preserve standalone local-data records even when no local-zone exists.

The customer reference snapshot supplied for this work contains 346 unique local-zone directives and 347 unique local-data directives. It includes a standalone local-data record for `pdn.sharezilla.ir`; that record must survive import and export. The cache target shown in this snapshot is configuration data, not a constant. Code and tests must not embed it as an operational default.

The exact XCC service-profile source is a prerequisite for enabling that source in the catalog. A historical inventory in prior files reports 28 services and 138 unique domains, which does not establish the separately stated 131-domain profile. Do not synthesize or trim a 131-domain list. Until its exact source is recovered, the XCC source must report unavailable and contribute no guessed entries.

## Authenticated control API

- All read and write routes require the existing authenticated account-holder boundary; write operations additionally require a DNS-administrator authorization policy.
- Credentials are loaded from secret providers/environment at runtime, never from committed configuration or request bodies.
- Remote source requests require HTTPS, normal certificate validation, bounded response size, strict JSON schema validation, and bearer-token rejection tests.
- Domain source snapshots use ETag and monotonically increasing version metadata. A 304 is a no-change result; a stale version is a conflict, not an overwrite.
- Responses expose structured status, source, version, timestamps, freshness, counts, and sanitized errors. They never echo credentials, private keys, certificate pins, or sensitive connection details.

## Synchronization transaction

A single process-wide async lock serializes sync, apply, revert, and periodic work. The scheduler interval is 60 seconds, but an in-flight transaction is never overlapped.

Each cycle:
1. fetch and validate source snapshots (ETag/304 supported);
2. canonicalize and union all sources without dropping custom records;
3. report source counts, added/removed differences, duplicates, and conflicts;
4. produce a dry-run plan by default;
5. require explicit, version-bound apply authorization;
6. write a same-directory temporary file, flush file data and metadata, and atomically rename;
7. retain a timestamped backup and transaction journal;
8. run `unbound-checkconf` against the candidate configuration;
9. reload only the XCache-owned Internal DNS service;
10. verify process health and normal/cache-domain UDP and TCP resolution;
11. commit the audit record only after all checks pass.

Any fetch, validation, write, check, reload, or health failure restores the last known-good file and reloads the previous configuration where safe. If rollback verification fails, the engine enters a degraded/blocked state and does not retry destructive actions automatically. External DNS mode never performs steps 6–10 against the customer resolver.

## Port and target preflight

Preflight inspects UDP and TCP port 53 across IPv4 and IPv6 wildcard and specific binds. It reports owner/process and address scope where available. A conflict blocks Internal DNS; no service is stopped and no socket is claimed.

The configured cache target is probed on TCP 80 and 443 with bounded timeouts. Its identity and role must be supplied by configuration; historical addresses in notes are not promoted to defaults. DNS tests separately cover ordinary recursion and a selected cache-domain answer over UDP and TCP.

## Dashboard and audit

The DNS view reports mode, configured upstream, configured cache target, catalog counts by source, enabled/disabled counts, last attempt, last success, stale state, last sanitized error, and observed port/health state. Unknown and unavailable are distinct from zero.

Dry-run preview is read-only. Apply requires a fresh version and explicit confirmation. Revert names the exact transaction being reverted and reports its actual outcome. Audit entries include actor, source versions, catalog diff, validation result, backup identifier, apply/revert result, and timestamps; secrets are excluded.

## Required test matrix

Unit tests: parser, IDNA/canonical validation, duplicate reporting, conflict blocking, wildcard rules, standalone local-data preservation, custom-domain preservation, source attribution, and exact count reconciliation.

API tests: authentication/token rejection, HTTPS policy, schema rejection, ETag/304, stale version, bounded payload, and sanitized errors.

Transaction tests: concurrent sync exclusion, dry-run no-write, atomic write, backup creation, checkconf failure, reload failure, health failure, rollback success/failure, audit ordering, revert, and restart persistence.

Integration tests: IPv4/IPv6 UDP/TCP port conflict detection, cache target TCP 80/443 reachability, ordinary DNS UDP/TCP, cache-domain DNS UDP/TCP, and External DNS proving no local writes or reloads.

No test may be skipped to claim completion. CI must run on every resulting SHA. Target-host validation remains a separate user-operated gate; CI is not evidence of production readiness.
