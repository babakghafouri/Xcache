"""Local-only enrichment of observed IPs, including historical Unknown rows."""
import logging
import os
import threading
from functools import lru_cache
from pathlib import Path
from backend.ip_intelligence import classify_ip

LOG = logging.getLogger(__name__)


class LocalGeo:
    def __init__(self, path):
        self.readers = {}
        self.sources = {}
        self.lock = threading.Lock()
        directory = Path(path)
        for kind in ('City', 'ASN'):
            for stem in ('GeoIP2-', 'GeoLite2-', 'DBIP-'):
                file = directory / (stem + kind + '.mmdb')
                if not file.is_file():
                    continue
                try:
                    import maxminddb
                    reader = maxminddb.open_database(str(file))
                    meta = reader.metadata()
                    if kind.lower() not in meta.database_type.lower():
                        reader.close()
                        continue
                    self.readers[kind] = reader
                    self.sources[kind] = dict(name=file.name, build=meta.build_epoch)
                    break
                except Exception:
                    LOG.warning('Cannot open %s', file.name)
        file = directory / 'IP2LOCATION.BIN'
        if file.is_file():
            try:
                import IP2Location
                db = IP2Location.IP2Location(str(file))
                self.sources['BIN'] = dict(name=file.name, build=int(file.stat().st_mtime))
                self.readers['BIN'] = db
            except Exception:
                LOG.warning('Cannot open IP2LOCATION.BIN')

    @lru_cache(maxsize=65536)
    def lookup(self, ip):
        info = classify_ip(ip)
        out = dict(country='Unknown', region='Unknown', city='Unknown',
                   asn=0, isp='Unknown', network_type=info['network_type'])
        if not info.get('is_public'):
            return out
        for kind, reader in self.readers.items():
            try:
                if kind == 'BIN':
                    with self.lock:
                        row = reader.get_all(info['ip'])
                    if out['country'] == 'Unknown' and len(row.country_short or '') == 2:
                        out.update(country=row.country_short.upper(), region=row.region or 'Unknown',
                                   city=row.city or 'Unknown')
                    continue
                row, prefix = reader.get_with_prefix_len(info['ip'])
                if not row:
                    continue
                if kind == 'City':
                    sub = (row.get('subdivisions') or [{}])[-1]
                    out.update(country=row.get('country', {}).get('iso_code') or 'Unknown',
                               region=sub.get('names', {}).get('en') or 'Unknown',
                               city=row.get('city', {}).get('names', {}).get('en') or 'Unknown')
                else:
                    out.update(asn=row.get('autonomous_system_number') or 0,
                               isp=row.get('autonomous_system_organization') or 'Unknown',
                               prefix_length=prefix)
            except Exception:
                LOG.warning('Local %s lookup failed', kind)
        return out


geo = LocalGeo(os.getenv('GEOIP_DIR', '/geoip'))


def summarize(rows, provider=geo):
    groups = {}
    for item in rows:
        loc = provider.lookup(item['client_ip'])
        public = loc['network_type'] == 'public'
        def field(name):
            value = loc[name]
            if public and value in (0, 'Unknown') and item.get(name):
                return item[name]
            return value
        key = tuple(field(k) for k in ('country', 'region', 'city', 'asn', 'isp', 'network_type'))
        group = groups.setdefault(key, dict(zip(('country','region','city','asn','isp','network_type'), key)))
        group['unique_ips'] = group.get('unique_ips', 0) + 1
        for k in ('total_bytes','hit_bytes','miss_bytes','other_bytes','requests','hit_requests','miss_requests'):
            group[k] = group.get(k, 0) + item.get(k, 0)
    for group in groups.values():
        group['byte_hit_ratio'] = 100 * group['hit_bytes'] / max(1, group['total_bytes'])
        group['request_hit_ratio'] = 100 * group['hit_requests'] / max(1, group['requests'])
    return sorted(groups.values(), key=lambda row: -row['total_bytes'])
