"""Privacy-conscious IP classification and optional RDAP lookup.

No external lookup is performed unless XCA_RDAP_ENABLED=true. GeoIP coordinates
are intentionally not inferred here; the collector's local MMDB enrichment is
the source of observed geography.
"""
import ipaddress
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict

CGNAT = ipaddress.ip_network("100.64.0.0/10")
ULA = ipaddress.ip_network("fc00::/7")
DOC_V4 = (ipaddress.ip_network("192.0.2.0/24"), ipaddress.ip_network("198.51.100.0/24"), ipaddress.ip_network("203.0.113.0/24"))
DOC_V6 = (ipaddress.ip_network("2001:db8::/32"),)
RDAP_BOOTSTRAP = {
    4: "https://data.iana.org/rdap/ipv4.json",
    6: "https://data.iana.org/rdap/ipv6.json",
}
RDAP_HOST_SUFFIXES = ("arin.net", "ripe.net", "apnic.net", "lacnic.net", "afrinic.net")
_MAX_BODY = 1024 * 1024
_lock = threading.Lock()
_semaphore = threading.BoundedSemaphore(4)
_cache = OrderedDict()
_bootstrap_cache = {}
_last_request = 0.0


def parse_ip(value):
    try:
        address = ipaddress.ip_address(str(value).strip())
    except (ValueError, TypeError, AttributeError):
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        return address.ipv4_mapped
    return address


def classify_ip(value):
    address = parse_ip(value)
    if address is None:
        return {"valid": False, "ip": None, "network_type": "invalid", "is_public": False}
    if address.is_loopback:
        kind = "loopback"
    elif address.is_link_local:
        kind = "link_local"
    elif address.is_multicast:
        kind = "multicast"
    elif address.version == 4 and address in CGNAT:
        kind = "cgnat"
    elif address.version == 6 and address in ULA:
        kind = "ula"
    elif address.version == 4 and any(address in n for n in DOC_V4):
        kind = "documentation"
    elif address.version == 6 and any(address in n for n in DOC_V6):
        kind = "documentation"
    elif address.is_reserved:
        kind = "reserved"
    elif address.is_private:
        kind = "private"
    elif address.is_global:
        kind = "public"
    else:
        kind = "reserved"
    return {
        "valid": True,
        "ip": str(address),
        "version": address.version,
        "network_type": kind,
        "is_public": kind == "public",
        "country": None,
        "region": None,
        "city": None,
        "latitude": None,
        "longitude": None,
    }


def _https_json(url, timeout=3):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("RDAP URL must use HTTPS")
    request = urllib.request.Request(url, headers={"Accept": "application/rdap+json, application/json", "User-Agent": "XCache-Network-Intelligence/1.0"})
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            raise urllib.error.HTTPError(req.full_url, code, "redirect refused", headers, fp)
    opener = urllib.request.build_opener(NoRedirect)
    with opener.open(request, timeout=timeout) as response:
        if response.status != 200:
            raise ValueError("RDAP returned non-200 response")
        raw = response.read(_MAX_BODY + 1)
    if len(raw) > _MAX_BODY:
        raise ValueError("RDAP response too large")
    return json.loads(raw.decode("utf-8"))


def _bootstrap(version):
    now = time.monotonic()
    with _lock:
        item = _bootstrap_cache.get(version)
        if item and item[0] > now:
            return item[1]
    data = _https_json(RDAP_BOOTSTRAP[version])
    services = data.get("services", [])
    entries = []
    for service in services:
        if not isinstance(service, list) or len(service) != 2:
            continue
        prefixes, urls = service
        if not isinstance(prefixes, list) or not isinstance(urls, list):
            continue
        for prefix in prefixes:
            try:
                network = ipaddress.ip_network(prefix, strict=False)
            except ValueError:
                continue
            if network.version == version:
                for base in urls:
                    parsed = urllib.parse.urlsplit(base)
                    host = (parsed.hostname or "").lower()
                    if parsed.scheme == "https" and any(host == suffix or host.endswith("." + suffix) for suffix in RDAP_HOST_SUFFIXES):
                        entries.append((network, base.rstrip("/") + "/"))
    with _lock:
        _bootstrap_cache[version] = (now + 86400, entries)
    return entries


