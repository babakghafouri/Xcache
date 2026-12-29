# Signed service updates (legacy pilot; one-time enrollment)

The web Update Center can discover a stable signed catalog and request
a reviewed fixed Cache engine or Collector image transition, without
typing a registry tag/digest or running console commands per update.
It cannot update ClickHouse or change arbitrary Compose services. Backend
and Frontend use the separate coordinated product-release path.

**No current production host is enrolled by this source.** Initial
commissioning requires independently verified ESXi console access,
an isolated VM rehearsal matching the deployed topology and maintenance
recovery, and a once-reviewed trust key and pinned baseline. The currently
running mutable tags and locally built images are not enrolled registry
releases. The root operator must establish the exact historical immutable
digest and image ID, add the final image-only override to the real startup
Compose invocation, and recreate the *same* image in a separately approved
maintenance window. Never recreate live services merely to test enrollment.
The installer stages the fixed worker only:

```sh
sudo bash analytics/appliance/install-service-update-worker.sh --reviewed-service-worker
```

This does not create an enrollment, publish an image, pull or restart.
Keep the main xcache-ops agent sandbox unchanged.

## Publisher trust and release evidence

A single Ed25519 public key in `/etc/xcache/service-update-public.pem` is
root-owned, reviewed out of band and hash-bound in the local policy.
The signed catalog is discovered only from the fixed latest stable
babakghafouri/Xcache release's `xcache-service-updates.json` and
`xcache-service-updates.sig` assets. Their GitHub metadata hashes and sizes
are checked, then the root worker independently verifies the detached
64-byte Ed25519 signature. No arbitrary browser-provided URI, image name,
tag, command, credential or path is accepted. This branch does not
publish a catalog or release; a missing/unsigned/inaccessible catalog
is explicitly unavailable, not “up to date”.

Catalog schema 1 (illustrative, not valid real digests):

```json
{
 "schema": 1,
 "issued_at": 1760000000,
 "expires_at": 1760003600,
 "services": {
  "cache": {
   "version": "2026.12-tested",
   "sequence": 1,
   "previous": "lancachenet/monolithic@sha256:<exact previous digest>",
   "candidate": "lancachenet/monolithic@sha256:<exact candidate digest>",
   "previous_id": "sha256:<exact previous image ID>",
   "candidate_id": "sha256:<exact candidate image ID>",
   "compatibility": "cache-layout-v1",
   "evidence_sha256": "<SHA-256 of reviewed exact-pair test evidence>"
  }
 }
}
```

The exact paired images are signed **only** after a real rehearsal verifies
successful update and backwards-compatible rollback. Cache publisher
evidence must include unchanged storage layout/objects, MISS→HIT and
persistent HIT, TLS pass-through, static self-loop guard and other
services unchanged. Collector transitions use the fixed repository
`ghcr.io/babakghafouri/xcache-collector` and compatibility contract
`collector-state-db-backward-compatible-v1`: no incompatible SQLite spool,
cursor, deduplication or analytics schema change; verify graceful stop,
new log ingestion, exact event IDs/no duplicate replay and old-image
recovery from the **same retained state**. Require backup/snapshot and
independent recovery of the host and all state volumes before use.
The current fixture tests derive *different fixture image digests from the
same actual code/base* and use genuine registry pulls and replacement;
that is not certification of an unpublished real upgrade pair. The
publisher must retain exact-pair evidence and sign only tested compatible
transitions. The protected source-only workflows described below enforce this separate
service catalog and candidate-specific evidence; no catalog has been signed
or published by implementing them.

ClickHouse is excluded: an actual stateful database-version transition
requires a version-specific migration/downgrade plan and a demonstrated
database backup/restore with the destination version before it can be
exposed. A same-version backup restoration is not proof of downgrade
compatibility.

## Host enrollment (once, not per release)

Root creates the private regular file (0600)
`/etc/xcache/service-update-policy.json` after reviewing the exact legacy
startup configuration and live service identity. Schema:

- `schema:1`, `profile:"legacy"`, `publisher_key_sha`: SHA-256 of the
  reviewed public key bytes.
- `services.cache` and/or `services.collector`: each contains exactly
  `files`, `env_sha`, `config_sha`, `initial_ref`, `initial_id`,
  `sequence`, `mount_uuid`, `guard_unit_sha`, `guard_config_sha`,
  `guard_rules_sha`, `canary`.
