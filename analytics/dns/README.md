# DNS Engine foundation

This directory contains the first, side-effect-free catalog layer for XCache DNS.

## Implemented in this phase

- The default catalog is derived from the user's 17 December 2026 Unbound source file.
- The snapshot preserves 346 unique `local-zone` entries and 347 unique `local-data` names.
- `pdn.sharezilla.ir` remains a local-data-only record; no local-zone is invented for it.
- Domain normalization and validation are centralized in `backend/dns_catalog.py`.
- Default, active-XCC and customer-provided domain names are merged as a union.
- Cross-source duplicates are reported; existing source entries are not silently removed.
- The cache target is an explicit function argument. No operational target address is embedded in the catalog snapshot.

## XCC source provenance gate

The historical materials currently available are not interchangeable:

- The user's requested active XCC profile is described as 131 domains, but its exact export/list has not been recovered.
- A separate historical XCache manager catalog reports 138 unique domains (27 official services plus one custom service). It is not the 131-domain profile and must not be substituted.
- A separate historical Unbound/XCC snapshot reports 259 unique local-zone entries. It is also not the 131-domain profile and must not be substituted.
- The 346/347 default Unbound catalog is a separate source and remains preserved independently.

Until the exact 131-domain profile and its provenance are available, the XCC source set must remain empty/unavailable in generated unions. Do not infer it from any of the historical catalogs or from the default Unbound file. Once recovered, retain the original source bytes/hash, export timestamp or revision, enabled-service state, and canonicalized unique-domain count as provenance.

## Safety boundary

This foundation does not bind port 53, inspect or modify host listeners, write live Unbound configuration, run `unbound-checkconf`, reload Unbound, or contact a production host. It is not a DNS deployment or a production-ready sync service.

Credentials, bearer tokens, certificate pins and private keys must never be embedded in source files, fixtures, logs, or generated configuration. The future API client must use validated HTTPS with normal certificate verification, an injected runtime secret, strict response-schema validation, ETag/version handling, and must never execute commands supplied by the API.

## Remaining phases

Implement the authenticated XCC API client only after the exact active profile contract is established. Then implement versioned retrieval, dry-run/apply/revert, atomic file replacement, validation/reload/health rollback, port-conflict reporting, and UDP/TCP integration tests in isolated test environments. Any host-level action remains an explicit operator task and is outside CI.
