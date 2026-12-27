"""Safe domain-catalog primitives for the XCache DNS engine.

This module is deliberately side-effect free: it never opens sockets, writes
Unbound files, reloads a daemon, or changes host networking.
"""
from __future__ import annotations

import ipaddress
import re
import shlex
from collections import defaultdict


_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_ZONE = re.compile(r'^\s*local-zone:\s*"([^"]+)"\s+([A-Za-z_-]+)\s*$')
_DATA = re.compile(r'^\s*local-data:\s*"([^"]+)"\s*$')


def canonical_domain(value: str) -> str:
    """Return a lower-case IDNA ASCII FQDN without a trailing dot."""
    if not isinstance(value, str):
        raise ValueError("domain must be text")
    raw = value.strip()
    if not raw or "*" in raw or "/" in raw or "\\" in raw:
        raise ValueError("invalid domain")
    raw = raw[:-1] if raw.endswith(".") else raw
    try:
        domain = raw.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise ValueError("invalid IDNA domain") from exc
    if len(domain) > 253 or not domain or any(not _LABEL.fullmatch(label) for label in domain.split(".")):
        raise ValueError("invalid domain labels")
    try:
        ipaddress.ip_address(domain)
    except ValueError:
        pass
    else:
        raise ValueError("IP literals are not domains")
    return domain


def parse_unbound_config(content: str) -> dict:
    """Parse local-zone/local-data directives, retaining duplicate and conflict evidence."""
    zones: dict[str, str] = {}
    records: dict[str, list[str]] = defaultdict(list)
    duplicate_zones, duplicate_records, conflicts = [], [], []
    for line_number, line in enumerate(content.splitlines(), 1):
        zone_match = _ZONE.match(line)
        if zone_match:
            name = canonical_domain(zone_match.group(1))
            mode = zone_match.group(2).lower()
            if name in zones:
                (duplicate_zones if zones[name] == mode else conflicts).append(
                    {"domain": name, "line": line_number, "kind": "zone", "existing": zones[name], "incoming": mode}
                )
            else:
                zones[name] = mode
            continue
        data_match = _DATA.match(line)
        if data_match:
            fields = shlex.split(data_match.group(1))
            if len(fields) < 3:
                raise ValueError(f"invalid local-data at line {line_number}")
            name = canonical_domain(fields[0])
            record = " ".join(fields)
            if record in records[name]:
                duplicate_records.append({"domain": name, "line": line_number, "record": record})
            elif records[name] and record not in records[name]:
                conflicts.append({"domain": name, "line": line_number, "kind": "record"})
                records[name].append(record)
            else:
                records[name].append(record)
    return {
        "zones": zones,
        "records": dict(records),
        "duplicate_zones": duplicate_zones,
        "duplicate_records": duplicate_records,
        "conflicts": conflicts,
        "orphan_records": sorted(set(records) - set(zones)),
    }


def merge_catalog(default_catalog: dict, xcc_domains, custom_domains, cache_target: str) -> dict:
    """Union default, active XCC and customer domains without deleting source records."""
    target = str(ipaddress.IPv4Address(cache_target))
    zones = {canonical_domain(item["name"]): item["mode"].lower() for item in default_catalog["zones"]}
    # The checked-in source snapshot stores record metadata objects, while unit
    # callers may use the normalized list-of-name form. Accept both explicitly.
    raw_records = default_catalog["records"]
    record_names = [
        item["name"] if isinstance(item, dict) else item
        for item in raw_records
    ]
    records = {canonical_domain(name): [] for name in record_names}
    sources = defaultdict(set)
    duplicates, conflicts = [], []

    for name in record_names:
        sources[canonical_domain(name)].add("default")
    for source, values in (("xcc", xcc_domains), ("custom", custom_domains)):
        for value in values:
            domain = canonical_domain(value)
            if sources[domain]:
                duplicates.append({"domain": domain, "source": source, "existing_sources": sorted(sources[domain])})
            sources[domain].add(source)

    # Preserve the special source record without inventing a local-zone.
    orphan_records = set(default_catalog.get("orphan_records", default_catalog.get("orphan_local_data", [])))
    all_domains = set(zones) | set(records) | set(sources)
    for domain in sorted(all_domains):
        if domain not in orphan_records and domain not in zones:
            zones[domain] = "redirect"
        if domain not in orphan_records:
            records.setdefault(domain, [])
        if not records[domain]:
            # The address is supplied at render time; do not retain a stale source IP.
            # Orphan local-data records remain records without acquiring a local-zone.
            records[domain] = [f"{domain}. A {target}"]

    return {
        "zones": zones,
        "records": records,
        "sources": {name: sorted(values) for name, values in sorted(sources.items())},
        "duplicates": duplicates,
        "conflicts": conflicts,
        "orphan_records": sorted(orphan_records),
        "cache_target": target,
    }


def render_unbound(catalog: dict) -> str:
    lines = ["# Generated by XCache DNS Engine; review preview before apply.", "server:"]
    for domain, mode in sorted(catalog["zones"].items()):
        lines.append(f'  local-zone: "{domain}." {mode}')
    for domain, values in sorted(catalog["records"].items()):
        for value in values:
            lines.append(f'  local-data: "{value}"')
    return "\n".join(lines) + "\n"