- `files`: ordered exact startup Compose basenames with SHA-256 hashes
  of reviewed immutable files, then the final managed image-only override
  (name `docker-compose.cache-update.yml` or
  `docker-compose.collector-update.yml`, with SHA field null).
  Cache project/service/workdir are strictly lancache/monolithic//opt/lancache;
  Collector lancache-analytics/collector//opt/xcache-analytics/analytics.
  For Collector alongside coordinated Product updates, explicitly enroll the
  canonical `docker-compose.product-update.yml` with `sha256:null` immediately
  before the Collector's final override. Its exact two pinned Backend/Frontend
  refs and actual healthy running identities must match the effective Compose
  and reviewed startup invocation. It is never changed by the Collector worker.
  Other legacy override files are explicitly allowlisted. Changing the
  Compose topology or independently modifying a previously reviewed file
  requires re-enrollment; ordinary service releases don't.
- `env_sha`: exact private .env checksum or null only when absent.
  `config_sha`: canonical sorted compact effective Compose JSON hash
  with all service image fields replaced by the literal
  `<reviewed-image>`. The helper checks the complete effective candidate
  changes only the selected service image before and after the operation.
- Initial ref/id: exact digest-pinned repository and local running image
  with that digest already enrolled; sequence is the baseline signed
  release generation. The durable worker record advances this on success
  and prevents repeating a rolled-back transition.
- Cache XFS mount UUID, exact reviewed static legacy guard unit and nft
  source file checksums and normalized actual nft rules digest (strip
  handles/counter totals; preserve rules/hooks). Required active+enabled
  guard before Docker and unchanged actual table throughout.
- Cache canary: reviewed listener IPv4, host archive.debian.org or
  archive.ubuntu.com, exact public file path and SHA-256 of a known
  existing HTTP range response. Worker proves same content and fresh
  HIT in bounded access-log sample, then verifies a genuine TLS
  handshake through the cache for dl.google.com. It refuses to change
  an unhealthy or unverifiable service. Collector canary must be null;
  verify unchanged database schema via metadata-only query.

The source code enforces expected root ownership and exact configuration,
mount kinds/RW flags, bridge/network identity, host port bindings, no
privileged/host-network mode, and unchanged unrelated container IDs.
The independent worker uses the shared durable maintenance lock, typed
60-second actor-bound confirmation, exact catalog/plan token, fixed
one-shot command and protected original image override/rollback tag.
A verified health/HIT/schema failure restores the previous image and
configuration if safe. An interrupted or uncertain worker or changed
schema/unknown override is marked recovery required; no false success
and no other web mutation until independent recovery is reviewed.
No automatic updates, pruning, OS install, database upgrade or reboot.
Do not enable on production until the complete runtime rehearsal and
publisher/registry trust are available.

## Protected publisher workflows (manual; not a deployment)

1. Once the source is reviewed and merged and an exact stable product release
   exists for current main, dispatch **XCache verify actual service pair** for
   one fixed service with two *already published* exact digest references and
   the intended service version and increasing sequence. It performs real
   forward and reverse transitions on the same retained synthetic data/state,
   plus unrelated-service and same-version database recovery tests. A normal
   PR fixture, tag-only test, or synthetic image variant cannot emit the
   immutable actual-pair evidence required for publication.
2. Dispatch **XCache stage tested service catalog**, providing the exact
   latest stable product version, successful actual pair run ID and immutable
   evidence artifact ID per intended service. The stage script verifies current
   main, workflow identity/path, event, successful attempt, same commit and
   artifact checksums, then produces an unsigned catalog and provenance receipt.
3. Independently review the evidence and staged manifest; configure required
   human reviewers and prevent self-review in the repository's `xcache-release`
   protected environment. Keep the same out-of-band reviewed Ed25519 publisher
   private key solely in the environment secret
   `XCACHE_RELEASE_SIGNING_KEY_B64`; never a repo-level fallback. The workflow
   only runs after explicit `PUBLISH TESTED XCACHE SERVICE CATALOG` confirmation
   and environment approval; it refuses publication unless the environment API
   confirms independent required reviewers and self-review disabled. It then
   re-verifies exact main, stable release commit,
   immutable stage receipt and original evidence before signing. It attaches
   exactly the catalog and detached signature to the existing release, refuses
   existing asset names and verifies the uploaded SHA/size. It never creates an
   OCI tag, product release, or contacts a production host.

If current main or stable release changes, the evidence must be rehearsed
and staged again. A failed, expired, missing, synthetic or incompatible pair
cannot be published. This workflow does not itself configure reviewer
protection, enroll a host, or replace a running service. Actual-vendor pair
and publisher approval remain prerequisites; ClickHouse update is excluded.
