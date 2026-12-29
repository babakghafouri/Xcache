# Integrated XCache web updates

This integration preserves separate fixed workers for product web releases,
cache engine and Collector, routine Ubuntu packages, and kernel updates. It
does not publish a release or enroll any production worker.

## Shared exclusive maintenance gate

The actual mutation workers use the same root-owned private
`/var/lib/xcache-ops/maintenance.lock` with an exclusive non-blocking flock.
The host agent itself acquires that lock for ordinary maintenance operations,
but never holds it while starting a dedicated systemd worker that needs it.
All Web operations still use actor-bound one-use confirmations and the exact
fixed helper/unit/source hashes. Durable recovery records for each worker,
the actual lock and existing active job status block unrelated mutations,
including after host-agent restart. A corrupt or unresolved recovery marker
fails closed. Index-only checks remain separate, signed and serialized;
APT/dpkg's native locks and pinned plans are not bypassed.

The web panel may reconnect while replacing its own image. Durable worker
stages and actor-specific job records are retained; only a verified completed
operation shows 100%. A refusal, rollback or uncertain recovery is never
reported as successful installation. Optional worker enrollment stays behind
matching isolated VM recovery verification and independent management access.

## Deterministic disjoint analytics image overrides

One explicitly reviewed legacy startup Compose order can enroll both the
product web worker and Collector worker:

1. Exact existing base/approved local operational override files, with
   immutable root-reviewed hashes and private environment.
2. `docker-compose.product-update.yml` (only immutable Backend/Frontend image
   references in the fixed exact canonical shape).
3. `docker-compose.collector-update.yml` (only the immutable Collector image
   reference in the fixed exact canonical shape).

Each policy explicitly enrolls the peer's managed image-only override, not
arbitrary mutable Compose files. The peer must use the exact fixed registry
refs and canonical syntax, match effective config and currently healthy
container IDs/labels. At a new review, the current peer file hash is captured;
only explicitly managed image fields are normalized for the enrolled static
scope. Before/after candidate configuration must differ only in the target
service images, and all sibling IDs must remain unchanged. Changing base
files, environment, order, peer syntax, unapproved refs or actual running
identity blocks the action. Root-reviewed enrollment is required once; routine
matching signed updates do not need a console pull. Cache is a separate
project; ClickHouse remains outside all image replacement scopes.

The integration regression uses the real disposable Collector and ClickHouse
fixture with a synthetic signed health-checked web pair, then verifies
sequential Collector → product replacement and Collector failed-health
rollback under one enrollment. This does not certify an unpublished real
backend migration, cache version or database downgrade. Production requires
the separately documented matching VM and backup/recovery rehearsals.
