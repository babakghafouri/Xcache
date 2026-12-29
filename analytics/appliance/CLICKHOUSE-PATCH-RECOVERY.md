# ClickHouse update eligibility and recovery proof

Current read-only observed deployed version: **25.8.33.6**. The project runs
ClickHouse in an internal Docker network with the analytics database volume
mounted at /var/lib/clickhouse, Collector persistent state, and fixed
configuration binds. Do not equate an image-list comparison with eligibility
or claim that the current database is up to date.

As checked on 2026-12-29, the official
[ClickHouse security policy](https://github.com/ClickHouse/ClickHouse/blob/master/SECURITY.md)
marks 25.x unsupported. The official
[25.8.33.6 LTS release](https://github.com/ClickHouse/ClickHouse/releases/tag/v25.8.33.6-lts)
exists; the upstream
[25.8 EOL discussion](https://github.com/ClickHouse/ClickHouse/issues/128733)
states that the 25.x line no longer receives the relevant security backports.
Official public registry inspection and the upstream source tag list in the
historical CI confirmed the maximum 25.8 tag is 25.8.33.6. Its vendor registry
digest is `sha256:0152dd511befe6a2c2ef53e930726179669b08116da78500b37c51c96ff5ee77`,
matching the observed deployed repository digest. The official image config
ID (linux/amd64) is `sha256:7eab9ba1be84f152e812ce8f92276154906c89fa3eb347805c110ed2354f8e9c`.
No supported later patch in the running line exists in that verified listing. The supported
26.x lines require a separate release-line migration, not a same-line patch
and not an image-only upgrade. No downgrade or unsupported jump is enabled.

## Disposable historical evidence, not an update release

The independent CI workflow **XCache ClickHouse historical patch recovery
rehearsal** resolves the two fixed upstream full-version LTS releases
25.8.12.129 and 25.8.33.6 using the official release API and public Docker
registry, verifies the exact amd64 image IDs/digests, and runs all DB containers
by immutable digest. It lists the official 25.8 LTS source tags and records
the latest observed patch. The historical candidate is the running version
above, *not* a newer version to install on that server.

The test uses only fresh fixture named volumes, a synthetic credential and
actual XCache schema and Collector. It stops Collector, creates native
database backup, cleanly shuts down old ClickHouse, copies the entire
offline original volume to separate candidate and recovery volumes and
compares their archive digests. The candidate runs on the clone, never on
the backup. Test verifies full table-row/schema fingerprints, actual server
version, read-only config digests and network isolation. It then stops
candidate, boots the old image on its untouched native-format backup,
rehearses native database restore, and resumes Collector against the original
volume while verifying exact unique events including logs added during
downtime. No old image opens state written by the newer image.

This is necessarily a small historical fixture, not evidence that a
future actual patch pair is compatible or that a full production-size
backup fits the host. A failed/missing rehearsal is not approval.

## Required before real web installation

- A supported exact forward patch in the currently installed release line
  (same major/minor, increasing version, distinct signed publisher digest
  and exact local installed identity), with candidate-specific release notes
  and compatibility evidence. An EOL installation needs separately reviewed
  release-line migration. Never promote the historical fixture as a live
  update catalog or silently switch publisher/image/version families.
- Independent usable backup and recovery rehearsal on an isolated copy of
  the actual host's database and configuration; known sufficient separate
  disk capacity for full offline database backup and working copy, checked
  before maintenance. Replica/distributed/external-storage schemas are out
  of scope without an explicit topology-specific plan.
- One-time root trust enrollment and an independent management console.
  No recurring shell command should be required once the worker is safely
  enrolled; web action must be admin-only, preview exact transition and
  maintenance downtime, require typed explicit confirmation and use durable
  exclusive maintenance lock and progress/recovery records.
- Quiesce all DB writers (Collector, Backend if it can write, and any other
  independently verified client), stop database cleanly, snapshot full
  original volume into separately verified storage with config/auth state,
  create fresh candidate copy and test new database on that copy before
  committing the active volume. Retain the original native-format volume
  and immutable old image. Do not remove the old volume automatically.
- If verification fails *before any writer resumes*, revert to untouched
  old volume and old image and verify exact data/schema and services.
  Once any writer resumes against candidate, blindly switching to old
  snapshot risks losing writes. An uncertain post-commit state must be
  marked recovery required; require tested reconciliation/recovery with
  the full current state, not an automatic downgrade.
- Test the actual host agent sandbox, DB/Collector quiescence, durable
  progress across temporary dashboard disconnection, recovery gate,
  production-like volumes and rollback under independent console control.
  The main agent sandbox must not be broadened; no arbitrary image/command
  path or browser-provided credentials. Cache engine must not be stopped.

The web action remains deliberately disabled. No active production worker,
publisher catalog, release, actual host pull/restart, or 26.x migration is
part of this branch. See [ClickHouse backup and restore](https://clickhouse.com/docs/concepts/features/backup-restore/overview)
for the native backup scope; XML-defined access configuration is not included,
which is why recovery also requires full config and data snapshot.
