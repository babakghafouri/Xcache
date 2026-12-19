#!/usr/bin/env python3
"""Read-only XCache Appliance block-device inventory.

This utility never mounts, formats, partitions, wipes, or changes a device.
It emits JSON for the appliance API to consume.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections import defaultdict
from typing import Any


def run_json(argv: list[str]) -> dict[str, Any]:
    result = subprocess.run(argv, check=True, capture_output=True, text=True)
    return json.loads(result.stdout or "{}")


def norm_mounts(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value else []
    return [str(item) for item in value if item]


def walk(node: dict[str, Any]):
    yield node
    for child in node.get("children") or []:
        yield from walk(child)


def collect_system_paths(mounts: list[dict[str, Any]]) -> set[str]:
    paths: set[str] = set()
    for entry in mounts:
        target = entry.get("target")
        if target in ("/", "/boot", "/boot/efi", "/efi") and entry.get("source"):
            paths.add(str(entry["source"]))
    return paths


def device_ancestors(nodes: list[dict[str, Any]], system_sources: set[str]) -> set[str]:
    protected: set[str] = set()
    canonical_sources = {os.path.realpath(source) for source in system_sources}

    def visit(node: dict[str, Any], inherited_protected: bool = False) -> bool:
        path = str(node.get("path") or "")
        name = str(node.get("name") or "")
        source_match = (
            path in system_sources
            or name in system_sources
            or (path and os.path.realpath(path) in canonical_sources)
        )
        child_protected = inherited_protected or source_match
        for child in node.get("children") or []:
            child_protected = visit(child, child_protected) or child_protected
        if child_protected and path:
            protected.add(path)
        return child_protected

    for node in nodes:
        visit(node)
    return protected


def collect_by_id_links(entries: list[tuple[str, str]]) -> dict[str, list[str]]:
    """Map resolved device paths to stable /dev/disk/by-id aliases."""
    result: dict[str, list[str]] = defaultdict(list)
    for alias, target in entries:
        if alias and target:
            result[os.path.realpath(target)].append(alias)
    return {path: sorted(aliases) for path, aliases in result.items()}


def read_by_id_links(directory: str = "/dev/disk/by-id") -> dict[str, list[str]]:
    try:
        entries = []
        with os.scandir(directory) as iterator:
            for entry in iterator:
                try:
                    if entry.is_symlink():
                        entries.append((entry.path, os.path.realpath(entry.path)))
                except OSError:
                    continue
        return collect_by_id_links(entries)
    except (FileNotFoundError, PermissionError, NotADirectoryError):
        return {}


def collect_uuid_collisions(nodes: list[dict[str, Any]]) -> dict[str, list[str]]:
    paths_by_uuid: dict[str, list[str]] = defaultdict(list)
    for root in nodes:
        for node in walk(root):
            uuid = str(node.get("uuid") or "").strip()
            path = str(node.get("path") or "")
            if uuid and path:
                paths_by_uuid[uuid].append(path)
    return {
        uuid: sorted(paths)
        for uuid, paths in paths_by_uuid.items()
        if len(paths) > 1
    }


def inventory() -> dict[str, Any]:
    if not shutil.which("lsblk") or not shutil.which("findmnt"):
        raise RuntimeError("lsblk and findmnt are required")

    block = run_json([
        "lsblk", "--json", "--bytes", "--output",
        "NAME,KNAME,PATH,TYPE,SIZE,MODEL,SERIAL,WWN,TRAN,RO,FSTYPE,UUID,LABEL,MOUNTPOINTS,PKNAME"
    ])
    mount_data = run_json(["findmnt", "--json", "--output", "SOURCE,TARGET,FSTYPE,OPTIONS"])
    mounts = mount_data.get("filesystems") or []
    sources = collect_system_paths(mounts)
    nodes = block.get("blockdevices") or []
    protected = device_ancestors(nodes, sources)
    by_id = read_by_id_links()
    collisions = collect_uuid_collisions(nodes)

    disks: list[dict[str, Any]] = []
    for node in nodes:
        if node.get("type") != "disk":
            continue
        path = str(node.get("path") or ("/dev/" + str(node.get("name", ""))))
        canonical_path = os.path.realpath(path)
        children = list(walk(node))[1:]
        partitions = []
        for child in children:
            if child.get("type") not in ("part", "crypt", "lvm"):
                continue
            child_path = str(child.get("path") or "")
            child_uuid = str(child.get("uuid") or "")
            partitions.append({
                "path": child_path or None,
                "type": child.get("type"),
                "sizeBytes": child.get("size"),
                "filesystem": child.get("fstype"),
                "uuid": child.get("uuid"),
                "duplicateUuid": bool(child_uuid and child_uuid in collisions),
                "label": child.get("label"),
                "mountPoints": norm_mounts(child.get("mountpoints")),
                "readOnly": bool(child.get("ro")),
            })
        disk_uuid = str(node.get("uuid") or "")
        disks.append({
            "path": path,
            "stableIds": by_id.get(canonical_path, []),
            "name": node.get("name"),
            "sizeBytes": node.get("size"),
            "model": (node.get("model") or "").strip() or None,
            "serial": (node.get("serial") or "").strip() or None,
            "wwn": (node.get("wwn") or "").strip() or None,
            "transport": node.get("tran"),
            "readOnly": bool(node.get("ro")),
            "protectedSystemDisk": path in protected,
            "filesystem": node.get("fstype"),
            "uuid": node.get("uuid"),
            "duplicateUuid": bool(disk_uuid and disk_uuid in collisions),
            "label": node.get("label"),
            "mountPoints": norm_mounts(node.get("mountpoints")),
            "partitions": partitions,
            "actions": {
                "formatAllowed": False,
                "mountAllowed": False,
                "unmountAllowed": False,
                "mutationsAvailable": False,
                "reason": "read-only discovery only; mutation endpoints are not implemented in this milestone",
            },
        })

    return {
        "schemaVersion": 1,
        "readOnly": True,
        "storagePolicy": "independent-disks-no-pooling",
        "systemMountSources": sorted(sources),
        "duplicateUuids": collisions,
        "disks": disks,
    }


def main() -> int:
    try:
        json.dump(inventory(), sys.stdout, indent=2)
        sys.stdout.write("\n")
        return 0
    except (subprocess.CalledProcessError, json.JSONDecodeError, RuntimeError) as exc:
        print(f"xcache-disk-inventory: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
