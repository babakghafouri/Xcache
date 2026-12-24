# XCache ISP Edition — v0.1 bootstrap

This is the first safe foundation release, not yet the complete XCC-equivalent product.

## Target
- Debian 13 clean VM.
- Rust/Axum control-plane agent.
- Unbound installed/enabled as an independent DNS service.
- Read-only block-device inventory and cache mount capacity.
- Local responsive Storage Center UI.
- API bound to 127.0.0.1 only.

## Install

Clone the development branch on a clean Debian 13 VM:

    git clone --single-branch --branch feature/isp-storage-engine-v1 https://github.com/babakghafouri/Xcache.git
    cd Xcache
    sudo bash installer/install-debian13.sh

The installer uses Debian packages and builds the Rust agent locally. It does not initialize, partition, format, mount, or add any disk to LVM. It preserves existing Unbound configuration and enables the Unbound service.

## Open the UI safely

From your workstation, create an SSH tunnel:

    ssh -L 8787:127.0.0.1:8787 admin@DEBIAN_VM_IP

Then open:

    http://127.0.0.1:8787/

Read the API token on the VM as root and enter it into the UI when prompted:

    sudo cat /etc/xcache/agent.token

Do not publish port 8787 directly to the Internet. Remote access should go through the future authenticated HTTPS management gateway or an SSH tunnel.

## API endpoints

- GET /api/v1/health — agent health.
- GET /api/v1/storage/devices — authenticated lsblk inventory.
- GET /api/v1/storage/summary — authenticated cache mount capacity; explicitly reports unprovisioned when the cache path is only a directory on the OS disk.
- GET /api/v1/storage/lvm — authenticated, read-only PV/VG/LV inventory. Each report has its own `observed` or `unknown` status; an empty observed list is distinct from a failed probe.
- GET /api/v1/dns/unbound — authenticated Unbound service state and optional unbound-control statistics.

All endpoints except health require Authorization: Bearer token.

## Current limitations

- No disk add/format/LVM mutation yet. This is intentionally read-only.
- Raw whole-disk signature discovery uses the read-only `blkid -p` probe. A recognized or ambiguous signature blocks preview; the documented no-signature result is only one item of evidence, and probe execution/system errors remain unknown. The probe does not erase or modify media.
- No Monolithic installation or configuration yet.
- No subscriber DNS steering or Unbound configuration rewriting.
- No ClickHouse ingestion, traffic analytics, platform catalog, prefill, reports, or cluster management yet.
- SMART and RAID controller health are not yet exposed.

## Next milestone

Implement disk discovery/eligibility preview, explicit destructive confirmation, audit logging, LVM expansion and online XFS growth. Before enabling it, add safeguards for root-disk ancestry, partitions, filesystem signatures, swap, RAID membership, existing LVM PVs, and unsupported filesystems. Linear LVM across multiple VMDKs is not redundant; loss of one member can make the complete cache filesystem unavailable.
