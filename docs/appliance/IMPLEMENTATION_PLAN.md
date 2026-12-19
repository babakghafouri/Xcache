# XCache Appliance Implementation Plan

Architecture decision: docs/appliance/ARCHITECTURE_DECISIONS.md

## Workstreams

### A. Appliance base and first boot
- Reuse the validated Ubuntu 26.04 base, VMware kernel/initramfs drivers, Docker runtime and existing XCache services.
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
