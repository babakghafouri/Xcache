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

## Safety boundary

This foundation does not bind port 53, inspect or modify host listeners, write live Unbound configuration, run `unbound-checkconf`, reload Unbound, or contact a production host. It is not a DNS deployment or a production-ready sync service.

## Remaining phases

The authenticated XCC API contract and exact active 131-domain profile must be established before XCC domains are included. Then implement versioned API retrieval, dry-run/apply/revert, atomic file replacement, validation/reload/health rollback, and UDP/TCP integration tests in isolated test environments.
