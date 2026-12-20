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
