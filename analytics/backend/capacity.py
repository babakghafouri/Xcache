"""Read-only cache-volume capacity with explicit bind-mount identity checks."""
import os


DEFAULT_PATH = "/host/cache-capacity"


def _decode_mount_field(value):
    """Decode the octal escapes used by Linux mountinfo."""
    for encoded, decoded in (("\\040", " "), ("\\011", "\t"),
                             ("\\012", "\n"), ("\\134", "\\")):
        value = value.replace(encoded, decoded)
    return value


def _mount_identity(path, mountinfo_path="/host/proc/self/mountinfo"):
    """Return metadata only for an exact mountpoint; never expose host paths."""
    resolved = os.path.realpath(path)
    try:
        with open(mountinfo_path, "r", encoding="utf-8") as stream:
            lines = stream.readlines()
    except OSError:
        return None

    for line in lines:
        halves = line.rstrip("\n").split(" - ", 1)
        if len(halves) != 2:
            continue
        left, right = halves
        fields = left.split()
        fs_fields = right.split()
        if len(fields) < 6 or len(fs_fields) < 2:
            continue
        mountpoint = _decode_mount_field(fields[4])
        if mountpoint != resolved:
            continue
        return {
            "mount_id": int(fields[0]),
            "device": fields[2],
            "mount_options": fields[5].split(","),
            "filesystem": fs_fields[0],
            "super_options": fs_fields[2].split(",") if len(fs_fields) > 2 else [],
        }
    return None


def cache_capacity(path=DEFAULT_PATH, configured=False,
                   mountinfo_path="/host/proc/self/mountinfo"):
    result = {"available": False, "scope": "cache_filesystem"}
    if not configured:
        return {**result, "error": "Cache capacity path not configured"}

    try:
        mount = _mount_identity(path, mountinfo_path)
        if mount is None:
            raise ValueError("Configured cache mount identity was not found")

        stat = os.stat(path)
        if not os.path.isdir(path):
            raise ValueError("Configured cache path is not a directory")
        device = f"{os.major(stat.st_dev)}:{os.minor(stat.st_dev)}"
        if device != mount["device"]:
            raise ValueError("Configured cache mount device does not match")

        counters = os.statvfs(path)
        unit = counters.f_frsize or counters.f_bsize
        total = counters.f_blocks * unit
        free = counters.f_bfree * unit
        available = counters.f_bavail * unit
        if not 0 < total or not 0 <= available <= free <= total:
            raise ValueError("Invalid filesystem capacity counters")

        readonly = "ro" in mount["mount_options"] or "ro" in mount["super_options"]
        statvfs_readonly = bool(counters.f_flag & getattr(os, "ST_RDONLY", 1))
        if readonly != statvfs_readonly:
            raise ValueError("Filesystem read-only state is inconsistent")

        total_inodes = counters.f_files
        free_inodes = counters.f_ffree
        available_inodes = getattr(counters, "f_favail", free_inodes)
        if total_inodes:
            if not 0 <= available_inodes <= free_inodes <= total_inodes:
                raise ValueError("Invalid inode counters")
        else:
            total_inodes = free_inodes = available_inodes = None
    except (OSError, ValueError, TypeError, IndexError):
        return {**result, "error": "Cache filesystem capacity or mount identity unavailable"}

    used = total - free
    return {
        "available": True,
        "scope": "cache_filesystem",
        "mount_verified": True,
        "mount_id": mount["mount_id"],
        "filesystem": mount["filesystem"],
        "device": device,
        "read_only": readonly,
        "total_bytes": total,
        "used_bytes": used,
        "free_bytes": free,
        "available_bytes": available,
        "reserved_bytes": free - available,
        "used_pct": 100 * used / total,
        "total_inodes": total_inodes,
        "free_inodes": free_inodes,
        "available_inodes": available_inodes,
    }
