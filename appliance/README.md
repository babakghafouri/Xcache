# XCache adaptive appliance (pilot)
This directory captures the Ubuntu 26.04 implementation validated on a fresh VMware virtual machine. The standard distribution kernel is retained. The official LanCache monolithic image is pinned to the tested digest. No DNS router rules, private keys, IP addresses, machine IDs, passwords or existing cache data are part of this source tree.

## Installation contract
1. Install Ubuntu Server 26.04 minimal, SSH, security updates, and use a separate system disk.
2. An operator must identify/authorize a separate data device, format it as XFS only if empty/approved, and mount it persistently by UUID at `/mnt/lancache` with `noatime`. **This installer never formats a disk.**
3. Clone the repository to `/opt/xcache-analytics`, check out this branch, review the script, and run `sudo bash appliance/install.sh` (or `--analytics` to build the included dashboard). The installer refuses an existing installation. This is a new installation helper; the constituent profiles/service files were tested on the pilot; installer integration still needs a clean-VM CI/pilot.
4. Keep Unbound separate. Do not cut over subscriber DNS until a pilot confirms origin resolution, cache HIT/MISS, security and capacity. If public DNS is unavailable, adjust the upstream policy after testing; no broad DNS redirection.

## Adaptive behavior
At boot `xcache-autotune.service` calculates kernel/network settings from actual CPU and memory. It enables in-tree BBR, applies fq to the standard VMware multiqueue interface while preserving multiqueue, sets bounded socket/backlog and dirty-write limits, logs applied values and saves original settings. Run `/usr/local/sbin/xcache-autotune --plan` for a no-write plan; stop/disable service and use `--rollback` to restore first-run settings. 
`xcache-lancache.service` verifies the enrolled XFS UUID, grows the **existing approved volume** with xfs_growfs, and regenerates cache size, free-space reserve, index, Nginx worker connections and thread count before recreating the container. A missing or mismatched mount prevents startup, so objects cannot silently fill the OS disk. Enlarging the enrolled virtual disk is supported; new devices require explicit enrollment/design; XFS cannot shrink. The memory and disk-sizing formulas are starting points, not throughput guarantees. 
`xcache-analytics.service` derives container memory limits from actual host RAM. The service reads only the cache logs and capacity probe; Dashboard binds loopback by default. Access through a trusted management tunnel or TLS reverse proxy; no broad public access.

## Pilot verification
- Ubuntu kernel 7.0.0-56, 12 vCPU, ~15 GiB usable RAM, 300 GiB system SSD and 2 TiB cache disk.
- BBR active; 8 fq leaves; XFS mounted using UUID; official image Nginx 1.28.3; `nginx -t` passed.
- HTTP test MISS then HIT; after reboot, service became healthy automatically and test object remained HIT.
- Analytics build and test independently; no production deployment authorized by this branch.
- Reboot/resize tests on different hardware and load/latency tests are still required.
- Before making an ISO or OVA, clean first-run state, logs, machine IDs, cloud-init data, host SSH keys, user authorized keys, storage UUID and local credentials. Generate identities/secrets on first boot. Do not clone customer data.
