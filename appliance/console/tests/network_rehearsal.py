#!/usr/bin/env python3
"""Offline Netplan schema/generator rehearsal; never calls apply/try or writes host YAML."""
import importlib.machinery
import importlib.util
import os
import sys
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import unittest

NETPLAN = shutil.which("netplan")
HELPER = Path(__file__).resolve().parents[1] / "xcache-network"
REQUIRE_HELPER = "--require-helper" in sys.argv
if REQUIRE_HELPER:
    sys.argv.remove("--require-helper")
if REQUIRE_HELPER and not HELPER.is_file():
    raise SystemExit("Required XCache network helper missing")
def load_helper():
    loader = importlib.machinery.SourceFileLoader("xcache_network_rehearsal", str(HELPER))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = module
    loader.exec_module(module)
    return module
# RFC 5737 documentation addresses only; these are never applied to a live NIC.
INTERFACE = "ens192"
ADDRESS = "192.0.2.166/24"
GATEWAY = "192.0.2.1"
DNS = "192.0.2.53"

DHCP = """network:
  version: 2
  renderer: networkd
  ethernets:
    ens192:
      dhcp4: true
      dhcp6: false
"""
STATIC = """network:
  version: 2
  renderer: networkd
  ethernets:
    ens192:
      dhcp4: false
      dhcp6: false
      addresses:
        - 192.0.2.166/24
      routes:
        - to: default
          via: 192.0.2.1
      nameservers:
        addresses: [192.0.2.53]
"""

def host_yaml_fingerprints():
    """Only metadata and digest; never print real configuration."""
    import hashlib
    found = {}
    for dirname in ("/lib/netplan", "/etc/netplan", "/run/netplan"):
        for path in sorted(Path(dirname).glob("*.yaml")):
            try:
                # Do not dereference unexpected symlinks.
                if path.is_symlink():
                    found[str(path)] = ("symlink", os.readlink(path))
                elif path.is_file():
                    found[str(path)] = (stat.S_IMODE(path.stat().st_mode),
                                        hashlib.sha256(path.read_bytes()).hexdigest())
            except OSError:
                found[str(path)] = ("unreadable",)
    return found


