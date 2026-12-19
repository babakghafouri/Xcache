#!/usr/bin/env python3
"""Discover the primary private LAN address and write root-only appliance config.

Selection is deterministic and fail-closed: use exactly one RFC1918 IPv4
address on the unique default-route interface, otherwise exactly one IPv6 ULA.
Never choose a public, loopback, link-local, or wildcard address.
"""
from __future__ import annotations

import ipaddress
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any

CONFIG = Path("/etc/xcache-appliance/network.env")


def run_json(argv: list[str]) -> Any:
    result = subprocess.run(argv, check=True, capture_output=True, text=True)
    return json.loads(result.stdout or "[]")


def private_candidates(addresses: list[dict[str, Any]]) -> list[tuple[ipaddress._BaseAddress, int]]:
    found: list[tuple[ipaddress._BaseAddress, int]] = []
    for item in addresses:
        try:
            address = ipaddress.ip_address(item["local"])
            prefix = int(item["prefixlen"])
        except (KeyError, ValueError, TypeError):
            continue
        if address.is_loopback or address.is_link_local or address.is_multicast or address.is_unspecified:
            continue
        if address.version == 4 and any(address in ipaddress.ip_network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
            found.append((address, prefix))
        elif address.version == 6 and address in ipaddress.ip_network("fc00::/7"):
            found.append((address, prefix))
    return found


def select_primary_lan(route_data: list[dict[str, Any]], interfaces: list[dict[str, Any]]) -> tuple[str, str, str]:
    devices = sorted({str(route.get("dev")) for route in route_data if route.get("dev")})
    if len(devices) != 1:
        raise ValueError(f"expected exactly one default-route interface; found {devices or 'none'}")
    device = devices[0]
    interface = next((item for item in interfaces if item.get("ifname") == device and "UP" in item.get("flags", [])), None)
    if interface is None:
        raise ValueError(f"default-route interface {device} is not up")
    candidates = private_candidates(interface.get("addr_info") or [])
    ipv4 = [item for item in candidates if item[0].version == 4]
    ipv6 = [item for item in candidates if item[0].version == 6]
    selected = ipv4 if ipv4 else ipv6
    if len(selected) != 1:
        raise ValueError(f"expected exactly one private address on {device}; found {[str(item[0]) for item in selected]}")
    address, prefix = selected[0]
    network = ipaddress.ip_interface(f"{address}/{prefix}").network
    return device, str(address), str(network)


def write_config(address: str, cidr: str, path: Path = CONFIG) -> None:
    if path.exists():
        raise FileExistsError(f"refusing to overwrite existing LAN config: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = f"XCACHE_LAN_ADDRESS={address}\nXCACHE_LAN_CIDR={cidr}\n"
    fd, temporary = tempfile.mkstemp(prefix=".network.env.", dir=path.parent, text=True)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="ascii") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        os.chown(path, 0, 0)
        os.chmod(path, 0o600)
    except Exception:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def main() -> int:
    if os.geteuid() != 0:
        print("xcache-firstboot-network: must run as root", file=sys.stderr)
        return 2
    try:
        if CONFIG.exists():
            print("LAN configuration already exists; leaving it unchanged.")
            return 0
        routes = run_json(["ip", "-j", "route", "show", "default"])
        interfaces = run_json(["ip", "-j", "address", "show", "up"])
        device, address, cidr = select_primary_lan(routes, interfaces)
        write_config(address, cidr)
        print(json.dumps({"interface": device, "address": address, "cidr": cidr, "config": str(CONFIG)}, indent=2))
        return 0
    except (OSError, ValueError, subprocess.CalledProcessError, json.JSONDecodeError, FileExistsError) as exc:
        print(f"xcache-firstboot-network: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