def _pick_network(address):
    matches = [(net.prefixlen, base, net) for net, base in _bootstrap(address.version) if address in net]
    if not matches:
        return None
    _, base, net = max(matches, key=lambda x: x[0])
    return base, net


def _rdap_summary(data, base, network, address):
    events = data.get("events") if isinstance(data.get("events"), list) else []
    dates = {}
    for event in events:
        if isinstance(event, dict) and event.get("eventAction") in ("registration", "last changed"):
            dates[event["eventAction"]] = event.get("eventDate")
    entities = data.get("entities") if isinstance(data.get("entities"), list) else []
    abuse_available = any("abuse" in (e.get("roles") or []) for e in entities if isinstance(e, dict))
    cidrs = data.get("cidr0_cidrs") if isinstance(data.get("cidr0_cidrs"), list) else []
    cidr = str(network)
    if cidrs and isinstance(cidrs[0], dict):
        item = cidrs[0]
        prefix = item.get("v4prefix") or item.get("v6prefix")
        length = item.get("length")
        if prefix and isinstance(length, int) and 0 <= length <= address.max_prefixlen:
            cidr = f"{prefix}/{length}"
    return {
        "source": "RDAP",
        "source_url": base + "ip/" + urllib.parse.quote(str(address), safe=""),
        "rir": urllib.parse.urlsplit(base).hostname,
        "name": data.get("name"),
        "handle": data.get("handle"),
        "cidr": cidr,
        "start_address": data.get("startAddress"),
        "end_address": data.get("endAddress"),
        "registration_country": data.get("country"),
        "registration_date": dates.get("registration"),
        "last_changed": dates.get("last changed"),
        "abuse_contact_available": abuse_available,
    }


def lookup_rdap(value):
    """Bounded, cached, optional RDAP lookup. Never called on the request ingest path."""
    if os.getenv("XCA_RDAP_ENABLED", "false").lower() not in ("1", "true", "yes"):
        return {"enabled": False, "status": "disabled", "data": None}
    classified = classify_ip(value)
    if not classified["valid"] or not classified["is_public"]:
        return {"enabled": True, "status": "not_public", "data": None}
    address = ipaddress.ip_address(classified["ip"])
    now = time.monotonic()
    key = str(address)
    with _lock:
        cached = _cache.get(key)
        if cached and cached[0] > now:
            _cache.move_to_end(key)
            return cached[1]
    if not _semaphore.acquire(blocking=False):
        return {"enabled": True, "status": "busy", "data": None}
    try:
        global _last_request
        with _lock:
            now = time.monotonic()
            wait = max(0.0, _last_request + 0.25 - now)
            _last_request = max(now, _last_request + 0.25)
        if wait:
            time.sleep(wait)
        picked = _pick_network(address)
        if not picked:
            result = {"enabled": True, "status": "not_found", "data": None}
            ttl = 300
        else:
            base, network = picked
            data = _https_json(base + "ip/" + urllib.parse.quote(str(address), safe=""))
            result = {"enabled": True, "status": "ok", "data": _rdap_summary(data, base, network, address)}
            ttl = 3600
        with _lock:
            _cache[key] = (time.monotonic() + ttl, result)
            _cache.move_to_end(key)
            while len(_cache) > 2048:
                _cache.popitem(last=False)
        return result
    except Exception:
        result = {"enabled": True, "status": "unavailable", "data": None}
        with _lock:
            _cache[key] = (time.monotonic() + 60, result)
            _cache.move_to_end(key)
            while len(_cache) > 2048:
                _cache.popitem(last=False)
        return result
    finally:
        _semaphore.release()
