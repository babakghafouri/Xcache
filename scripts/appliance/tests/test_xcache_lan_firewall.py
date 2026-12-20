import importlib.util
import ipaddress
from pathlib import Path
import unittest

MODULE_PATH = Path(__file__).resolve().parents[1] / "xcache-lan-firewall.py"
SPEC = importlib.util.spec_from_file_location("xcache_lan_firewall", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(MODULE)


class LanFirewallTests(unittest.TestCase):
    def test_generates_ipv4_input_and_docker_forward_rules(self):
        rules = MODULE.nft_rules(ipaddress.ip_network("192.168.10.0/24"), 8080)
        self.assertIn("ip saddr 192.168.10.0/24 tcp dport 8080 accept", rules)
        self.assertIn("ct original proto-dst 8080 accept", rules)
        self.assertIn("ct original proto-dst 8080 drop", rules)

    def test_generates_ipv6_source_match(self):
        rules = MODULE.nft_rules(ipaddress.ip_network("fd12:3456::/64"), 8080)
        self.assertIn("ip6 saddr fd12:3456::/64", rules)

    def test_rejects_public_or_unassigned_network_address(self):
        with self.assertRaises(ValueError):
            MODULE.validate("8.8.8.8", "8.8.8.0/24", 8080)
        with self.assertRaises(ValueError):
            MODULE.validate("192.168.10.5", "192.168.20.0/24", 8080)

    def test_rejects_invalid_port(self):
        with self.assertRaises(ValueError):
            MODULE.validate("192.168.10.5", "192.168.10.0/24", 0)


if __name__ == "__main__":
    unittest.main()
