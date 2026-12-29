# Update Center: operator-controlled checks

The green/white Update Center shares the secure sign-in palette. It shows the product revision, system update status and plain service names without image tags, IDs or digests. Unknown values are never represented as up to date. The progress display uses confirmed server stages; 100% is shown only when the corresponding operation really completed.

The fixed-action APT index worker is **opt-in** for either reviewed legacy or adaptive management profiles. Root must review the configured signed APT repositories, trust settings (including absence of `trusted=yes`/insecure source overrides), and the dedicated worker unit/configuration before running:

```sh
sudo bash analytics/appliance/install-update-worker.sh --reviewed-apt-sources
```

This stages files and reloads systemd unit definitions; it does not start the worker, install packages or restart cache/analytics. The compatible host agent must already be installed. The dashboard's secure management-origin operator selects **Check for updates** once. The browser obtains and immediately consumes the actor-bound REFRESH nonce; no hidden or delayed confirmation field is needed for this index-only check. The exact origin/operator checks and serialized job record are unchanged. The host agent accepts no executable arguments, checks the exact root-owned worker files and rejects systemd overrides. The fixed, dedicated systemd worker has a 180-second limit, normal APT locking, strict filesystem protection with writable package-list/cache directories, no package install command, and standard APT update hooks cleared. Its journal is retained by systemd; check `journalctl -u xcache-apt-refresh.service` after a failed job. A failed result remains visible. The exact trusted worker may be retried after the operator reviews the failure; active/activating units and concurrent jobs are still refused. The corrected unit omits the explicit User=root/Group=root directives, using the system service's default root identity: Ubuntu 26.04 systemd with the full hardening combination dropped effective CAP_SETUID when root was explicit. This preserves NoNewPrivileges, the APT _apt sandbox, all write/address/capability protections. The opt-in installer accepts only the exact old unit bytes for this migration. Existing host operation jobs serialize this refresh with restart/backup/restore jobs.

**Review upgrade** invokes only `apt-get -s upgrade --no-remove`, never real package installation. A plan with a removed package or malformed output is rejected. Kernel, Docker/containerd, systemd, libc, networking, DNS, Nginx/cache/ClickHouse and new dependencies are flagged for maintenance. Even ordinary package maintainer scripts may restart critical services: therefore all actual upgrades remain gated until a separately rehearsed, explicit maintenance plan exists. No automatic updates, release upgrade, autoremove or reboot is enabled. APT package index timestamp is not proof of freshness.

Service Update opens a short review. Unknown remote versions stay unchecked; a local image difference is not proof of a newer release. Cache engine, ClickHouse, Collector and Backend cannot be recreated from this interface. Collector has persistent state and writes the database; these need a separate data/recovery rehearsal. Frontend also remains disabled unless an exact, expiring root-reviewed release and the optional worker described below are present.

CI rehearses APT index refresh and simulation in a disposable Ubuntu container, compares installed-package inventories before/after, and checks that update hooks do not run. Host agent tests verify exact worker bytes, typed one-use confirmation, actor binding, and fixed commands. Real Docker CI additionally exercises the stateless Frontend worker against synthetic pinned images in an isolated registry, including a failed health check and restoration of the previous release, inside a transient systemd service with the host agent's existing security restrictions and fixture-only writable paths. These tests do not certify production OS upgrades, real production release compatibility, persistent-state migrations, or the adaptive appliance enrollment.

## Opt-in reviewed Frontend update (legacy profile only)

This is the first actual container replacement scope; it is deliberately not a generic Docker control. It does **not** make every service updatable or enable production updates automatically. The live XCache custom local image tags are not an approved registry release. Before using this feature on any real host, rehearse the exact legacy topology in an isolated VM with separately verified Snapshot/backup coverage, independent recovery console, all five services, cache HIT and TLS pass-through canaries. The commissioning operator must explicitly approve the maintenance window, release provenance and version compatibility. Do not copy multi-terabyte cache objects or subscriber data into the lab.

Only the stateless, health-checked Frontend may be replaced. A root operator must independently enroll `docker-compose.frontend-update.yml` as the **last** Compose file in the exact existing legacy startup invocation and recreate the previous version during a separately authorized lab/maintenance window. The file must contain only the pinned previous release, for example:

```yaml
services:
  frontend:
    image: registry.example/xcache/frontend@sha256:<reviewed-previous-digest>
```

The previous and new artifacts must be distinct immutable digests from the same repository; root verifies their trusted publisher, reviewed build/CI, release notes, and recovery compatibility. No request can specify an image or target. The current running Frontend must already have the exact enrolled Compose labels, the previous pinned digest and matching image/container identity, no mounts, no privilege escalation or host namespaces, and a healthy Compose health check. Unknown configuration scopes fail closed. Existing legacy profiles/config checks, guard and all service health/restart policies must pass the host agent's preflight.

The optional helper can be staged by root after the above rehearsal and review:

```sh
sudo bash analytics/appliance/install-frontend-update-worker.sh --reviewed-frontend-release
```

