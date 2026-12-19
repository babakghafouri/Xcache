# XCache Appliance

This folder contains appliance-specific tooling and tests.

## Disk inventory (read-only milestone)

Run on Ubuntu 24.04/26.04 or another Linux host with util-linux installed:

```bash
sudo python3 scripts/appliance/xcache-disk-inventory.py
```

The utility reads `lsblk` and `findmnt` metadata and prints JSON. It does not mount, format, partition, wipe, or otherwise mutate disks. All mutation capability flags are deliberately disabled in this milestone.

The inventory includes disk model, serial/WWN when available, size, transport, read-only status, filesystem/UUID/label, mount points, child partitions, and a conservative system-disk protection indicator based on the current root/boot mount sources.

Important limitations:
- This is discovery metadata, not a complete authorization decision for future privileged operations.
- USB bridges and virtual disks may omit serial/WWN; missing identifiers must remain explicitly unknown.
- Device paths such as /dev/sda are informational only and must never be persisted as stable identities.
- Before implementing mount/format operations, add a root-owned narrow helper, revalidate device identity immediately before execution, and test race/device replacement scenarios.
- Existing filesystems must be mounted non-destructively; formatting remains an explicit, separately confirmed administrator workflow.
- Independent cache disks remain separate filesystems. No RAID/LVM/mergerfs/union pooling is permitted by the accepted architecture.

See [ARCHITECTURE_DECISIONS.md](../../docs/appliance/ARCHITECTURE_DECISIONS.md) and [IMPLEMENTATION_PLAN.md](../../docs/appliance/IMPLEMENTATION_PLAN.md).


## LAN-only management bind

The appliance Compose startup path must use the wrapper below, not a direct `docker compose up`:

```bash
sudo bash scripts/appliance/start-appliance.sh 192.168.10.5 192.168.10.0/24
```

The wrapper validates that the selected address is a private RFC1918 IPv4 or IPv6 unique-local address inside the supplied LAN CIDR. It applies a narrowly scoped nftables allow-list for TCP/8080 before starting Compose: direct host-proxy traffic and Docker DNAT traffic are allowed only from the selected subnet; other host/container traffic is untouched. It fails closed if arguments, address assignment, root privileges, nftables, or Compose validation are missing. It then exports `XCACHE_BIND_ADDRESS` and starts the stack.

The Compose port mapping is parameterized as `${XCACHE_BIND_ADDRESS:-0.0.0.0}:8080:80` to preserve the existing standalone upstream deployment behavior. For the appliance, always use the validated startup wrapper. The default fallback is not the appliance security mode.

The firewall helper applies a dedicated nftables table with narrow input and Docker-forward rules for TCP/8080. It permits only the selected LAN CIDR and drops other sources for that management port without changing unrelated host/container traffic. The rule generator and startup wrapper are covered by CI. This helper has not yet been exercised on the user's VMware host, so the real Docker/nftables packet path still requires appliance integration testing.

For reboot persistence, run `sudo bash scripts/appliance/install-appliance-firewall.sh` after first-boot setup has written `/etc/xcache-appliance/network.env` with `XCACHE_LAN_ADDRESS` and `XCACHE_LAN_CIDR`. The installer stages a systemd oneshot unit and a Docker service drop-in requiring the firewall unit to succeed before Docker starts. If the LAN config is not yet present, it stages the files but does not enable the Docker gate; rerun it after the first-boot wizard writes the config.


The LAN address validator can be tested independently:

```bash
python3 scripts/appliance/xcache-lan-validate.py --address 192.168.10.5 --cidr 192.168.10.0/24
```

It accepts only RFC1918 IPv4 or IPv6 unique-local addresses that belong to the supplied subnet. The appliance startup wrapper requires both values and fails closed before starting Compose.