@unittest.skipUnless(NETPLAN, "Netplan executable absent; CI runs a real isolated generator")
class NetplanOfflineRehearsal(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="xcache-netplan-rehearsal-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.conf = self.root / "etc/netplan/50-xcache-fixture.yaml"
        self.conf.parent.mkdir(parents=True)
        self.host_before = host_yaml_fingerprints()

    def tearDown(self):
        self.assertEqual(self.host_before, host_yaml_fingerprints(),
                         "host Netplan YAML must not change")

    def write(self, text):
        if isinstance(text, bytes):
            self.conf.write_bytes(text)
        else:
            self.conf.write_text(text)
        self.conf.chmod(0o600)


    def generate(self):
        # The only real Netplan operation allowed in this rehearsal. The
        # --root-dir argument is mandatory and points into our temp directory.
        output = subprocess.run((NETPLAN, "generate", "--root-dir", str(self.root)),
                                stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, timeout=30, check=False,
                                env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                                     "LANG": "C", "LC_ALL": "C"})
        self.assertEqual(output.returncode, 0, output.stderr)
        files = list((self.root / "run/systemd/network").glob("*.network"))
        selected = [p for p in files if p.name.endswith("-ens192.network")]
        self.assertEqual(len(selected), 1)
        return selected[0].read_text()

    def assert_dhcp(self, network):
        self.assertRegex(network, r"(?m)^DHCP=ipv4$")
        self.assertNotIn(ADDRESS, network)
        self.assertNotIn(GATEWAY, network)
        self.assertNotIn(DNS, network)

    def assert_static(self, network):
        self.assertNotRegex(network, r"(?m)^DHCP=(?:yes|ipv4|both)$")
        self.assertIn("Address=" + ADDRESS, network)
        self.assertIn("DNS=" + DNS, network)
        self.assertIn("Gateway=" + GATEWAY, network)
        self.assertRegex(network, r"(?m)^Destination=0\.0\.0\.0/0$")

    def test_dhcp_to_same_ip_static_and_restore_original(self):
        self.write(DHCP)
        original = self.conf.read_bytes()
        self.assert_dhcp(self.generate())
        self.write(STATIC)
        self.assert_static(self.generate())
        # Simulate transaction cancellation on disk; real runtime try
        # cancellation/rollback is deliberately NOT performed here.
        self.conf.write_bytes(original)
        self.assertEqual(self.conf.read_bytes(), original)
        self.assert_dhcp(self.generate())

    def test_static_to_dhcp_drops_old_address_route_dns(self):
        self.write(STATIC)
        self.assert_static(self.generate())
        self.write(DHCP)
        self.assert_dhcp(self.generate())

    @unittest.skipUnless(HELPER.is_file(), "network helper is not present on standalone rehearsal branch")
    def test_exact_helper_dhcp_to_static_dhcp_and_disk_restore(self):
        helper = load_helper()
        original = DHCP.encode()
        self.write(original)
        self.assert_dhcp(self.generate())
        static = helper.render_yaml(original, INTERFACE,
                                    {"mode": "static", "address": ADDRESS,
                                     "gateway": GATEWAY, "dns": [DNS]})
        self.assertIsInstance(static, bytes)
        self.write(static)
        self.assert_static(self.generate())
        dhcp = helper.render_yaml(static, INTERFACE,
                                  {"mode": "dhcp", "address": None,
                                   "gateway": None, "dns": []})
        self.assertIsInstance(dhcp, bytes)
        self.write(dhcp)
        self.assert_dhcp(self.generate())
        self.write(original)
        self.assertEqual(self.conf.read_bytes(), original)
        self.assert_dhcp(self.generate())

    @unittest.skipUnless(HELPER.is_file(), "network helper is not present on standalone rehearsal branch")
    def test_exact_helper_preserves_other_nic_dhcp6_optional_and_dns_search(self):
        helper = load_helper()
        original = DHCP.replace("dhcp6: false", "dhcp6: true\n      optional: true\n      nameservers:\n        search: [example.test]").encode()
        other = b"    ens224:\n      dhcp4: true\n      optional: true\n"
        original += other
        static = helper.render_yaml(original, INTERFACE,
                                    {"mode": "static", "address": ADDRESS,
                                     "gateway": GATEWAY, "dns": [DNS]})
        self.assertTrue(static.endswith(other), "unrelated NIC YAML bytes must be preserved")
        self.write(static)
        network = self.generate()
        self.assertRegex(network, r"(?m)^DHCP=ipv6$")
        self.assertIn("Address=" + ADDRESS, network)
        self.assertIn("Domains=example.test", network)
        dhcp = helper.render_yaml(static, INTERFACE,
                                  {"mode": "dhcp", "address": None,
                                   "gateway": None, "dns": []})
        self.assertTrue(dhcp.endswith(other))
        self.write(dhcp)
        network = self.generate()
        self.assertRegex(network, r"(?m)^DHCP=(?:yes|both)$")
        self.assertNotIn(ADDRESS, network)
        self.assertNotIn(GATEWAY, network)
        self.assertNotIn(DNS, network)
        self.assertIn("Domains=example.test", network)

    @unittest.skipUnless(HELPER.is_file(), "network helper is not present on standalone rehearsal branch")
    def test_vmware_installer_mac_binding_preserved_in_real_generator(self):
        helper = load_helper()
        binding = b"      match: {macaddress: '02:00:00:00:00:34'}\n      set-name: ens192\n"
        original = DHCP.encode().replace(b"      dhcp6: false\n", b"      dhcp6: true\n"+binding)
        self.write(original)
        self.assertRegex(self.generate(), r"(?m)^DHCP=(?:yes|both)$")
        candidate = helper.render_yaml(original, INTERFACE,
                                    {"mode":"static", "address":ADDRESS, "gateway":GATEWAY, "dns":[DNS]})
        self.assertIn(binding, candidate)
        self.write(candidate)
        self.assert_static(self.generate())
        links = list((self.root / "run/systemd/network").glob("*.link"))
        self.assertTrue(any("Name=ens192" in p.read_text() and "02:00:00:00:00:34" in p.read_text() for p in links))
        back = helper.render_yaml(candidate, INTERFACE, {"mode":"dhcp","address":None,"gateway":None,"dns":[]})
        self.assertIn(binding, back)
        self.write(back)
        self.assertRegex(self.generate(), r"(?m)^DHCP=(?:yes|both)$")

    @unittest.skipUnless(HELPER.is_file(), "network helper is not present")
    def test_legacy_dhcp_overrides_preserved_with_real_generator(self):
        helper=load_helper()
        binding=b"      match: {macaddress: '02:00:00:00:00:34'}\n      set-name: ens192\n"
        original=DHCP.encode().replace(b"      dhcp6: false\n", b"      dhcp6: true\n"+binding+
                         b"      dhcp4-overrides: {use-dns: false}\n      dhcp6-overrides: {use-dns: false}\n      nameservers:\n        addresses: [192.0.2.53, 192.0.2.54]\n")
        self.write(original)
        self.assertRegex(self.generate(),r"(?m)^DHCP=(?:yes|both)$")
        candidate=helper.render_yaml(original,INTERFACE,{"mode":"static","address":ADDRESS,"gateway":GATEWAY,"dns":[DNS]})
        self.assertIn(binding,candidate)
        self.write(candidate)
        self.assert_static(self.generate())
        self.assertIn(b"dhcp6-overrides: {use-dns: false}",candidate)
        changed=helper.render_yaml(original,INTERFACE,{"mode":"dhcp","address":None,"gateway":None,"dns":["192.0.2.55"]})
        self.write(changed)
        net=self.generate()
        self.assertRegex(net,r"(?m)^DHCP=(?:yes|both)$")
        self.assertIn("DNS=192.0.2.55",net)
        self.assertIn("UseDNS=false",net)

    def test_invalid_static_rejected_by_real_generator(self):
        self.write(STATIC.replace(ADDRESS, "192.0.2.999/24"))
        result = subprocess.run((NETPLAN, "generate", "--root-dir", str(self.root)),
                                stdin=subprocess.DEVNULL, capture_output=True,
                                timeout=30, check=False)
        self.assertNotEqual(result.returncode, 0)

if __name__ == "__main__":
    if not NETPLAN:
        raise SystemExit("Install real Netplan in disposable test container before running this rehearsal")
    unittest.main()
