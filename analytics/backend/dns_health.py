"""Read-only DNS listener inspection using Linux procfs snapshots.

This module never binds, probes, or changes a DNS socket. Missing procfs
sources are reported as unavailable rather than as an empty listener set.
"""
from __future__ import annotations

import ipaddress
from pathlib import Path


_TABLES = {
    "udp4": ("udp", "07", 4),
    "udp6": ("udp6", "07", 6),
    "tcp4": ("tcp", "0A", 4),
    "tcp6": ("tcp6", "0A", 6),
}


def _decode_address(value: str, version: int) -> tuple[str, int]:
    address_hex, port_hex = value.rsplit(":", 1)
    raw = bytes.fromhex(address_hex)
    if version == 4:
        raw = raw[::-1]
    else:
        if len(raw) != 16:
            raise ValueError("invalid IPv6 procfs address")
        raw = b"".join(raw[index:index + 4][::-1] for index in range(0, 16, 4))
    return str(ipaddress.ip_address(raw)), int(port_hex, 16)


def _read_table(path: Path, protocol: str, expected_state: str, version: int) -> list[dict]:
    rows = []
    lines = path.read_text(encoding="ascii").splitlines()
    if not lines or not lines[0].lstrip().startswith("sl "):
        raise ValueError("invalid procfs socket table")
    for line in lines[1:]:
        fields = line.split()
        if len(fields) < 4:
            raise ValueError("truncated procfs socket row")
        address, port = _decode_address(fields[1], version)
        if port != 53 or fields[3].upper() != expected_state:
            continue
        rows.append({
            "protocol": protocol,
            "family": "IPv4" if version == 4 else "IPv6",
            "address": address,
            "port": port,
        })
    return rows


def inspect_dns_listeners(proc_root: str | Path = "/proc") -> dict:
    """Return port-53 listeners or an explicit unavailable state.

    UDP entries represent bound, unconnected sockets (kernel state 07);
    TCP entries are sockets in LISTEN state (0A). IPv4 and IPv6 are read
    independently, and no socket is opened or modified.
    """
    root = Path(proc_root)
    listeners = []
    unavailable = []
    errors = []
    for table, (filename, state, family) in _TABLES.items():
        path = root / "net" / filename
        try:
            protocol = "UDP" if filename.startswith("udp") else "TCP"
            listeners.extend(_read_table(path, protocol, state, family))
        except FileNotFoundError:
            unavailable.append(table)
        except (OSError, UnicodeError, ValueError):
            errors.append(table)
    if unavailable or errors:
        return {
            "available": False,
            "state": "unknown",
            "listeners": listeners,
            "unavailable_sources": unavailable,
            "invalid_sources": errors,
            "conflict": None,
        }
    return {
        "available": True,
        "state": "conflict" if listeners else "clear",
        "listeners": sorted(listeners, key=lambda item: (item["protocol"], item["family"], item["address"])),
        "unavailable_sources": [],
        "invalid_sources": [],
        "conflict": bool(listeners),
    }
