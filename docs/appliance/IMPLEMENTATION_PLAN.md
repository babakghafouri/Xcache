# XCache Appliance Implementation Plan

Architecture decision: docs/appliance/ARCHITECTURE_DECISIONS.md

## Workstreams

### A. Appliance base and first boot
- Use Debian 13.8 (Trixie) amd64 as the official appliance base; retain Ubuntu work only as historical development.
- Build the online Debian netinst ISO with a strict 700 MiB maximum; install Docker, Compose, pinned XCache source, and container images during resumable first boot.
- Keep OS disk selection interactive; never auto-select or initialize cache disks.
- Build one installable ISO; do not require cache disks during installation.
- First-boot service creates appliance identity, validates network, and starts the management plane.
- Separate OS volume from all cache volumes.
- Keep online/offline media profiles as distinct build targets; do not claim the current 9.7 GB remaster is a minimal or unattended installer.

### B. LAN-only Web Management
- Extend the existing XCache Web/API rather than creating a parallel dashboard.
- Initial setup selects a private LAN interface/address and LAN CIDR.
- Bind Kestrel/reverse proxy to that exact address; firewall allow-list only configured LAN CIDRs.
- No public listener, cloud relay, or WAN management.
- Preserve existing authentication and authorization; add CSRF protection and audit events for mutations.
- Never expose Docker socket or arbitrary shell commands to frontend code.

### C. Independent storage manager
- Inventory block devices read-only using stable udev/by-id metadata.
- Report model, serial/WWN, size, transport, filesystem, UUID, label, mountpoints, read-only state, and whether the device contains OS/root/boot partitions.
- Mount each cache disk independently under /mnt/xcache/disks/<filesystem-uuid>.
- Persist mount configuration by UUID in fstab/systemd mount units; never by transient /dev/sdX.
- Support supported existing XFS volumes non-destructively.
- Do not pool disks with RAID/LVM/mergerfs/union filesystems.
- Require a two-step confirmation for mkfs/partition/wipe and revalidate serial/WWN, UUID, capacity, and mount status immediately before execution.
- Block format/unmount for OS devices, mounted system partitions, active Docker bind mounts, and in-use cache disks.
- Show each disk's capacity and health independently and provide aggregate totals only as a dashboard calculation, never as a combined filesystem.

### D. Cache integration
- Keep newly mounted disks in a staged state until the cache engine's multi-path support is proven.
- Test LANCache Monolithic behavior with multiple independent cache roots and verify write distribution, eviction, restart, and recovery.
- Do not enable a disk in production config based solely on a successful mount.
- Provide a dry-run configuration preview and rollback before applying a cache-path change.

### E. Backup/restore and observability
- Keep ClickHouse and Collector backups separate from cache disk contents.
- Restore matching ClickHouse version/schema and validate row/table counts before declaring success.
- Show Docker, DNS, Analytics, Cache, and disk health independently.
- Backup config and mount metadata without copying the multi-terabyte cache contents by default.

## Milestones / gates

1. Architecture + contracts: accepted ADR, API DTOs, threat model, storage state machine.
2. Read-only inventory: stable device identity, system-disk protection, unit tests.
3. Safe mount lifecycle: mount/unmount existing supported filesystems, UUID persistence, integration tests.
4. Destructive workflow: explicit confirmation, revalidation, authorization, audit, failure rollback.
5. LAN-only control plane: private bind, firewall allow-list, auth/CSRF tests.
6. Cache integration: multi-root compatibility proof and rollback.
7. Installer/ISO: single installable image, first-boot onboarding, no cache disk dependency.
8. VMware validation: BIOS/UEFI boot, install with OS disk only, attach disks after boot, add/mount/monitor separately, restart/recovery tests.

## Safety invariants

- Never format, wipe, repartition, or initialize a disk during installation or first boot.
- Never assume /dev/sdX identity is stable.
- Never combine independent cache disks into a single filesystem.
- Never expose management outside configured LAN CIDRs.
- Never declare production readiness from a successful build alone.


## Progress log

