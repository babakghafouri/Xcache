#!/usr/bin/env python3
"""Narrow XCache cache-volume mount helper.

Only explicitly selected, existing XFS/ext4 partitions can be mounted.
No format, partition, wipe, repair, force-unmount, or arbitrary target-path
operation is exposed. Invoke only from a privileged, authenticated backend.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
from typing import Any

UUID_RE = re.compile(r"^[A-Fa-f0-9-]{8,64}$")
ALLOWED_FILESYSTEMS = {"xfs", "ext4"}
BASE_MOUNT = Path("/mnt/xcache/disks")
BY_UUID = Path("/dev/disk/by-uuid")
BY_ID = Path("/dev/disk/by-id")
SYSTEMD_DIR = Path("/etc/systemd/system")


def validate_uuid(value: str) -> str:
    value = value.strip()
    if not UUID_RE.fullmatch(value):
        raise ValueError("invalid filesystem UUID")
    return value


def mount_target(uuid: str, base: Path = BASE_MOUNT) -> Path:
    return base / validate_uuid(uuid)


def run_json(argv: list[str]) -> dict[str, Any]:
    result = subprocess.run(argv, check=True, capture_output=True, text=True)
    return json.loads(result.stdout or "{}")


def walk(node: dict[str, Any]):
    yield node
    for child in node.get("children") or []:
        yield from walk(child)


def resolve_selected_partition(uuid: str, expected_id: str) -> tuple[Path, dict[str, Any]]:
    uuid = validate_uuid(uuid)
    if not expected_id.startswith(str(BY_ID) + "/") or ".." in Path(expected_id).parts:
        raise ValueError("expected device identity must be a /dev/disk/by-id alias")
    uuid_link = BY_UUID / uuid
    if not uuid_link.is_symlink():
        raise ValueError("filesystem UUID is not present under /dev/disk/by-uuid")
    if not Path(expected_id).is_symlink():
        raise ValueError("selected stable device alias is not present")
    uuid_device = Path(os.path.realpath(uuid_link))
    selected_device = Path(os.path.realpath(expected_id))
    if uuid_device != selected_device:
        raise ValueError("device identity changed: UUID and selected by-id alias resolve to different devices")
    if not uuid_device.exists() or not stat.S_ISBLK(uuid_device.stat().st_mode):
        raise ValueError("selected path is not a block device")

    block = run_json([
        "lsblk", "--json", "--tree", "--output",
        "NAME,PATH,TYPE,FSTYPE,UUID,SERIAL,WWN,RO,PKNAME",
    ])
    nodes = block.get("blockdevices") or []
    matches = [
        item for root in nodes for item in walk(root)
        if str(item.get("uuid") or "").lower() == uuid.lower()
    ]
    if len(matches) != 1:
        raise ValueError("filesystem UUID is missing or duplicated in block-device inventory")
    device = matches[0]
    if os.path.realpath(str(device.get("path") or "")) != os.path.realpath(str(uuid_device)):
        raise ValueError("UUID inventory entry does not match the selected stable device alias")
    if device.get("type") != "part":
        raise ValueError("only a dedicated partition can be mounted as a cache volume")
    filesystem = str(device.get("fstype") or "").lower()
    if filesystem not in ALLOWED_FILESYSTEMS:
        raise ValueError(f"unsupported existing filesystem: {filesystem or 'unknown'}")
    if bool(device.get("ro")):
        raise ValueError("selected filesystem is read-only")
    return uuid_device, device


def ensure_not_system_disk(device_path: Path) -> None:
    mounts = run_json(["findmnt", "--json", "--output", "SOURCE,TARGET,UUID"])
    system_mounts = [
        item for item in mounts.get("filesystems") or []
        if item.get("target") in ("/", "/boot", "/boot/efi", "/efi")
    ]
    system_sources = {str(item.get("source")) for item in system_mounts if item.get("source")}
    system_uuids = {str(item.get("uuid")).lower() for item in system_mounts if item.get("uuid")}
    for source in system_sources:
        if source.startswith("UUID="):
            system_uuids.add(source[5:].lower())
    block = run_json(["lsblk", "--json", "--tree", "--output", "NAME,PATH,TYPE,PKNAME,UUID"])
    protected: set[str] = set()
    canonical_sources = {os.path.realpath(source) for source in system_sources if not source.startswith("UUID=")}

    def visit(node: dict[str, Any], inherited: bool = False) -> bool:
        path = str(node.get("path") or "")
        node_uuid = str(node.get("uuid") or "").lower()
        matches = (bool(path) and os.path.realpath(path) in canonical_sources) or (node_uuid and node_uuid in system_uuids)
        selected = inherited or matches
        for child in node.get("children") or []:
            selected = visit(child, selected) or selected
        if selected and path:
            protected.add(os.path.realpath(path))
        return selected

    for root in block.get("blockdevices") or []:
        visit(root)
    if os.path.realpath(str(device_path)) in protected:
        raise ValueError("system/root/boot disk is protected")


def find_mountpoint(path: Path) -> dict[str, Any] | None:
    result = subprocess.run(
        ["findmnt", "--json", "--mountpoint", str(path), "--output", "SOURCE,TARGET,FSTYPE"],
        capture_output=True, text=True,
    )
    if result.returncode == 1:
        return None
    if result.returncode != 0:
        raise RuntimeError(f"findmnt failed while checking managed mount path (exit {result.returncode})")
    data = json.loads(result.stdout or "{}")
    entries = data.get("filesystems") or []
    if len(entries) > 1:
        raise RuntimeError("findmnt returned ambiguous mount records for the managed mount path")
    return entries[0] if entries else None


def source_is_selected(source: str, uuid: str) -> bool:
    expected = os.path.realpath(BY_UUID / validate_uuid(uuid))
    return os.path.realpath(source) == expected


def ensure_mount_target_empty(target: Path) -> None:
    BASE_MOUNT.mkdir(parents=True, exist_ok=True, mode=0o755)
    for directory in (BASE_MOUNT.parent, BASE_MOUNT):
        if directory.is_symlink() or directory.resolve(strict=True) != directory:
            raise ValueError("managed cache mount directories must not be symlinks")
        directory_stat = directory.stat()
        if directory_stat.st_uid != 0 or (directory_stat.st_mode & 0o022):
            raise ValueError("managed cache mount directories must be root-owned and not group/world writable")
    if target.is_symlink():
        raise ValueError("managed mount target must not be a symlink")
    target.mkdir(mode=0o755, exist_ok=True)
    if target.resolve(strict=True) != BASE_MOUNT.resolve(strict=True) / target.name:
        raise ValueError("managed mount target resolves outside the cache mount base")
    target_stat = target.stat()
    if target_stat.st_uid != 0 or (target_stat.st_mode & 0o022):
        raise ValueError("managed mount target must be root-owned and not group/world writable")
    if any(target.iterdir()):
        raise ValueError("mount target is not empty; refusing to hide existing files")


def device_is_mounted(uuid: str) -> bool:
    result = subprocess.run(
        ["findmnt", "--json", "--source", str(BY_UUID / validate_uuid(uuid)), "--output", "SOURCE,TARGET"],
        capture_output=True, text=True,
    )
    if result.returncode == 0:
        return bool((json.loads(result.stdout or "{}").get("filesystems") or []))
    if result.returncode == 1:
        return False
    raise RuntimeError("could not reliably determine whether the selected filesystem is already mounted")


def docker_uses_path(target: Path) -> bool:
    if not shutil.which("docker"):
        raise RuntimeError("Docker CLI is required to verify cache-volume use before unmount")
    result = subprocess.run(["docker", "ps", "-aq"], check=True, capture_output=True, text=True)
    container_ids = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    if not container_ids:
        return False
    inspected = subprocess.run(
        ["docker", "inspect", *container_ids],
        check=True, capture_output=True, text=True,
    )
    containers = json.loads(inspected.stdout or "[]")
    root = os.path.realpath(target)
    for container in containers:
        for mount in container.get("Mounts") or []:
            source = mount.get("Source")
            if not source:
                continue
            resolved = os.path.realpath(source)
            try:
                common = os.path.commonpath([root, resolved])
                if common == root or common == resolved:
                    return True
            except ValueError:
                continue
    return False


def ensure_no_open_users(target: Path) -> None:
    if not shutil.which("fuser"):
        raise RuntimeError("psmisc/fuser is required to verify that the volume is not in use")
    result = subprocess.run(["fuser", "-m", str(target)], capture_output=True, text=True)
    if result.returncode == 0:
        raise ValueError("volume is in use by one or more host processes")
    if result.returncode != 1:
        raise RuntimeError("could not reliably verify whether the volume is in use")


def mount_unit_name(uuid: str) -> str:
    return "mnt-xcache\\x2ddisks-" + validate_uuid(uuid).replace("-", "\\x2d") + ".mount"


def mount_unit_path(uuid: str, systemd_dir: Path = SYSTEMD_DIR) -> Path:
    return systemd_dir / mount_unit_name(uuid)


def mount_unit_content(uuid: str, filesystem: str, target: Path) -> str:
    uuid = validate_uuid(uuid)
    filesystem = filesystem.lower()
    if filesystem not in ALLOWED_FILESYSTEMS or target != mount_target(uuid):
        raise ValueError("invalid persistent cache mount definition")
    return (
        "[Unit]\n"
        "Description=XCache independent cache volume\n"
        "After=systemd-udev-settle.service\n"
        "Wants=systemd-udev-settle.service\n\n"
        "[Mount]\n"
        "What=/dev/disk/by-uuid/" + uuid + "\n"
        "Where=" + str(target) + "\n"
        "Type=" + filesystem + "\n"
        "Options=noatime\n"
        "TimeoutSec=90\n\n"
        "[Install]\n"
        "WantedBy=local-fs.target\n"
    )


def install_persistent_mount(uuid: str, filesystem: str, target: Path) -> None:
    unit_path = mount_unit_path(uuid)
    unit_path.parent.mkdir(parents=True, exist_ok=True)
    desired = mount_unit_content(uuid, filesystem, target)
    if unit_path.exists():
        if unit_path.read_text(encoding="utf-8") != desired:
            raise RuntimeError("a different systemd mount unit already exists for this UUID")
    else:
        temporary = unit_path.with_suffix(unit_path.suffix + ".tmp")
        temporary.write_text(desired, encoding="utf-8")
        os.chmod(temporary, 0o644)
        os.replace(temporary, unit_path)
    try:
        subprocess.run(["systemctl", "daemon-reload"], check=True, capture_output=True, text=True)
        subprocess.run(["systemctl", "enable", "--now", mount_unit_name(uuid)], check=True, capture_output=True, text=True)
    except Exception:
        subprocess.run(["systemctl", "disable", "--now", mount_unit_name(uuid)], capture_output=True, text=True)
        if unit_path.exists() and unit_path.read_text(encoding="utf-8") == desired:
            unit_path.unlink()
            subprocess.run(["systemctl", "daemon-reload"], capture_output=True, text=True)
        raise


def remove_persistent_mount(uuid: str) -> None:
    unit_path = mount_unit_path(uuid)
    if not unit_path.exists():
        raise RuntimeError("persistent mount unit is missing; refusing an unmanaged unmount")
    subprocess.run(["systemctl", "disable", "--now", mount_unit_name(uuid)], check=True, capture_output=True, text=True)
    if unit_path.exists():
        unit_path.unlink()
    subprocess.run(["systemctl", "daemon-reload"], check=True, capture_output=True, text=True)


def mount_volume(uuid: str, expected_id: str) -> dict[str, str]:
    uuid = validate_uuid(uuid)
    device_path, device = resolve_selected_partition(uuid, expected_id)
    ensure_not_system_disk(device_path)
    target = mount_target(uuid)
    if device_is_mounted(uuid):
        raise ValueError("selected filesystem is already mounted elsewhere")
    if find_mountpoint(target) is not None:
        raise ValueError("mount target is already mounted")
    ensure_mount_target_empty(target)
    if docker_uses_path(target):
        raise ValueError("a running container already references this mount path")
    filesystem = str(device["fstype"]).lower()
    install_persistent_mount(uuid, filesystem, target)
    mounted = find_mountpoint(target)
    if not mounted or not source_is_selected(str(mounted.get("source") or ""), uuid):
        raise RuntimeError("mount verification failed; inspect the host before retrying")
    return {"uuid": uuid, "mountPath": str(target), "filesystem": filesystem, "status": "mounted"}


def unmount_volume(uuid: str, expected_id: str) -> dict[str, str]:
    uuid = validate_uuid(uuid)
    device_path, _ = resolve_selected_partition(uuid, expected_id)
    ensure_not_system_disk(device_path)
    target = mount_target(uuid)
    mounted = find_mountpoint(target)
    if not mounted:
        raise ValueError("selected cache volume is not mounted at its managed path")
    if not source_is_selected(str(mounted.get("source") or ""), uuid):
        raise ValueError("managed mount path points to a different device")
    if docker_uses_path(target):
        raise ValueError("a running Docker container references this cache volume")
    ensure_no_open_users(target)
    remove_persistent_mount(uuid)
    if find_mountpoint(target) is not None:
        raise RuntimeError("unmount verification failed")
    return {"uuid": uuid, "mountPath": str(target), "status": "unmounted"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--action", choices=("mount", "unmount"), required=True)
    parser.add_argument("--uuid", required=True)
    parser.add_argument("--expected-id", required=True, help="exact /dev/disk/by-id alias shown in inventory")
    args = parser.parse_args()
    if os.geteuid() != 0:
        print("xcache-storage-helper: must run as root", file=sys.stderr)
        return 2
    try:
        result = mount_volume(args.uuid, args.expected_id) if args.action == "mount" else unmount_volume(args.uuid, args.expected_id)
        print(json.dumps(result, indent=2))
        return 0
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError, json.JSONDecodeError) as exc:
        print(f"xcache-storage-helper: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
