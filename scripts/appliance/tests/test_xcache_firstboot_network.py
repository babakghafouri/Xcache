import importlib.util
from pathlib import Path
import unittest

MODULE_PATH = Path(__file__).resolve().parents[1] / "xcache-firstboot-network.py"
SPEC = importlib.util.spec_from_file_location("xcache_firstboot_network", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(MODULE)


class FirstBootLanDiscoveryTests(unittest.TestCase):
    def test_selects_single_private_ipv4_on_default_route_interface(self):
        routes = [{"dst": "default", "dev": "ens160"}]
        interfaces = [{
            "ifname": "ens160",
            "flags": ["BROADCAST", "UP", "LOWER_UP"],
            "addr_info": [
                {"family": "inet", "local": "192.168.10.20", "prefixlen": 24},
                {"family": "inet6", "local": "fe80::1", "prefixlen": 64},
            ],
        }]
        self.assertEqual(
            MODULE.select_primary_lan(routes, interfaces),
            ("ens160", "192.168.10.20", "192.168.10.0/24"),
        )

    def test_uses_unique_local_ipv6_when_no_private_ipv4_exists(self):
        routes = [{"dst": "default", "dev": "ens192"}]
        interfaces = [{
            "ifname": "ens192",
            "flags": ["UP"],
            "addr_info": [{"family": "inet6", "local": "fd12:3456::20", "prefixlen": 64}],
        }]
        self.assertEqual(
            MODULE.select_primary_lan(routes, interfaces),
            ("ens192", "fd12:3456::20", "fd12:3456::/64"),
        )

    def test_fails_closed_when_multiple_default_route_interfaces_exist(self):
        with self.assertRaises(ValueError):
            MODULE.select_primary_lan(
                [{"dev": "ens160"}, {"dev": "ens192"}],
                [],
            )

    def test_fails_closed_when_private_ipv4_is_ambiguous(self):
        routes = [{"dev": "ens160"}]
        interfaces = [{
            "ifname": "ens160",
            "flags": ["UP"],
            "addr_info": [
                {"local": "192.168.10.20", "prefixlen": 24},
                {"local": "10.10.10.20", "prefixlen": 24},
            ],
        }]
        with self.assertRaises(ValueError):
            MODULE.select_primary_lan(routes, interfaces)

    def test_ignores_public_address(self):
        self.assertEqual(
            MODULE.private_candidates([{"local": "8.8.8.8", "prefixlen": 24}]),
            [],
        )


if __name__ == "__main__":
    unittest.main()
