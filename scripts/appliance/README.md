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
- A root-owned narrow mount/unmount helper exists for existing XFS/ext4 partitions; it revalidates UUID plus by-id identity. It is not yet exposed through authenticated backend endpoints, and real device race/mount integration tests remain outstanding.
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

For reboot persistence and unattended first boot, run `sudo bash scripts/appliance/install-appliance-firewall.sh` on the appliance image before enabling Docker. The installer enables a first-boot network unit that discovers the single private address on the unique default-route interface (preferring one RFC1918 IPv4 address, otherwise one IPv6 ULA), writes `/etc/xcache-appliance/network.env` as root-only mode 0600, then starts the firewall unit. If multiple candidate addresses/interfaces exist or no private LAN address is found, setup fails closed. A Docker service drop-in requires the firewall unit to succeed before Docker starts, so the management container cannot publish before the LAN policy is installed. Existing network config is never overwritten automatically.


The LAN address validator can be tested independently:

```bash
python3 scripts/appliance/xcache-lan-validate.py --address 192.168.10.5 --cidr 192.168.10.0/24
```

It accepts only RFC1918 IPv4 or IPv6 unique-local addresses that belong to the supplied subnet. The appliance startup wrapper requires both values and fails closed before starting Compose.


## Independent cache-volume helper (guarded milestone)

The root-only `xcache-storage-helper.py` now supports explicit mount/unmount of an existing XFS or ext4 **partition** only. It requires both the filesystem UUID and the exact `/dev/disk/by-id/` alias returned by inventory, rechecks that they resolve to the same block device, rejects duplicate UUIDs, checks root/boot ancestry, and derives the only permitted target as `/mnt/xcache/disks/<UUID>`.

Mount is non-formatting and uses a stable UUID path. Unmount is blocked when Docker containers bind the volume or `fuser` reports host processes using it. It refuses arbitrary target paths, raw whole-disk mounts, unsupported filesystems, read-only devices, duplicate mounts, symlinked mount paths, and non-root-owned/writable mount directories.

This helper is **not yet exposed through the Web API** and must not be called directly from browser code. The authenticated API/action broker and VMware mount/unmount integration tests are still required. Formatting, wiping, partitioning, repair, lazy unmount and force unmount are not implemented.


## Host storage IPC boundary

The appliance installer also installs a systemd socket-activated Unix IPC endpoint at /run/xcache-appliance/storage.sock. The socket is root-owned, group www-data, mode 0660; the agent verifies Linux peer credentials and accepts only API UID 33. It exposes only three fixed actions: read-only inventory, mount, and unmount. It never accepts a shell command, arbitrary path, format, wipe, or partition operation.

In appliance mode the Compose service receives this socket as a read-write bind mount and runs with the matching supplemental group. Standalone Compose mode defaults the mount source to /dev/null, so no host storage agent is exposed. The Docker systemd drop-in requires both the LAN firewall and storage socket before Docker starts.

The backend exposes `/api/appliance/storage` through `ApplianceStorageController`: `GET /disks`, `POST /mount`, and `POST /unmount`. The controller requires the `AccountHolder` policy; the global `UserRoleRefusalFilter` rejects state-changing requests from user-role accounts, and the global antiforgery filter protects mutations. The controller currently records structured application log events; durable audit records have not yet been implemented. The host agent is not itself a user-authentication system. VMware socket/peer-credential and real mount/unmount integration tests remain outstanding.
