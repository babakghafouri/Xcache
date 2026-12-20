# Admin98 XCache Appliance

This is a small network-installer ISO, not an offline image bundle. It boots Debian 13's official netboot mini ISO. The preseed file and compressed Admin98 post-install payload are embedded in the installer initrd (not loaded from /cdrom), because the netboot mini ISO does not provide the mounted-CD-ROM preseeding path. Docker images and Debian packages are downloaded during installation; the multi-terabyte cache data is never included.

## Install flow

1. Boot the ISO on x86_64 hardware or a VM.
2. Select the standard text-based Debian install option. The preseed is auto-loaded from the installer initrd and its late_command extracts the embedded Admin98 payload into /opt/admin98-xcache.
3. Debian's partitioner remains interactive. Select the OS disk yourself and review the final partition summary before confirming. No disk is selected or formatted automatically by this project.
4. On first boot, the provisioning service installs Docker/Compose, Cockpit, the production-derived sysctl profile, and the XCache services.
5. If the cache disk is not mounted at /mnt/lancache, Lancache and Analytics are intentionally not started. Mount an existing formatted cache partition with:
   sudo /opt/admin98-xcache/storage-setup.sh
   This helper refuses to format disks and only mounts a partition that already has a filesystem.
6. Review generated credentials in /root/admin98-xcache-credentials.txt.

## Included components

- Lancache Monolithic, pinned to the production image digest.
- XCC/Lancache Manager dashboard container.
- Analytics collector, backend, frontend and ClickHouse built from the checked-out source.
- Production-derived sysctl tuning (BBR, backlog, socket buffers, dirty writeback and ClickHouse mmap limit).
- Cockpit web administration on TCP 9090; NetworkManager and Cockpit storage/network modules are installed when available.
- Admin98 local TUI console on tty1 with network, storage, service, logs, diagnostics, backup, update, reboot and shutdown menus. The first-boot provisioner installs sudo and grants it to the initial regular installer account; the menu launches after an interactive local tty1 login and elevates through sudo when needed. SSH logins are not redirected.
- First-boot secrets are generated locally. No production passwords, .env files, cache files, ClickHouse data, or Docker volumes are copied into the ISO.

## Network and storage safety

Cockpit is the web administration interface for host networking and storage at `https://HOST-IP:9090`; XCC remains the cache/dashboard interface. The local text console provides guided host operations. Do not expose Cockpit directly to the public Internet. Restrict it to a management VLAN/VPN and use strong OS account credentials.

The ISO does not automatically wipe disks. The Debian installer requires a human to choose and confirm the OS target. Cache storage is separate and is never formatted by the first-boot service.

## Build

GitHub Actions workflow: .github/workflows/build-xcache-appliance-iso.yml

The build downloads the official Debian 13 netboot mini ISO, adds the Admin98 payload, preserves the boot records, and publishes an ISO artifact with SHA-256 checksum. The image is network-dependent and may grow if Debian changes its installer image.


## Local console

After logging in with the initial Debian installer account on the VM's first virtual terminal (tty1), the Admin98 TUI opens automatically using sudo elevation. Root logins are also supported. It can also be started manually with `sudo admin98-xcache-console`. Network changes require NetworkManager to be active and warn that remote sessions may disconnect. Cache storage mounting accepts only existing filesystems and never runs mkfs. Backup archives are root-only and contain secrets. Package updates are interactive and do not pull new Docker images.
