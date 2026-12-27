from pathlib import Path
from types import SimpleNamespace
import pytest
import geoip2.database
import maxminddb
from geoip2.errors import AddressNotFoundError
from collector.parser import Geo


class RawReader:
    def __init__(self, kind, records):
        self.kind, self.records = kind, records
        self.calls = []
        self.closed = False
    def metadata(self):
        return SimpleNamespace(database_type=self.kind)
    def get(self, ip):
        self.calls.append(ip)
        result = self.records.get(ip)
        if isinstance(result, Exception):
            raise result
        return result
    def close(self):
        self.closed = True


class GeoLiteReader(RawReader):
    def city(self, ip):
        result = self.get(ip)
        if result is None:
            raise AddressNotFoundError("unmapped")
        return result
    def asn(self, ip):
        return self.city(ip)


@pytest.fixture
def install(monkeypatch):
    def configure(primary=None, fallback=None):
        def factory(mapping, filename):
            try:
                return mapping[Path(filename).name]
            except KeyError:
                raise FileNotFoundError(filename)
        monkeypatch.setattr(geoip2.database, "Reader", lambda filename: factory(primary or {}, filename))
        monkeypatch.setattr(maxminddb, "open_database", lambda filename: factory(fallback or {}, filename))
    return configure


def test_dbip_real_schema_city_and_asn(install):
    city = RawReader("DBIP-City-Lite", {"8.8.8.8":{
        "city":{"names":{"en":"Example City"}},
        "country":{"iso_code":"US"},
        "subdivisions":[{"names":{"en":"Area"}},{"names":{"en":"Specific Area"}}],
    }})
    asn = RawReader("DBIP-ASN-Lite (compat=GeoLite2-ASN)", {"8.8.8.8":{
        "autonomous_system_number":15169,"autonomous_system_organization":"Example organisation",
    }})
    install(fallback={"DBIP-City.mmdb":city,"DBIP-ASN.mmdb":asn})
    geo=Geo("/local")
    assert geo.lookup("8.8.8.8")==dict(country="US",region="Specific Area",city="Example City",asn=15169,isp="Example organisation")
    assert geo.lookup("8.8.8.8")["asn"]==15169
    assert asn.calls==["8.8.8.8"]  # Cached lookup, not a network request.
    assert geo.lookup("100.64.10.20")["asn"]==0
    assert geo.lookup("192.168.10.20")["country"]=="Unknown"
    assert asn.calls==["8.8.8.8"]
    geo.close()
    assert city.closed and asn.closed


def test_prefer_geolite2_and_fallback_per_kind_when_address_missing(install):
    primary = GeoLiteReader("GeoLite2-ASN", {"8.8.8.8":SimpleNamespace(
        autonomous_system_number=15169,autonomous_system_organization="Primary",
    )})
    fallback = RawReader("DBIP-ASN-Lite", {"8.8.8.8":{"autonomous_system_number":64512},
        "1.1.1.1":{"autonomous_system_number":13335,"autonomous_system_organization":"Fallback"}})
    install(primary={"GeoLite2-ASN.mmdb":primary},fallback={"DBIP-ASN.mmdb":fallback})
    geo=Geo("/local")
    assert geo.lookup("8.8.8.8")["isp"]=="Primary"
    assert not fallback.calls
    assert geo.lookup("1.1.1.1")["asn"]==13335
    assert fallback.calls==["1.1.1.1"]
    geo.close()


def test_dbip_invalid_metadata_and_corrupt_or_unmapped_records_are_unknown(install):
    wrong=RawReader("DBIP-ASN-Lite",{"8.8.8.8":{"country":{"iso_code":"US"}}})
    asn=RawReader("DBIP-ASN-Lite",{
        "8.8.8.8":{"autonomous_system_number":-10,"autonomous_system_organization":"Do not assign"},
        "1.1.1.1":ValueError("broken record"),
    })
    install(fallback={"DBIP-City.mmdb":wrong,"DBIP-ASN.mmdb":asn})
    geo=Geo("/local")
    unknown=dict(country="Unknown",region="Unknown",city="Unknown",asn=0,isp="Unknown")
    assert wrong.closed
    assert geo.lookup("8.8.8.8")==unknown
    assert geo.lookup("1.1.1.1")==unknown
    assert geo.lookup("9.9.9.9")==unknown
    geo.close()


def test_dbip_city_v6_partial_mappings_are_safe(install):
    city=RawReader("DBIP-City-Lite", {"2606:4700:4700::1111":{
        "country":{"iso_code":"ZZ"},"city":{"names":{"fa":"شهر نمونه"}},
        "subdivisions":[{},{"names":{"en":"Area"}}],
    }})
    install(fallback={"DBIP-City.mmdb":city})
    geo=Geo("/local")
    assert geo.lookup("2606:4700:4700::1111")==dict(
        country="Unknown",region="Area",city="شهر نمونه",asn=0,isp="Unknown")
    geo.close()
