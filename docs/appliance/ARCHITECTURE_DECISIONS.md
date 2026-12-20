# XCache Appliance Architecture Decision Record

Date: 2026-12-19
Status: Accepted
Branch: feature/xcache-appliance-lan-separate-storage

## Decisions

1. One bootable ISO installs the operating system and appliance control plane. Cache disks are not required at installation time and can be added later from the Web Management UI.
2. Management access is LAN-only. The management service binds only to an explicitly selected private LAN address/interface. It must not listen on wildcard/public interfaces. Host firewall rules restrict access to configured LAN subnet(s). No WAN exposure, cloud relay, or public reverse proxy is part of the appliance design.
3. Cache storage uses independent disks. Each disk has its own filesystem, UUID, mount point, health state, and lifecycle. No RAID, LVM striping, mergerfs, union filesystem, or automatic pooling combines cache disks.
4. No destructive storage action is automatic. Discovery is read-only. Formatting, filesystem creation, repartitioning, wiping, or changing an existing filesystem requires an explicit administrator action, a second confirmation showing the exact device identity and serial/WWN, and final server-side revalidation immediately before the operation.
5. The OS disk and cache disks are separate roles. The installer must never select a cache disk as an OS target implicitly. Cache disks are excluded from unattended OS installation.
6. Existing cache data is preserved. Existing XFS volumes are discovered by UUID and reported as existing data. The appliance must not format them during first boot or migration.
7. Storage is added after installation. The Web UI supports scanning for newly attached disks, inspecting filesystem/UUID/serial/size/mount state, assigning an independent mount point, and safely mounting/unmounting only when not in use.
8. Cache-engine integration is capability-gated. A disk may be mounted and monitored independently before it is added to the active cache path. Do not assume LANCache Monolithic supports arbitrary multiple cache roots; validate engine configuration and behavior before enabling multi-disk cache routing.

## Storage lifecycle

discovered -> inspected -> eligible | existing-data | system-disk | mounted | in-use | unsupported | unhealthy

- discovered: read-only block-device inventory.
- inspected: filesystem, UUID, label, serial/WWN, model, size, transport, mount points, and read-only state have been probed.
- eligible: empty/unformatted or supported and intentionally selected.
- existing-data: recognized filesystem with data; read-only by default until the admin chooses a non-destructive mount.
- mounted: mounted at its own stable path, for example /mnt/xcache/disks/<uuid>.
- in-use: referenced by a cache service/container; unmount is blocked.
- unsupported / unhealthy: operation is blocked and a reason is displayed.

Mount paths are stable and derived from filesystem UUID, not /dev/sdX enumeration. Device identity is rechecked by UUID plus serial/WWN before any write operation.

## LAN-only management security

- Bind the UI/API to the configured LAN interface address, not 0.0.0.0 or ::.
- Reject loopback-only, link-local, multicast, unspecified, and public addresses as the management bind target.
- Restrict ingress to explicitly configured LAN CIDRs in the host firewall.
- Require authenticated administrator sessions; protect state-changing endpoints against CSRF and enforce authorization server-side.
- Do not expose Docker socket, shell, raw command execution, or arbitrary file paths to the browser.
- Privileged operations run through a narrow root-owned helper with fixed operations and validated arguments.
- Audit every storage mutation with actor, timestamp, device identity, requested action, result, and reason.
- If the LAN interface/address disappears, do not silently rebind to all interfaces. Keep the service stopped or bound only to the last validated private address and report recovery instructions locally.

## First release scope

- First boot setup and LAN address selection.
- Read-only disk discovery and detailed disk inventory.
- Independent mount/unmount for supported existing filesystems.
- Formatting, repartitioning, wiping, filesystem repair, force-unmount, and lazy-unmount are deferred from the first release. They remain disabled until a separately reviewed destructive-operation design, two-step confirmation UI, serial/WWN revalidation, and recovery tests are implemented.
- Storage health/capacity dashboard.
- Add/remove a disk from XCache service configuration only after compatibility validation.
- Backup/restore status and service health.
- No remote/WAN management and no pooled/striped storage.

## Acceptance criteria

- A machine with only an OS disk installs and boots successfully.
- Additional cache disks can be attached after installation and discovered without reboot where supported.
- Adding/removing a disk never changes another disk's filesystem or data.
- Disk order changes across reboots do not change mount identity.
- Existing XFS cache disks are detected and are never formatted automatically.
- The Web UI/API is unreachable from non-LAN interfaces and public networks.
- A missing LAN address does not cause a wildcard bind.
- An in-use disk cannot be unmounted.
- Every destructive operation is explicitly confirmed and revalidated server-side.
- Automated tests cover device identity changes, duplicate UUIDs, mount conflicts, system-disk exclusion, authorization, CSRF, and firewall/bind behavior.


## First-boot LAN selection and firewall enforcement

The appliance image must automatically select the unique private address on the unique default-route interface. Prefer exactly one RFC1918 IPv4 address; if none exists, accept exactly one IPv6 ULA. If the interface or address is ambiguous, setup fails closed rather than binding to all interfaces.

The selected address and CIDR are stored in /etc/xcache-appliance/network.env, owned by root with mode 0600. The first-boot service must never overwrite an existing network configuration automatically.

A dedicated nftables table restricts the published management port (TCP/8080) for both direct host-proxy input and Docker DNAT forwarding. The Docker systemd service is ordered after and requires the LAN firewall service on the dedicated appliance image. If LAN discovery or firewall setup fails, Docker must not start on the appliance image. Other host/container traffic is outside the XCache management-port rules.

## Cache volume helper boundary

A privileged host helper may mount or unmount only an explicitly selected existing XFS/ext4 partition. It requires the filesystem UUID and matching /dev/disk/by-id alias, rejects duplicate UUIDs, checks root/boot ancestry, and derives the only mount path from the UUID. It must block unmount when any Docker container or host process uses the volume. The browser never invokes this helper directly; only authenticated and authorized backend endpoints may broker fixed operations over a restricted local IPC channel.

Formatting, wiping, partitioning, filesystem repair, force-unmount, and lazy-unmount remain disabled until a separately reviewed destructive-operation design is approved.
