from backend.dns_health import inspect_dns_listeners


def proc_table(*rows):
    return "  sl  local_address rem_address   st\n" + "".join(rows)


def write_tables(root, *, udp=""):
    net = root / "net"
    net.mkdir(parents=True)
    (net / "udp").write_text(proc_table(udp), encoding="ascii")
    (net / "udp6").write_text(proc_table(), encoding="ascii")
    (net / "tcp").write_text(proc_table(), encoding="ascii")
    (net / "tcp6").write_text(proc_table(), encoding="ascii")


def test_port_53_conflict_is_reported_without_socket_mutation(tmp_path):
    write_tables(tmp_path, udp="  42: 062C1EAC:0035 00000000:0000 07 00000000:00000000 00:00000000 00000000 0 0 123\n")
    result = inspect_dns_listeners(tmp_path)
    assert result["available"] is True
    assert result["state"] == "conflict"
    assert result["conflict"] is True
    assert result["listeners"] == [{
        "protocol": "UDP", "family": "IPv4", "address": "172.30.44.6", "port": 53
    }]


def test_tcp_listener_on_ipv6_wildcard_is_reported(tmp_path):
    write_tables(tmp_path)
    (tmp_path / "net" / "tcp6").write_text(
        proc_table("  1: 00000000000000000000000000000000:0035 "
                   "00000000000000000000000000000000:0000 0A 00000000:00000000 "
                   "00:00000000 00000000 0 0 1\n"), encoding="ascii"
    )
    result = inspect_dns_listeners(tmp_path)
    assert result["available"] is True
    assert result["state"] == "conflict"
    assert result["listeners"] == [{
        "protocol": "TCP", "family": "IPv6", "address": "::", "port": 53
    }]


def test_non_dns_ports_and_non_listening_tcp_sockets_are_ignored(tmp_path):
    write_tables(tmp_path, udp="  1: 0100007F:0036 00000000:0000 07 00000000:00000000 00:00000000 00000000 0 0 1\n")
    (tmp_path / "net" / "tcp").write_text(
        proc_table("  2: 0100007F:0035 00000000:0000 01 00000000:00000000 "
                   "00:00000000 00000000 0 0 2\n"), encoding="ascii"
    )
    result = inspect_dns_listeners(tmp_path)
    assert result["available"] is True
    assert result["state"] == "clear"
    assert result["listeners"] == []
    assert result["conflict"] is False


def test_missing_procfs_family_is_unknown_not_clear(tmp_path):
    write_tables(tmp_path)
    (tmp_path / "net" / "udp6").unlink()
    result = inspect_dns_listeners(tmp_path)
    assert result["available"] is False
    assert result["state"] == "unknown"
    assert result["conflict"] is None
    assert result["unavailable_sources"] == ["udp6"]


def test_malformed_procfs_data_is_unknown(tmp_path):
    write_tables(tmp_path, udp="broken row\n")
    result = inspect_dns_listeners(tmp_path)
    assert result["available"] is False
    assert result["state"] == "unknown"
    assert result["invalid_sources"] == ["udp4"]