This stages only the fixed verified helper bytes, not a plan, pull or restart. The helper is deliberately unavailable in adaptive profiles. The root-only plan file `/etc/xcache/frontend-update-plan.json` must be a regular single-link file mode 0600, with exactly these fields:

- `schema: 1`, `profile: "legacy"`, `expires_at`: integer UNIX timestamp no more than 24 hours ahead.
- `previous`, `candidate`: exact same-repository pinned digest references.
- `container_id`, `image_id`: exact running previous container and image identities.
- `files`: ordered list of objects containing only `name` and `sha256`, matching the running Compose labels. Allowed files are `docker-compose.yml`, optionally `docker-compose.override.yml` and `docker-compose.operations.yml`, and the final `docker-compose.frontend-update.yml`.
- `env_sha`: SHA-256 of root-only `.env`; `config_sha`: SHA-256 of the UTF-8 compact sorted JSON output of the exact reviewed `docker compose ... config --format json` (same fixed project directory/name, env file and ordered Compose files).

Never expose the resolved Compose config, environment or credentials. The review plan is host-specific and single-use; do not generate or install it automatically from a browser. The agent accepts only a one-use, actor-bound challenge for the root plan's current hash; the operator types UPDATE and independently confirms recovery-console access.

The worker compares immutable Compose config and current identity before pulling. The old override and a recovery tag/record are preserved in root-only state. It pulls only the approved digest, checks that the effective config changes *only* the Frontend image, persists the override atomically, and recreates only Frontend (`--no-deps --no-build --pull never`). Other container IDs must remain unchanged, and the new stateless Frontend must become Healthy. A failed replacement restores the exact previous override and image and verifies the previous healthy result. No service is stopped if preflight fails. Do not prune images, run other Compose operations or alter network/configuration concurrently during maintenance. Interruption or unknown configuration is not reported as success; the durable recovery record remains in `/var/lib/xcache-ops/frontend-update-state.json` with the original override and recovery tag retained. If the record says recovery required, do not retry or remove the marker until an independent root operator has verified and recovered the host. A dashboard disconnect/relogin may happen; the new session recovers actor-bound job status from the host agent. Percentages are not invented during download/replacement; the UI follows the actual worker's confirmed stages, and rollback is never labeled an update success.

Real package installation is still not implemented. Even a pinned same-release package list can trigger maintainer-script actions that restart Docker/network/systemd or change boot behavior. A separately implemented and rehearsed signed immutable package transaction, exact package/version review, durable backup/Snapshot and independent recovery, lock and restart controls are required before the actual OS Update action can be enabled. Distribution upgrades, filesystem mutations, cache/database replacements and automatic upgrades remain outside this milestone.

## Product release discovery and separate kernel view

Check now fetches only the fixed public `babakghafouri/Xcache` stable GitHub release, exact tag/commit, manifest and signature asset checksums, and seven successful workflow IDs. The source revision and exact running image IDs are compared to the published release. A missing latest stable release is not an up-to-date result; the fixed public repository metadata distinguishes no publication from unavailable access. A diverged, mixed, source-only match, ahead, unverified or unavailable status is explicit. The dashboard can notify about a verified published newer source. A bounded cache and manual cooldown prevent repeated API load; no release is installed or published by checking. Signature trust and reviewed installation are independent controls.

Kernel candidates from the signed local package-index inventory are separate from regular OS packages. The running kernel, installed kernel image package versions and actual reboot marker are separate facts. Kernel installation is intentionally not exposed through the narrow OS worker; no automatic reboot. Review snapshot and independent recovery as a separate maintenance operation.

### Preparing and publishing an official product release

No stable release is created by ordinary CI. The repository maintainer first merges reviewed source to main, runs all seven validation workflows for that precise main commit and explicitly dispatches **XCache stage tested product release** with a fresh vMAJOR.MINOR.PATCH and that commit. The stage builds Backend and Frontend, labels the exact source revision and version, runs the existing real analytics smoke against those exact prebuilt images, and uploads an immutable GitHub Actions artifact containing both image archives and a SHA-256 stage record. It has read-only GitHub permissions, no registry credentials, no signing key and no publication/deployment actions.

A separate, manually dispatched **XCache explicitly publish tested product release** requires the exact current main commit, successful stage run ID, immutable artifact ID, version, the literal PUBLISH TESTED XCACHE RELEASE confirmation and the protected xcache-release environment. Before enabling publication, configure required human reviewers, restrict that environment to main, configure the Ed25519 private signing key in XCACHE_RELEASE_SIGNING_KEY_B64 and securely provision its corresponding *public* key to each approved installation. Registry packages must be accessible to authorized hosts without exposing credentials. Never commit the private key.

The publish workflow checks the exact stage workflow and artifact provenance, tests and archive hashes, loaded image identities and labels, publishes only the exact tested web images to the two fixed GHCR repositories, verifies their immutable registry digests, signs the canonical release manifest and verifies uploaded asset checksums. Only then does it make that draft release stable. An interrupted or failed publication is not a successful release and must be reviewed before retrying. No host is contacted. The release checker also validates the stable tag's commit, exact CI runs and artifact checksums; installation additionally requires independent root signature trust and local recovery preflight.