### 2026-12-19 — Appliance branch bootstrap
- [x] Created isolated branch from `feature/xcache-infrastructure-v1`; no changes were pushed to the infrastructure branch.
- [x] Recorded accepted LAN-only management and independent-disk architecture decisions.
- [x] Added a read-only Linux block-device inventory utility using `lsblk` and `findmnt`.
- [x] Added unit tests for system-disk ancestry and mount metadata normalization.
- [x] Added a dedicated GitHub Actions workflow for syntax checks, unit tests, and a read-only command-surface guard.
- [x] Added operator documentation and explicit limitations.
- [ ] Await the first CI run; no test pass is claimed until GitHub reports success.
- [ ] Extend inventory with stable `/dev/disk/by-id` identity mapping, duplicate UUID detection, and richer system-device protection tests.
- [ ] Implement authenticated, audited LAN-only inventory API; no disk mutation endpoints in this milestone.

Current branch comparison: 8 commits ahead of `feature/xcache-infrastructure-v1`, 0 behind. The branch is isolated and has not been merged or deployed.


### 2026-12-19 — LAN bind validation
- [x] Parameterized the manager host-port bind address with `XCACHE_BIND_ADDRESS`, preserving the existing standalone default.
- [x] Added a fail-closed appliance startup wrapper that requires a validated LAN IP and CIDR before starting Compose.
- [x] Added RFC1918 IPv4 / IPv6 ULA, subnet-membership, and invalid-address validation with unit tests.
- [x] Updated CI to compile all appliance Python utilities and syntax-check the startup shell wrapper.
- [ ] Verify the latest workflow run after the workflow YAML formatting correction.
- [ ] Implement and test a persistent host firewall allow-list for the selected LAN CIDR; until then, private-IP binding alone is not the complete LAN-only security boundary.
- [ ] Integrate LAN selection with first-boot persistence and systemd service management.


### Follow-up verification — 2026-12-19
- [x] Inventory workflow run 50517217532 completed successfully: Python compile, unit tests, and read-only command-surface guard all passed.
- [x] LAN validator's six acceptance/rejection cases were executed locally in this work session and passed.
- [x] Corrected the Compose YAML port mapping so the LAN bind expression remains an active `ports` entry (not part of a comment).
- [ ] The later LAN-related GitHub Actions run has not yet been confirmed green; do not mark the LAN CI gate complete.
- [ ] Host firewall allow-list, first-boot persistence, and full appliance integration remain outstanding.

### 2026-12-19 — LAN boot safety and guarded storage lifecycle

- [x] Added read-only disk inventory with /dev/disk/by-id aliases, filesystem UUID collision reporting, and stable device metadata.
- [x] Added fail-closed LAN bind validation for RFC1918 IPv4 and IPv6 ULA addresses.
- [x] Added scoped nftables rules for direct host-proxy and Docker DNAT management traffic on TCP/8080.
- [x] Added first-boot default-route LAN discovery. It chooses one unambiguous private address, writes root-only mode-0600 configuration, and refuses to overwrite an existing configuration.
- [x] Added systemd ordering and a Docker service dependency so the firewall must succeed before Docker starts on the dedicated appliance image.
- [x] Added a root-only storage helper for explicit mount/unmount of existing XFS/ext4 partitions. It requires UUID plus a matching /dev/disk/by-id alias, rejects duplicate UUIDs, protects root/boot ancestry, uses a fixed UUID-derived mount path, and checks Docker/fuser use before unmount.
- [x] Created draft PR #10 against feature/xcache-infrastructure-v1; it remains unmerged and undeployed.
- [x] Appliance workflow run 50518646990 passed all current LAN, inventory, systemd-ordering, and unit-test steps for commit a36c238.
- [ ] Confirm the latest workflow run for the storage-helper commits and the full XCache baseline CI on the PR head.
- [x] Expose inventory and mount/unmount through `/api/appliance/storage`; `AccountHolder` protects the controller, the global user-role refusal filter blocks user-role mutations, and antiforgery protects state changes. The root helper remains brokered through the Unix socket and is not callable from browser code.
- [ ] Add durable audit records for storage mutations. Current controller events are structured application logs only.
- [ ] Validate the socket bind mount and peer UID from inside the actual container on VMware.
- [ ] Add robust tests for block-device identity races, duplicate UUID devices, Docker bind-mount edge cases, and real mount/unmount behavior.
- [ ] Test nftables rules against the actual Docker networking mode on the VMware appliance; no target-host packet-path test has been performed.
- [ ] Build and test the single installable ISO, first-boot onboarding, cache-disk discovery after installation, and reboot/rollback behavior.
- [ ] Prove multi-root cache-engine compatibility before enabling more than one cache disk in the active Cache configuration.

