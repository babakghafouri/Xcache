#!/usr/bin/env python3
"""Apply a narrowly scoped nftables allow-list for the XCache management port.

Only TCP traffic addressed to the configured Docker-published management port is
restricted. Other host and container traffic is left untouched. Run as root.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import shutil
import subprocess
import sys
from typing import Any


TABLE = "xcache_appliance"


def validate(address_text: str, cidr_text: str, port: int) -> tuple[ipaddress._BaseAddress, ipaddress._BaseNetwork, int]:
    address = ipaddress.ip_address(address_text.strip())
    network = ipaddress.ip_network(cidr_text.strip(), strict=False)
    if address.version != network.version or address not in network:
        raise ValueError("management address must belong to the configured LAN subnet")
    if address.is_loopback or address.is_link_local or address.is_multicast or address.is_unspecified or address.is_reserved:
        raise ValueError("management address is not a usable LAN address")
    private_ranges = (
        (ipaddress.ip_network("10.0.0.0/8"), ipaddress.ip_network("172.16.0.0/12"), ipaddress.ip_network("192.168.0.0/16"))
        if address.version == 4 else (ipaddress.ip_network("fc00::/7"),)
    )
    if not any(address in item for item in private_ranges):
        raise ValueError("management address must be RFC1918 IPv4 or IPv6 unique-local")
    if not 1 <= port <= 65535:
        raise ValueError("management port must be between 1 and 65535")
    return address, network, port


def nft_rules(network: ipaddress._BaseNetwork, port: int) -> str:
    family = "ip" if network.version == 4 else "ip6"
    source = f"{family} saddr {network}"
    return "\n".join([
        f"add table inet {TABLE}",
        f"add chain inet {TABLE} input {{ type filter hook input priority -5; policy accept; }}",
        f"add chain inet {TABLE} forward {{ type filter hook forward priority -5; policy accept; }}",
        f"add rule inet {TABLE} input {source} tcp dport {port} accept",
        f"add rule inet {TABLE} input tcp dport {port} drop",
        f"add rule inet {TABLE} forward meta l4proto tcp {source} ct original proto-dst {port} accept",
        f"add rule inet {TABLE} forward meta l4proto tcp ct original proto-dst {port} drop",
        "",
    ])


def address_is_assigned(address: ipaddress._BaseAddress) -> bool:
    if not shutil.which("ip"):
        raise RuntimeError("iproute2 is required")
    result = subprocess.run(
        ["ip", "-j", "address", "show"],
        check=True, capture_output=True, text=True,
    )
    interfaces: list[dict[str, Any]] = json.loads(result.stdout)
    for interface in interfaces:
        for info in interface.get("addr_info") or []:
            local = info.get("local")
            if local and ipaddress.ip_address(local) == address:
                return True
    return False


def apply_rules(network: ipaddress._BaseNetwork, port: int) -> None:
    if not shutil.which("nft"):
        raise RuntimeError("nftables is required; install nftables before starting the appliance")
    exists = subprocess.run(
        ["nft", "list", "table", "inet", TABLE],
        capture_output=True, text=True,
    ).returncode == 0
    batch = (f"delete table inet {TABLE}\n" if exists else "") + nft_rules(network, port)
    subprocess.run(["nft", "-f", "-"], input=batch, text=True, check=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--address", required=True)
    parser.add_argument("--cidr", required=True)
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--apply", action="store_true", help="apply rules (default is print-only)")
    args = parser.parse_args()
    try:
        address, network, port = validate(args.address, args.cidr, args.port)
        if args.apply:
            if not address_is_assigned(address):
                raise ValueError("selected management IP is not currently assigned to this host")
            if not hasattr(__import__("os"), "geteuid") or __import__("os").geteuid() != 0:
                raise ValueError("apply mode must run as root")
            apply_rules(network, port)
            print(f"Applied LAN allow-list for TCP/{port} from {network}")
        else:
            print(nft_rules(network, port), end="")
        return 0
    except (ValueError, OSError, subprocess.CalledProcessError, json.JSONDecodeError, RuntimeError) as exc:
        print(f"xcache-lan-firewall: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
