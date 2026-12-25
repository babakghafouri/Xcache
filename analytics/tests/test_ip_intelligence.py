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