**Current safety status:** no formatting, wiping, partitioning, repair, force-unmount, lazy-unmount, production deployment, or ISO release has been performed. The new storage helper is a guarded privileged CLI only; it is not yet wired to the Web API. CI success is not a substitute for VMware integration validation.


### 2026-12-19 — Host storage IPC boundary

- [x] Added a root-owned, systemd socket-activated Unix IPC agent. The socket is root:www-data mode 0660; the agent checks SO_PEERCRED and accepts only API UID 33.
- [x] The agent exposes only fixed read-only inventory, mount, and unmount actions. It invokes fixed helper paths with argument arrays and no shell.
- [x] Added the systemd socket unit and Docker dependency. Socket activation preserves the socket inode across agent restarts.
- [x] Added the socket bind mount and supplemental group to the appliance Compose startup path; standalone mode defaults to /dev/null and does not expose a host storage socket.
- [x] Updated the appliance CI to validate Compose rendering, systemd socket permissions/ordering, helper contracts, and command-surface safety.
- [x] Appliance workflow run 50519303990 passed on commit c46f855.
- [ ] Complete the .NET Unix-socket client and authenticated administrator-only API endpoints, including durable storage audit records. Until then, the UI cannot invoke host storage operations.
- [ ] Complete full XCache baseline CI on the current draft PR head.
- [ ] Validate the socket bind mount and peer UID from inside the actual container on VMware.



### 2026-12-20 — Productization branch reconciliation

- [x] Reconciled the implementation plan against the current branch: the authenticated .NET Unix-socket client and `GET /disks`, `POST /mount`, and `POST /unmount` endpoints are implemented; the older 2026-12-19 checklist entries above are historical snapshots, not the current state.
- [x] Confirmed the appliance inventory workflow and full baseline CI passed for commit `30c9dccbde1c35f0a4abed9526844607030e46ad`.
- [x] Corrected the README to describe the current API/agent integration accurately.
- [x] Deferred destructive formatting from the first-release scope; no formatting, wiping, or partitioning endpoint is available.
- [ ] Add durable audit records (current implementation emits structured application logs only).
- [ ] Add an appliance-specific Web UI for disk inventory, per-disk state, mount/unmount confirmation, and health; verify the existing generic StorageSection is not incorrectly presented as the appliance disk manager.
- [ ] Test API authorization, antiforgery, IPC peer credentials, and socket permissions end-to-end inside the deployed container.
- [ ] Validate actual mount persistence across reboot and disk re-enumeration on VMware.
- [ ] Prove multi-root cache-engine compatibility, including write distribution, eviction, restart, and recovery, before allowing a mounted disk to become an active cache root.
- [ ] Produce the dedicated clean-install ISO workflow and run the complete installation/first-boot acceptance test on a fresh VMware VM.
- [ ] Keep PR #11 in draft and do not merge/release until all target-host gates pass.

**Current verified status:** GitHub CI is green for the latest documented commit. This verifies build/unit/contract checks only; it does not establish VMware hardware, nftables packet-path, real disk mount, multi-root cache, or clean-ISO installation readiness.


### 2026-12-20 — Debian 13.8 product direction
- [x] Created isolated `feature/xcache-debian-appliance` from the current productization branch; existing Ubuntu branches remain untouched.
- [x] Added Debian Trixie preseed profile with interactive disk selection and first-boot service staging.
- [x] Added a resumable Systemd first-boot provisioning script for Docker, Compose, XCache source, LAN firewall and container deployment.
- [x] Added an online ISO remaster builder with SHA256 verification and a hard 700 MiB output gate.
- [x] Added a dedicated GitHub Actions validation workflow.
- [ ] Verify the custom ISO boots in BIOS and UEFI and actually loads preseed in both menus.
- [ ] Verify Docker installation and first-boot recovery on a clean Debian 13.8 VMware VM.
- [ ] Verify Compose service health, LAN-only exposure, storage IPC, and reboot persistence.
- [ ] Confirm the actual ISO output is <=700 MiB and publish its SHA256.

**Important:** this milestone is the online profile only. Container images are not embedded in the ISO; they are pulled on first boot. The offline profile is not delivered by this change.
