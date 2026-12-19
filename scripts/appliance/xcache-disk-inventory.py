#!/usr/bin/env python3
"""Read-only XCache Appliance block-device inventory.

This utility never mounts, formats, partitions, wipes, or changes a device.
It emits JSON for the appliance API to consume.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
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

    def visit(node: dict[str, Any], inherited_protected: bool = False) -> bool:
        path = str(node.get("path") or "")
        name = str(node.get("name") or "")
        source_match = path in system_sources or name in system_sources
        child_protected = inherited_protected or source_match
        for child in node.get("children") or []:
            child_protected = visit(child, child_protected) or child_protected
        if child_protected and path:
            protected.add(path)
        return child_protected

    for node in nodes:
        visit(node)
    return protected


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

    disks: list[dict[str, Any]] = []
    for node in nodes:
        if node.get("type") != "disk":
            continue
        path = str(node.get("path") or ("/dev/" + str(node.get("name", ""))))
        children = list(walk(node))[1:]
        partitions = []
        for child in children:
            if child.get("type") not in ("part", "crypt", "lvm"):
                continue
            partitions.append({
                "path": child.get("path"),
                "type": child.get("type"),
                "sizeBytes": child.get("size"),
                "filesystem": child.get("fstype"),
                "uuid": child.get("uuid"),
                "label": child.get("label"),
                "mountPoints": norm_mounts(child.get("mountpoints")),
                "readOnly": bool(child.get("ro")),
            })
        disks.append({
            "path": path,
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
            "label": node.get("label"),
            "mountPoints": norm_mounts(node.get("mountpoints")),
            "partitions": partitions,
            "actions": {
                "formatAllowed": False,
                "mountAllowed": False,
                "unmountAllowed": False,
                "mutationsAvailable": False,\n                "reason": "read-only discovery only; mutation endpoints are not implemented in this milestone",
            },
        })

    return {
        "schemaVersion": 1,
        "readOnly": True,
        "storagePolicy": "independent-disks-no-pooling",
        "systemMountSources": sorted(sources),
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
