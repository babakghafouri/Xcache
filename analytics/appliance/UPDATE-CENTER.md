# Update Center: operator-controlled checks

Three compact panels distinguish local product revision, OS package status, and container images. Unknown values are not represented as "up to date".

The fixed-action APT index worker is **opt-in** for either reviewed legacy or adaptive management profiles. Root must review the configured signed APT repositories, trust settings (including absence of `trusted=yes`/insecure source overrides), and the dedicated worker unit/configuration before running:

```sh
sudo bash analytics/appliance/install-update-worker.sh --reviewed-apt-sources
```

This stages files and reloads systemd unit definitions; it does not start the worker, install packages or restart cache/analytics. The compatible host agent must already be installed. The dashboard's secure management-origin operator can then select **Check for updates**, enter `REFRESH`, and see a serialized job result. The host agent accepts no executable arguments, checks the exact root-owned worker files and rejects systemd overrides. The fixed, dedicated systemd worker has a 180-second limit, normal APT locking, strict filesystem protection with writable package-list/cache directories, no package install command, and standard APT update hooks cleared. Its journal is retained by systemd; check `journalctl -u xcache-apt-refresh.service` after a failed job. A failed worker remains disabled until root reviews and resets the unit failure. Do not retry blindly. Existing host operation jobs serialize this refresh with restart/backup/restore jobs.

**Review upgrade** invokes only `apt-get -s upgrade --no-remove`, never real package installation. A plan with a removed package or malformed output is rejected. Kernel, Docker/containerd, systemd, libc, networking, DNS, Nginx/cache/ClickHouse and new dependencies are flagged for maintenance. Even ordinary package maintainer scripts may restart critical services: therefore all actual upgrades remain gated until a separately rehearsed, explicit maintenance plan exists. No automatic updates, release upgrade, autoremove or reboot is enabled. APT package index timestamp is not proof of freshness.

Per-container Update opens a compact review of actual running ID and locally available digest; unknown remote versions are explicitly shown as unchecked. Production cache/database and custom XCache build tags are protected: no arbitrary repository lookup, image pull, Compose recreation or data migration is exposed. To enable those later requires exact trusted release/publisher provenance, immutable digest, verified Compose configuration, preserved volumes, backup and rollback, health checks and explicit maintenance approval. A local image ID difference is not a version comparison.

CI rehearses APT index refresh and simulation in a disposable Ubuntu container, compares installed-package inventories before/after, and checks that update hooks do not run. Host agent tests verify exact worker bytes, typed one-use confirmation, actor binding, and fixed commands. These tests do not certify a production OS upgrade or a container replacement.
