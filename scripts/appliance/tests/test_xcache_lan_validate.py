import importlib.util
from pathlib import Path
import unittest

MODULE_PATH = Path(__file__).resolve().parents[1] / "xcache-lan-validate.py"
SPEC = importlib.util.spec_from_file_location("xcache_lan_validate", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(MODULE)
validate_lan_binding = MODULE.validate_lan_binding


class LanBindingTests(unittest.TestCase):
    def test_accepts_rfc1918_address_inside_subnet(self):
        result = validate_lan_binding("192.168.10.5", "192.168.10.0/24")
        self.assertEqual(result["address"], "192.168.10.5")
        self.assertEqual(result["access"], "lan-only")

    def test_accepts_ipv6_unique_local(self):
        result = validate_lan_binding("fd12:3456::10", "fd12:3456::/64")
        self.assertEqual(result["address"], "fd12:3456::10")

    def test_rejects_public_address(self):
        with self.assertRaises(ValueError):
            validate_lan_binding("8.8.8.8", "8.8.8.0/24")

    def test_rejects_loopback_link_local_and_wildcard(self):
        for address, cidr in [
            ("127.0.0.1", "127.0.0.0/8"),
            ("169.254.1.5", "169.254.0.0/16"),
            ("0.0.0.0", "0.0.0.0/0"),
        ]:
            with self.subTest(address=address), self.assertRaises(ValueError):
                validate_lan_binding(address, cidr)

    def test_rejects_address_outside_lan_subnet(self):
        with self.assertRaises(ValueError):
            validate_lan_binding("192.168.20.5", "192.168.10.0/24")

    def test_rejects_mixed_ip_versions(self):
        with self.assertRaises(ValueError):
            validate_lan_binding("192.168.10.5", "fd12:3456::/64")


if __name__ == "__main__":
    unittest.main()
