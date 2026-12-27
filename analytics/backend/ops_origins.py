"""Exact browser-origin policy. No wildcard, forwarded scheme, or subnet trust."""
import ipaddress
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

MAX_ORIGINS = 8
LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")
PRIVATE_NETS = tuple(ipaddress.ip_network(n) for n in
                     ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7"))


@dataclass(frozen=True)
class ManagementOrigin:
    value: str
    authority: str
    secure: bool


def exact_origin(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 300:
        raise ValueError("Invalid origin")
    try:
        parts = urlsplit(value)
        host, port = parts.hostname, parts.port
    except ValueError:
        raise ValueError("Invalid origin") from None
    if (parts.scheme not in ("http", "https") or not host or parts.path or parts.query
            or parts.fragment or parts.username is not None or parts.password is not None):
        raise ValueError("Specify exact origin without path or credentials")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None:
        if address.is_unspecified or address.is_multicast or address.is_link_local or getattr(address, "scope_id", None):
            raise ValueError("Invalid management address")
        authority = f"[{address.compressed}]" if address.version == 6 else address.compressed
    else:
        if len(host) > 253 or not all(LABEL.fullmatch(label) for label in host.split(".")):
            raise ValueError("Invalid management hostname")
        authority = host
    if port is not None:
        if port < 1:
            raise ValueError("Invalid origin port")
        if port != (443 if parts.scheme == "https" else 80):
            authority += f":{port}"
    # Match the canonical serialization actually sent by a modern browser.
    if value != parts.scheme + "://" + authority:
        raise ValueError("Use exact canonical browser origin")
    secure = parts.scheme == "https" or host in ("localhost", "127.0.0.1", "::1")
    if not secure and not (address and any(address in net for net in PRIVATE_NETS if address.version == net.version)):
        raise ValueError("Public or unverified HTTP management origin refused")
    return ManagementOrigin(value, authority, secure)


def management_origins(primary, additional=""):
    first = exact_origin(primary)
    if not first.secure:
        raise ValueError("Primary management origin must use HTTPS or loopback")
    values = [first] + ([exact_origin(v) for v in additional.split(",")] if additional else [])
    if len(values) > MAX_ORIGINS or len({o.authority for o in values}) != len(values):
        raise ValueError("Too many origins or ambiguous duplicate authority")
    return tuple(values)


def policy_for_headers(headers, allowed, *, mutate=False, sensitive=False):
    """Match actual Host and, for writes, the actual browser Origin; never trust X-Forwarded-*."""
    host = headers.get("Host", "")
    item = next((entry for entry in allowed if entry.authority == host.lower()), None)
    if item is None:
        raise ValueError("Unlisted management Host")
    origin = headers.get("Origin", "")
    site = headers.get("Sec-Fetch-Site", "same-origin")
    if (origin and origin != item.value) or site not in ("same-origin", "none"):
        raise ValueError("Same-origin access required")
    if (mutate or sensitive) and not item.secure:
        raise ValueError("Private HTTP is read-only; use HTTPS or loopback")
    if mutate and (origin != item.value or site != "same-origin" or
                   headers.get("X-XCache-Operation", "") != "1" or
                   headers.get("Content-Type", "").partition(";")[0].lower() != "application/json"):
        raise ValueError("Same-origin JSON confirmation required")
    return item


def dashboard_write_policy(headers, primary="", additional=""):
    # The normal read-only analytics deployment has no opt-in relay config;
    # enforce HTTPS/loopback and exact browser Host there too for alert writes.
    if primary:
        allowed = management_origins(primary, additional)
    else:
        if additional:
            raise ValueError("Primary management origin missing")
        allowed = (exact_origin(headers.get("Origin", "")),)
    return policy_for_headers(headers, allowed, mutate=True)
