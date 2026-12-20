# XCache Debian 13.8 Productization Decision

Status: Accepted for implementation
Target branch: feature/xcache-debian-appliance
Base: feature/xcache-appliance-productization

## Decision
Debian 13.8 (Trixie) amd64 replaces Ubuntu 26.04 as the OS target for the next
XCache appliance product line. Existing Ubuntu branches and artifacts are retained
as historical work and are not the release target.

## Online ISO contract
Hard maximum: 700 MiB (734,003,200 bytes). The ISO contains Debian 13.8 netinst,
the XCache preseed profile, and first-boot service/script. Docker Engine, Compose,
a SHA-pinned XCache source snapshot, and container images are downloaded after
installation over HTTPS.

The first-boot installer is staged, restartable, records completed stages, logs
all activity, and only marks success after health checks.

## Safety
- OS disk selection and partitioning remain interactive; never auto-select a disk.
- Cache disks are never formatted, wiped, partitioned or initialized.
- Cache disks remain independent filesystems identified by UUID/by-id.
- LAN management is fail-closed and must never bind to public/wildcard addresses.
- Cache disks are mounted later through management; multi-root cache activation
  remains capability-gated until proven.
- First-boot must not overwrite existing config or erase existing cache data.

## Release gates
1. Debian checksum verification and <=700 MiB ISO size.
2. BIOS and UEFI menus both pass preseed arguments.
3. Late command stages/enables first-boot service.
4. Interrupted provisioning resumes safely.
5. Docker signature/repository and Compose install pass.
6. Source archive is pinned to immutable commit SHA.
7. Image pull and Compose deployment pass.
8. LAN firewall is active before management exposure.
9. API, storage IPC, Docker, DNS/cache and analytics health checks pass.
10. Clean VMware install passes BIOS and UEFI; reboot preserves configuration.

GitHub CI is not a substitute for VMware and disk integration testing.
