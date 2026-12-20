# XCache Appliance Productization

This document is the release contract for the single-install XCache Appliance.

## User experience

1. Boot one installer ISO on a dedicated server or VMware VM.
2. Select the operating-system target disk explicitly; cache disks are never selected implicitly.
3. Complete first-boot network discovery or enter a private LAN address in the local setup wizard.
4. Open the LAN-only web console and finish administrator setup.
5. The appliance starts its managed services and reports health before it is considered ready.
6. Add independent cache disks later from the Storage page. Existing supported filesystems are mounted non-destructively; formatting is a separate, explicitly confirmed workflow and is not part of this initial API.

## Required release gates

- [ ] Offline ISO contains the OS installer, appliance packages, pinned container images and checksums.
- [ ] Installer explicitly protects the OS target and all non-target disks.
- [ ] First boot is idempotent and fails closed if LAN selection/firewall configuration is ambiguous.
- [ ] Web management binds only to the selected private LAN address and configured CIDR.
- [x] Storage API requires `AccountHolder`; the global user-role refusal filter rejects user-role mutations and the global antiforgery filter protects state changes.
- [ ] Persist storage mutation audit records in the application's durable audit store; current controller events are structured logs only.
- [ ] Host storage agent accepts only fixed inventory/mount/unmount actions from the API UID.
- [ ] No browser-facing shell, Docker socket, arbitrary paths, formatting, wiping or partitioning endpoint exists.
- [ ] All required containers have health checks and deterministic startup ordering.
- [ ] Reboot, interrupted install, missing cache disk, disk identity change, and failed container startup are tested.
- [ ] VMware BIOS and UEFI install/boot and bare-metal install are verified before release.
- [ ] Release artifacts include SHA256 checksums, build manifest, version, and recovery instructions.

## Storage API

The authenticated API is exposed under `/api/appliance/storage`:

- `GET /disks`: read-only inventory through the host's root-owned Unix socket agent.
- `POST /mount`: mount an existing XFS/ext4 partition after UUID and stable by-id identity validation.
- `POST /unmount`: unmount only after the host helper confirms the volume is not in use.

No format, wipe, partition, repair, force-unmount or lazy-unmount API is exposed. Host-side identity checks remain authoritative; browser validation is never trusted for privileged operations.

## Build strategy

Use Debian 13.8 (Trixie) amd64 as the official OS target. The first deliverable is an online netinst ISO with a hard maximum of 700 MiB; Docker Engine, Compose, the SHA-pinned XCache source snapshot, and container images are downloaded during first boot. An offline profile is a separate future deliverable and must not be conflated with this 700 MiB online ISO.

## Definition of done

A successful CI build is necessary but not sufficient. The release is complete only after the ISO boots and installs in clean VMware BIOS/UEFI VMs, all containers pass health checks, the web console is reachable only from the configured LAN, storage operations pass non-destructive integration tests, and a reboot preserves configuration and service health.
