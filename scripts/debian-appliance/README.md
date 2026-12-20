# XCache Debian Appliance — Online Installer

Target: Debian GNU/Linux 13.8 (Trixie), amd64.

The online ISO is a network installer, not a preloaded offline appliance. It carries
the Debian installer, XCache preseed profile, and first-boot provisioning unit/script.
Docker, the XCache source snapshot, and container images are fetched after OS setup.

## Build
Requires curl, xorriso, python3 and sha256sum:
    bash scripts/debian-appliance/build-online-iso.sh

Outputs:
- XCache-Debian-13.8-Online-amd64.iso
- XCache-Debian-13.8-Online-amd64.iso.sha256

The builder verifies Debian's published SHA256SUMS, retains Debian Installer `.udeb` components, removes only regular `.deb` payloads from the ISO, and enforces a hard 700 MB cap.

## Install flow
- Locale, network, hostname, SSH and standard package selection are preseeded.
- OS disk partitioning and account credentials remain interactive; no disk is guessed.
- Installer late_command stages and enables xcache-firstboot.service.
- First boot logs to /var/log/xcache/firstboot.log and tracks stages in
  /var/lib/xcache-appliance/firstboot.state.
- Docker Engine/Compose are installed from Docker's signed Debian repository.
- XCache branch is resolved to an immutable commit SHA before downloading.
- Docker images are pulled and Compose is started after LAN firewall setup.

## Safety
- ONLINE profile: network is required; no container images are embedded.
- No cache disk is formatted, wiped, partitioned, initialized, or auto-mounted.
- Cache/log paths are empty placeholders until storage is explicitly configured.
- The strict 700 MB (700,000,000-byte) limit is checked against the actual ISO output.
- Debian Installer component packages (`.udeb`) are retained; removing the entire `/pool` directory is prohibited because it makes the installer unable to load components.
- BIOS/UEFI and clean VMware install remain release gates; CI cannot prove them.


## Current integration gap — not a full-stack release

The current repository docker-compose.yml declares only the lancache-manager service. Therefore the first-boot installer currently pulls and starts only the images declared by that Compose file. It does not yet provision the complete XCache appliance service set (cache engine, DNS, analytics frontend/backend, collector and ClickHouse). A dedicated appliance Compose definition and explicit image/version/volume/healthcheck contracts are required before the installer can be described as installing every XCache container.


## Post-install XCache stack and kernel setup

After Debian has successfully installed and booted, the first-boot service invokes
`xcache-postinstall-stack.sh`. This is strictly post-OS-install provisioning; it
does not modify the Debian Installer/preseed/base installation workflow.

The post-install script:
- applies conservative persistent sysctl tuning and loads overlay, br_netfilter,
  and nf_conntrack modules when available; BBR is enabled only if the running
  kernel advertises support;
- pulls the XCache Manager image from the repository Compose file;
- generates a LAN-only LANCache Compose stack using the official
  `lancachenet/lancache-dns` and `lancachenet/monolithic` images;
- binds DNS, HTTP, and HTTPS services to the discovered private LAN address;
- pulls both LANCache images on first boot;
- starts LANCache only when an independent cache filesystem is already mounted
  at `/mnt/lancache` or `/mnt/lancache/cache`. If storage is not mounted, images
  are still pulled and the XCache Manager starts, but cache-writing containers
  are deliberately held back to avoid filling the Debian OS disk.

No disk is formatted, partitioned, wiped, or automatically mounted. The
first-boot health check verifies the downloaded images and, when storage is
mounted, verifies that both LANCache containers are running.

Kernel tuning is conservative and does not replace or compile the Debian kernel.
