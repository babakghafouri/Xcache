"""Read-only selection of the appliance's real host route and mounted block device."""
import os
import posixpath
import re
from pathlib import Path

IFACE = re.compile(r"[A-Za-z0-9_.:@+-]{1,128}\Z")
# These are not a physical VM uplink. Do not silently replace their active route
# with a higher-metric or merely busy interface; we cannot infer its lower link.
NON_UPLINK = re.compile(r"^(?:lo$|docker|veth|virbr|br(?:-|[0-9]|idge|$)|tun|tap|wg|cni|flannel)", re.I)


def default_route_candidates(text, ipv6=False):
    """Minimum-metric UP, non-rejected, nonsource-specific default routes."""
    candidates = []
    for line in (text or "").splitlines():
        p = line.split()
        try:
            if ipv6:
                if len(p) != 10 or p[0] != "0"*32 or p[1] != "00" or p[2] != "0"*32 or p[3] != "00":
                    continue
                iface, metric, flags = p[9], int(p[5], 16), int(p[8], 16)
            else:
                if len(p) < 11 or p[1] != "00000000" or p[7] != "00000000":
                    continue
                iface, metric, flags = p[0], int(p[6]), int(p[3], 16)
            if IFACE.fullmatch(iface) and metric >= 0 and flags & 1 and not flags & 0x0200:
                candidates.append((metric, iface))
        except (ValueError, IndexError):
            continue
    if not candidates:
        return set()
    best = min(metric for metric, _ in candidates)
    return {iface for metric, iface in candidates if metric == best}


def primary_uplink(ipv4, ipv6, counters):
    v4, v6 = default_route_candidates(ipv4), default_route_candidates(ipv6, True)
    interfaces = v4 | v6
    if not interfaces:
        return None, "Primary default route unavailable", None
    if len(interfaces) != 1:
        return None, "Default routes are ambiguous", None
    iface = next(iter(interfaces))
    if NON_UPLINK.match(iface):
        return None, "Default route uses an internal or tunnel interface; physical uplink unknown", None
    if iface not in counters:
        return None, "Default-route interface counters unavailable", None
    source = "IPv4 and IPv6 default routes" if v4 and v6 else "IPv4 default route" if v4 else "IPv6 default route"
    return iface, "", source


def unescape_mount(value):
    return re.sub(r"\\(040|011|012|134)", lambda m: chr(int(m.group(1), 8)), value)


def parse_mounts(text):
    mounts = []
    for line in (text or "").splitlines():
        pre, sep, after = line.partition(" - ")
        fields, fs = pre.split(), after.split()
        if not sep or len(fields) < 6 or len(fs) < 3:
            continue
        try:
            mount_id = int(fields[0])
            major, minor = (int(v) for v in fields[2].split(":"))
            point = unescape_mount(fields[4])
            if min(mount_id, major, minor) < 0 or not point.startswith("/"):
                continue
        except ValueError:
            continue
        mounts.append((point, (major, minor), mount_id, fs[0]))
    return mounts


def cache_mount_identity(host_path, bind_device, mountinfo):
    """Match the configured probe to its real dedicated host mount, not root."""
    if not isinstance(host_path, str) or not host_path.startswith("/") or posixpath.normpath(host_path) != host_path:
        return None, "Cache capacity path is not a configured absolute host path"
    mounts = parse_mounts(mountinfo)
    candidates = [m for m in mounts if m[0] == "/" or host_path == m[0] or host_path.startswith(m[0]+"/")]
    if not candidates:
        return None, "Cache filesystem mount identity unavailable"
    deepest = max(len(m[0]) for m in candidates)
    winners = [m for m in candidates if len(m[0]) == deepest]
    if len(winners) != 1:
        return None, "Cache filesystem mount identity is ambiguous"
    point, identity, mount_id, fs = winners[0]
    if identity != bind_device:
        return None, "Cache probe mount identity does not match the host"
    root_ids = {m[1] for m in mounts if m[0] == "/"}
    if not root_ids:
        return None, "Host root mount identity unavailable"
    if point == "/" or identity in root_ids:
        return None, "Cache shares the root filesystem; dedicated cache I/O unknown"
    if identity[0] == 0 or fs in ("btrfs", "zfs"):
        return None, "Cache filesystem has no unique block-device identity"
    return (identity[0], identity[1], mount_id), ""


def configured_cache_mount(probe="/host/cache-capacity", mountinfo="/host/proc/1/mountinfo"):
    if os.getenv("CACHE_CAPACITY_CONFIGURED", "") != "true":
        return None, "Cache capacity path not configured"
    host_path = os.getenv("CACHE_CAPACITY_HOST_PATH", "")
    try:
        device = os.stat(probe).st_dev
        text = Path(mountinfo).read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None, "Cache filesystem mount metadata unavailable"
    return cache_mount_identity(host_path, (os.major(device), os.minor(device)), text)
