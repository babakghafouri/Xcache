# Future signed data/schema compatibility attestations

## Current deliberate boundary

The once-enrolled stable web channel only replaces the signed Backend/Frontend pair
when the complete conservative schema fingerprint is unchanged. The fingerprint
includes Backend/common/Collector Python and SQL code, dependency declarations and
Dockerfiles. It therefore refuses *ordinary backend bug fixes too* if those files
change, even if a human believes no database migration is needed. Frontend-only
releases and equivalent rebuilt Backend code remain eligible. The installer does
not assume that unchanged container names or a healthy HTTP endpoint imply data
compatibility.

The existing signed manifest, fixed image repositories, immutable OCI digest and
image ID verification, exact approved Compose/environment, actor-bound explicit
web confirmation, and health/rollback tests remain mandatory. No automatic
installation or automatic reboot is enabled. Initial real legacy VM, ClickHouse,
and out-of-band snapshot/recovery rehearsal remains required before enrollment.

## Proposed compatibility attestation (not implemented)

A separate protected publishing workflow may eventually issue an independently
reviewed, detached signed attestation for a *specific* old-to-new compatible
transition. It must not be a generic `compatible: true` field that bypasses the
current fingerprint check. A root-reviewed policy would pin the public verifier
key for compatibility attestations separately from the release signing key.

Proposed canonical fields:

- Schema/version of the attestation, fixed repository, old and new exact
  signed release manifest SHA-256, stable versions and commit IDs.
- Old and candidate Backend/Frontend immutable OCI digests, exact image IDs,
  source schema fingerprints and effective configuration/profile contract.
- Database/Collector version and schema fixture identity, compatibility class
  `no-data-migration`, expected application schema (old and new) and invariant
  checks. The attestation must explicitly reject unknown versions and scopes.
- Exact successful validation workflow IDs, run IDs and tested image artifact
  checksums; exact predecessor-to-successor upgrade and reverse rollback test
  result, database fixture canary hashes, and independently reviewed recovery
  evidence. The verifier must confirm these IDs/artefacts in the fixed
  repository, not trust a caller-provided title or a generic CI success.
- Timestamp, expiration and reviewer-controlled signature. Verification is
  independent of ordinary release metadata; no acceptance of unsigned or
  unrecognized releases.

The test should build the candidate once, assemble the exact predecessor web
images + matching database and Collector versions in an isolated legacy-shaped
VM, seed representative schema and data, capture schema DDL and invariant
canaries, run the actual two-service replacement under the exact sandbox with
siblings alive, verify startup and application APIs, verify the expected schema
and data invariants, verify reconnect/actor-bound approval and durable progress,
force failure and run reverse rollback, then verify the prior application and
data invariants. Test an independently created recoverable snapshot/backup and
restore path, rather than only testing old image tags. The publisher must review
all changed startup/import paths and reject uncontrolled writes or schema
migration. Never test a destructive migration against production.

If an attestation is valid for this exact installed predecessor, the enrolled
policy may accept a changed source fingerprint for only that tested
non-migrating transition. The host still checks live database version/profile,
local pinned release identity, unchanged Compose scope, no active operations,
fresh operator verification of snapshot and independent recovery, signed
immutable images, and explicit typed Web approval. A durable transaction record
must advance the allowed signed baseline and compatible schema fingerprint
atomically after both health checks. Downgrades, mixed/unknown baselines, missing
or stale attestation, unexpected database/schema state, new writable mounts,
unknown host privilege or changed local configuration remain blocked.

## Actual data migration is a different maintenance operation

A real DDL or data migration cannot be made reversible by restoring only the old
Backend/Frontend images. Before enabling such an operation, implement an
independent verified database/VM backup and restore, a migration-specific
reviewed rollback plan with exact schema and data tests, maintenance-window
confirmation, protected recovery channel, and durable recovery state. Until
these are implemented and rehearsed the product worker must fail closed.

The same applies separately to Collector, ClickHouse and LANCache/cache
engine changes; they are not stateless web images and require their own tested
service-specific state, cache-volume, identity, network, schema and recovery
contracts. Neither this document nor a matching publisher signature enables
those actions today.
