from backend.ip_intelligence import classify_ip, parse_ip


def test_ipv4_private_and_public_classification():
    assert classify_ip("192.168.10.2")["network_type"] == "private"
    assert classify_ip("8.8.8.8")["network_type"] == "public"
    assert classify_ip("100.64.1.1")["network_type"] == "cgnat"


def test_ipv6_classification():
    assert classify_ip("fd12:3456::1")["network_type"] == "ula"
    assert classify_ip("fe80::1")["network_type"] == "link_local"
    assert classify_ip("2001:4860:4860::8888")["network_type"] == "public"


def test_special_ranges_and_invalid_input():
    assert classify_ip("127.0.0.1")["network_type"] == "loopback"
    assert classify_ip("224.0.0.1")["network_type"] == "multicast"
    assert classify_ip("192.0.2.10")["network_type"] == "documentation"
    assert classify_ip("not-an-ip")["valid"] is False


def test_mapped_ipv4_is_normalized():
    assert parse_ip("::ffff:192.0.2.10").version == 4

def test_rdap_is_disabled_by_default(monkeypatch):
    from backend.ip_intelligence import lookup_rdap
    monkeypatch.delenv("XCA_RDAP_ENABLED", raising=False)
    assert lookup_rdap("8.8.8.8") == {"enabled": False, "status": "disabled", "data": None}


def test_rdap_never_sends_non_public_addresses(monkeypatch):
    from backend.ip_intelligence import lookup_rdap
    monkeypatch.setenv("XCA_RDAP_ENABLED", "true")
    assert lookup_rdap("100.64.10.1") == {"enabled": True, "status": "not_public", "data": None}


def test_rdap_summary_keeps_registration_country_separate():
    from ipaddress import ip_network, ip_address
    from backend.ip_intelligence import _rdap_summary
    result = _rdap_summary({
        "name": "Example Network",
        "handle": "EXAMPLE-1",
        "country": "US",
        "cidr0_cidrs": [{"v6prefix": "2001:db8::", "length": 32}],
        "events": [{"eventAction": "registration", "eventDate": "2020-01-01T00:00:00Z"}],
        "entities": [{"roles": ["abuse"]}],
    }, "https://rdap.arin.net/registry/", ip_network("2001:db8::/32"), ip_address("2001:db8::1"))
    assert result["cidr"] == "2001:db8::/32"
    assert result["registration_country"] == "US"
    assert result["abuse_contact_available"] is True
    assert "email" not in result
