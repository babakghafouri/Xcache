#!/usr/bin/env python3
"""Validate a LAN-only management bind address and subnet.\n\nThis check is a prerequisite for appliance Compose startup.

Only RFC1918 IPv4 and IPv6 unique-local addresses are accepted.
No network or firewall changes are performed by this validator.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import sys


def validate_lan_binding(address_text: str, cidr_text: str) -> dict[str, str]:
    address = ipaddress.ip_address(address_text.strip())
    network = ipaddress.ip_network(cidr_text.strip(), strict=False)

    if address.version != network.version:
        raise ValueError("management address and LAN subnet use different IP versions")
    if address.is_loopback or address.is_link_local or address.is_multicast or address.is_unspecified:
        raise ValueError("management address must be a usable private LAN address")

    if address.version == 4:
        allowed = ipaddress.ip_network("10.0.0.0/8"), ipaddress.ip_network("172.16.0.0/12"), ipaddress.ip_network("192.168.0.0/16")
    else:
        allowed = (ipaddress.ip_network("fc00::/7"),)

    if not any(address in private_network for private_network in allowed):
        raise ValueError("management address must be RFC1918 IPv4 or IPv6 unique-local")
    if address not in network:
        raise ValueError("management address is outside the configured LAN subnet")
    if network.prefixlen == 0:
        raise ValueError("default-route-wide LAN subnets are not accepted")

    return {"address": str(address), "cidr": str(network), "access": "lan-only"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--address", required=True, help="Selected private LAN IP")
    parser.add_argument("--cidr", required=True, help="LAN subnet in CIDR notation")
    args = parser.parse_args()
    try:
        print(json.dumps(validate_lan_binding(args.address, args.cidr), indent=2))
        return 0
    except ValueError as exc:
        print(f"xcache-lan-validate: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
