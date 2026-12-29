# Existing Docker deployment: explicit legacy operations profile

This is not an adaptive installation. Do not copy appliance systemd units, storage
enrollment, guard rules, disk mappings or .env from another machine. The existing
cache and analytics containers keep their mounts, networks and project names.

## Read-only preparation

The root administrator must review exact local files and create
`/etc/xcache-legacy-ops.json` (root:root 0600), schema 1, with the actual XFS UUID
of `/mnt/lancache` and an `approved` mapping of only reviewed fixed paths to
SHA-256 hashes. The cache Compose and legacy loop guard service are mandatory.
The agent allows only the file names in `LEGACY_FILES`; do not include .env,
password files, databases, logs, keys or arbitrary paths. Files with secret-like
markers are rejected, not redacted or silently included. A new review is required
if approved configuration bytes change. Do not use any automated mass update of
approved checksums. The existing guard must be enabled, active, before Docker,
and all five live containers must have restart policies for reboot.

Use `analytics/appliance/install-legacy-agent.sh` only after CI and a local
rehearsal, with a backed-up configuration. It does not restart cache or analytics,
modify network, install adaptive units, enroll storage, or enable the frontend
relay. Install refuses existing unknown agent/helper paths and GID conflicts.
Keep the same exact HTTPS management origin and original dashboard credentials.
Generate the dedicated relay secret using the reviewed `configure-relay.py` and
the explicit HTTPS origin; preserve the existing local Compose override. Compose
must include `docker-compose.yml`, `docker-compose.override.yml` and
`docker-compose.operations.yml` in that order. Validate effective configuration,
then recreate only Backend and Frontend. Preserve the existing local image tags,
ClickHouse XML, volumes and mounts. The root agent socket is the only new backend
mount; never mount the Docker socket or host root into the frontend/backend.

## Supported legacy controls

- Actual local OS/APT cached candidates and local/running Docker image IDs,
  digest and XCache build versions; no remote registry call, package update,
  pull or upgrade execution route. Upgrade review explicitly states limitations.
- Named individual container restart, including cache restart only with active
  reviewed legacy protection. No arbitrary group restart. Reboot uses the existing
  typed confirmation, rechecks guard, storage and boot policies immediately
  before the fixed systemctl command. Do not test these operations on a live cache
  without an independently scheduled maintenance window.
- Signed same-host backup of exactly reviewed configuration bytes. Restore only
  the reviewed legacy cache Compose file, only for the same XFS UUID, with verified
  guard, explicit actor-bound confirmation, persisted rollback, atomic replacement
  and Compose validation. No restart is performed by restore, no other file is
  written. Unreviewed configuration or archive is refused. This is not portable
  disaster recovery or data backup.
- Storage inspection is read-only: actual mounted capacity and local disks, no
  grow, add, remove, shrink or format. Network has existing read-only status and
  validated preview, no apply. Password rotation supports only the exact reviewed
  three-file legacy Compose project and the standard root-only password helper;
  no rotation occurs during setup.

On rollback, restore the original .env and override, recreate only the previous
Backend/Frontend and stop/disable the newly installed agent. Leave cache,
ClickHouse, Collector, DNS and guard running.
