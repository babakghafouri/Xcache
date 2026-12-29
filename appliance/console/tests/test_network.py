import importlib.machinery
import importlib.util
import json
import os
import pathlib
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("network", str(ROOT / "xcache-network"))
spec = importlib.util.spec_from_loader(loader.name, loader)
net = importlib.util.module_from_spec(spec)
loader.exec_module(net)

DHCP = b"""# XCache synthetic fixture
network:
  version: 2
  ethernets:
    ens34:
      dhcp4: true
      dhcp6: true
      optional: true
      nameservers:
        search: [example.net]
    ens35:
      dhcp4: false
      optional: true
# unrelated final comment
"""
STATIC = {"mode": "static", "address": "192.0.2.10/24", "gateway": "192.0.2.1",
          "dns": ["192.0.2.53"]}
NEW = {"mode": "static", "address": "192.0.2.20/24", "gateway": "192.0.2.1",
       "dns": ["192.0.2.53"]}
DHCP_REQUEST = {"mode": "dhcp", "address": None, "gateway": None, "dns": []}
# Synthetic VMware-installer style binding, not any live machine MAC.
VM_MAC = "02:00:00:00:00:34"
VM_BINDING = b"      match: {macaddress: '02:00:00:00:00:34'}\n      set-name: ens34\n"
VM_DHCP = DHCP.replace(b"      dhcp6: true\n", b"      dhcp6: true\n"+VM_BINDING, 1)


class FixtureManager(net.Manager):
    # Test fixture stored in /tmp; production requires root-owned parents.
    def trusted_directory(self):
        pass


class NetworkTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.temp.name)
        self.path = self.base / "00-installer-config.yaml"
        self.path.write_bytes(DHCP)
        self.path.chmod(0o600)
        self.enable = self.base / "approved"
        self.calls = []
        self.failure = None
        self.manager = FixtureManager(self.base, owner=os.geteuid(), enable=self.enable,
                                      runner=self.run_command, connectivity=lambda *_: True)

    def tearDown(self):
        self.temp.cleanup()

    def run_command(self, argv, **kwargs):
        self.calls.append(argv)
        if argv == (net.NETPLAN, "get"):
            return 0, self.path.read_text()
        if argv == (net.IP, "-j", "-4", "route", "show", "default"):
            return 0, json.dumps([{"dst":"default","dev":"ens34","gateway":"192.0.2.1","metric":100}])
        if argv == (net.IP, "-j", "-4", "addr", "show", "dev", "ens34"):
            address = "192.0.2.20" if self.failure == "wrong-address" and self.manager.marker.exists() and b"dhcp4: false" in self.path.read_bytes().split(b"ens35:")[0] else "192.0.2.10"
            return 0, json.dumps([{"ifname":"ens34","addr_info":[{"family":"inet","scope":"global","local":address,"prefixlen":24}]}])
        if argv == (net.IP, "-j", "link", "show", "dev", "ens34"):
            return 0, json.dumps([{"ifname": "ens34", "link_type": "ether",
                                   "address": "02:00:00:00:00:35" if self.failure == "mac-mismatch" else VM_MAC}])
        if argv == (net.RESOLVE, "dns", "ens34"):
            return 0, "Link 2 (ens34): 192.0.2.53\n"
        if argv[:2] == (net.NETPLAN, "generate"):
            if len(argv) == 4:
                fixture = pathlib.Path(argv[3]) / "etc/netplan" / self.path.name
                self.assertTrue(fixture.exists())
                self.assertEqual(fixture.stat().st_mode & 0o777, 0o600)
            return 0, ""
        if argv[:2] == (net.SYSTEMD_RUN, "--unit=xcache-network-rollback"):
            return (1 if self.failure == "timer" else 0), ""
        if argv[:2] == (net.SYSTEMCTL, "is-enabled"):
            return 0, ""
        if argv[:2] == (net.SYSTEMCTL, "stop"):
            return 0, ""
        if argv == (net.NETPLAN, "try", "--timeout", "120"):
            self.assertTrue(kwargs["interactive"])
            return (1 if self.failure == "trial" else 0), ""
        if argv == (net.NETPLAN, "apply"):
            self.assertEqual(self.path.read_bytes(), DHCP)
            return 0, ""
        raise AssertionError(argv)

    def approve_fixture(self):
        self.enable.write_text(net.APPROVAL)
        self.enable.chmod(0o600)

    def test_strict_preview_only_current_config_unchanged(self):
        status = self.manager.plan()["public"]
        self.assertEqual(status["interface"], "ens34")
        self.assertEqual(status["current"]["mode"], "dhcp")
        preview = self.manager.plan(NEW)["public"]
        self.assertFalse(preview["supported_apply"])
        self.assertIn("management-proxy", preview["apply_reason"])
        self.assertEqual(self.path.read_bytes(), DHCP)
        self.assertFalse(self.manager.marker.exists())
        self.assertFalse(any("apply" in cmd or "try" in cmd for cmd in self.calls))

    def test_render_preserves_other_interface_and_dhcp6(self):
        static = net.render_yaml(DHCP, "ens34", STATIC)
        before, after = net.parse_yaml(DHCP), net.parse_yaml(static)
        self.assertEqual(before["network"]["ethernets"]["ens35"], after["network"]["ethernets"]["ens35"])
        self.assertIn(DHCP.split(b"    ens35:")[1], static)
        chosen = after["network"]["ethernets"]["ens34"]
        self.assertEqual(chosen["dhcp6"], True)
        self.assertEqual(chosen["optional"], True)
        self.assertEqual(chosen["nameservers"]["search"], ["example.net"])
        self.assertEqual(chosen["addresses"], ["192.0.2.10/24"])
        back = net.render_yaml(static, "ens34", DHCP_REQUEST)
        chosen = net.parse_yaml(back)["network"]["ethernets"]["ens34"]
        self.assertTrue(chosen["dhcp4"])
        self.assertTrue(chosen["dhcp6"])
        self.assertNotIn("addresses", chosen)
        self.assertNotIn("routes", chosen)
        self.assertEqual(chosen["nameservers"], {"search":["example.net"]})

    def test_vmware_exact_mac_binding_status_preview_and_preservation(self):
        self.path.write_bytes(VM_DHCP)
        status = self.manager.plan()["public"]
        self.assertEqual(status["interface"], "ens34")
        self.assertEqual(status["current"]["mode"], "dhcp")
        self.assertIn((net.IP, "-j", "link", "show", "dev", "ens34"), self.calls)
        preview = self.manager.plan(STATIC)
        self.assertIn(VM_BINDING, preview["candidate"])
        self.assertEqual(self.path.read_bytes(), VM_DHCP)
        restored_candidate = net.render_yaml(preview["candidate"], "ens34", DHCP_REQUEST)
        self.assertIn(VM_BINDING, restored_candidate)
        self.assertEqual(net.simple_interface(net.parse_yaml(restored_candidate), "ens34")["mode"], "dhcp")
        self.failure = "mac-mismatch"
        with self.assertRaisesRegex(net.NetworkError, "MAC binding does not match"):
            self.manager.plan()

    def test_reject_broad_missing_and_mismatched_mac_binding(self):
        for binding in (
            b"      match: {macaddress: '02:00:00:00:00:34', driver: vmxnet3}\n      set-name: ens34\n",
            b"      match: {name: 'ens*'}\n      set-name: ens34\n",
            b"      match: {macaddress: '02:00:00:00:00:34'}\n      set-name: ens35\n",
            b"      match: {macaddress: 'ff:ff:ff:ff:ff:ff'}\n      set-name: ens34\n",
            b"      match: {macaddress: '02:00:*'}\n      set-name: ens34\n",
            b"      match: {macaddress: '02:00:00:00:00:34'}\n",
            b"      set-name: ens34\n",
        ):
            with self.subTest(binding=binding):
                self.path.write_bytes(VM_DHCP.replace(VM_BINDING, binding))
                with self.assertRaises(net.NetworkError):
                    self.manager.plan(STATIC)

    def test_invalid_requests_and_complex_yaml_rejected(self):
        for req in ({"op":"apply"}, {"op":"preview","mode":"dhcp","gateway":"192.0.2.1"},
                    {"op":"preview","mode":"static","address":"192.0.2.10/24","gateway":"198.51.100.1","dns":["192.0.2.53"]},
                    {"op":"preview","mode":"static","address":"192.0.2.0/24","gateway":"192.0.2.1","dns":["192.0.2.53"]}):
            with self.assertRaises(net.NetworkError):
                net.desired_request(req)
        with self.assertRaises(net.NetworkError):
            net.render_yaml(DHCP.replace(b"dhcp4: true", b"dhcp4: true\n      dhcp4: false"), "ens34", STATIC)
        with self.assertRaises(net.NetworkError):
            net.render_yaml(DHCP.replace(b"optional: true", b"optional: true\n      match: {macaddress: aa:bb:cc:dd:ee:ff}", 1), "ens34", STATIC)

    def test_runtime_gate_and_physical_guard(self):
        p = self.manager.plan(STATIC)
        self.assertFalse(p["public"]["supported_apply"])
        self.approve_fixture()
        p = self.manager.plan(STATIC)
        self.assertTrue(p["public"]["supported_apply"])
        with self.assertRaises(net.NetworkError):
            self.manager.apply_local(p, "RESERVED 192.0.2.10/24", physical=False)
        with self.assertRaises(net.NetworkError):
            self.manager.apply_local(p, "", physical=True)
        self.assertEqual(self.path.read_bytes(), DHCP)

    def test_gated_local_trial_and_independent_timer(self):
        self.approve_fixture()
        p = self.manager.plan(STATIC)
        self.manager.apply_local(p, "RESERVED 192.0.2.10/24", physical=True)
        self.assertFalse(self.manager.marker.exists())
        self.assertEqual(net.simple_interface(net.parse_yaml(self.path.read_bytes()), "ens34"), STATIC)
        self.assertIn((net.NETPLAN,"try","--timeout","120"), self.calls)
        self.assertTrue(any(c[0] == net.SYSTEMD_RUN for c in self.calls))
        self.assertNotIn((net.NETPLAN,"apply"), self.calls)

    def test_failed_or_wrong_address_rolls_back_original(self):
        self.approve_fixture()
        for failure in ("trial", "wrong-address"):
            self.failure = failure
            p = self.manager.plan(STATIC)
            with self.assertRaisesRegex(net.NetworkError, "previous settings restored"):
                self.manager.apply_local(p, "RESERVED 192.0.2.10/24", physical=True)
            self.assertEqual(self.path.read_bytes(), DHCP)
            self.assertFalse(self.manager.marker.exists())
            self.assertIn((net.NETPLAN,"apply"), self.calls)

    def test_timer_failure_no_network_change(self):
        self.approve_fixture()
        self.failure = "timer"
        p = self.manager.plan(STATIC)
        with self.assertRaisesRegex(net.NetworkError, "rollback timer"):
            self.manager.apply_local(p, "RESERVED 192.0.2.10/24", physical=True)
        self.assertEqual(self.path.read_bytes(), DHCP)
        self.assertFalse(self.manager.marker.exists())
        self.assertNotIn((net.NETPLAN,"try","--timeout","120"), self.calls)

LEGACY = VM_DHCP.replace(b"      optional: true\n      nameservers:\n        search: [example.net]", b"      optional: true\n      dhcp4-overrides: {use-dns: false}\n      dhcp6-overrides: {use-dns: false}\n      nameservers:\n        addresses: [192.0.2.53, 192.0.2.54]\n        search: [example.net]", 1)


class RemoteNetworkTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.base=pathlib.Path(self.temp.name)
        self.path=self.base/"00-installer-config.yaml"
        self.path.write_bytes(LEGACY); self.path.chmod(0o600)
        self.web_enable=self.base/"approved.json"
        self.clock=100.0
        self.calls=[]
        self.failure=None
        self.manager=FixtureManager(self.base,owner=os.geteuid(),web_enable=self.web_enable,
            now=lambda:self.clock,runner=self.run_command,connectivity=lambda *_: True)

    def tearDown(self):
        self.temp.cleanup()

    def approve(self,origin="https://192.0.2.20:8443"):
        self.web_enable.write_text(json.dumps({"schema":1,"origin":origin,"out_of_band_verified":True}))
        self.web_enable.chmod(0o600)

    def run_command(self,argv,**kwargs):
        self.calls.append(argv)
        if argv==(net.NETPLAN,"get"): return 0,self.path.read_text()
        if argv[:2]==(net.NETPLAN,"generate"): return 0,""
        if argv==(net.NETPLAN,"apply"): return (1 if self.failure=="apply" and self.path.read_bytes()!=LEGACY else 0),""
        if argv[:2]==(net.SYSTEMCTL,"is-enabled"): return 0,""
        if argv[:2]==(net.SYSTEMCTL,"stop"): return 0,""
        if argv[:2]==(net.SYSTEMD_RUN,"--unit=xcache-network-rollback"):
            return (1 if self.failure=="timer" else 0),""
        if argv[:2]==(net.SYSTEMD_RUN,"--unit=xcache-network-web-trial"):
            return (1 if self.failure=="worker" else 0),""
        chosen=net.simple_interface(net.parse_yaml(self.path.read_bytes()),"ens34")
        if argv==(net.IP,"-j","-4","route","show","default"):
            return 0,json.dumps([{"dst":"default","dev":"ens34","gateway":chosen["gateway"] or "192.0.2.1","metric":100}])
        if argv==(net.IP,"-j","-4","addr","show","dev","ens34"):
            address=chosen["address"] or "192.0.2.10/24"
            ip,prefix=address.split("/")
            return 0,json.dumps([{"ifname":"ens34","addr_info":[{"family":"inet","scope":"global","local":ip,"prefixlen":int(prefix)}]}])
        if argv==(net.IP,"-j","link","show","dev","ens34"):
            return 0,json.dumps([{"ifname":"ens34","link_type":"ether","address":VM_MAC}])
        if argv==(net.RESOLVE,"dns","ens34"):
            return 0,"Link 2 (ens34): "+ " ".join(chosen["dns"])+"\n"
        raise AssertionError(argv)

    def queue(self):
        self.approve()
        preview=self.manager.plan(NEW)["public"]
        self.assertTrue(preview["web_apply"])
        return self.manager.begin_remote(NEW,"admin",preview["fingerprint"],"APPLY")

    def test_existing_legacy_dns_overrides_preserved_and_preview_only_without_review(self):
        status=self.manager.plan()["public"]
        self.assertEqual(status["configured"]["dns"],["192.0.2.53","192.0.2.54"])
        p=self.manager.plan(NEW)
        self.assertFalse(p["public"]["web_apply"])
        self.assertIn(VM_BINDING,p["candidate"])
        chosen=net.parse_yaml(p["candidate"])["network"]["ethernets"]["ens34"]
        self.assertEqual(chosen["dhcp4-overrides"],{"use-dns":False})
        self.assertEqual(chosen["dhcp6-overrides"],{"use-dns":False})
        self.assertTrue(chosen["dhcp6"])
        self.assertEqual(self.path.read_bytes(),LEGACY)

    def test_web_trial_arms_timer_before_write_and_confirm_only_new_origin(self):
        start=self.queue()
        self.assertEqual(start["state"],"queued")
        self.assertEqual(self.path.read_bytes(),LEGACY)
        self.assertNotIn((net.NETPLAN,"apply"),self.calls)
        self.assertTrue(self.manager.marker.exists())
        self.assertLess(next(i for i,c in enumerate(self.calls) if c[:2]==(net.SYSTEMD_RUN,"--unit=xcache-network-rollback")),
                        next(i for i,c in enumerate(self.calls) if c[:2]==(net.SYSTEMD_RUN,"--unit=xcache-network-web-trial")))
        self.assertNotIn("token",self.manager.remote_status("admin",start["origin"]))
        self.manager.apply_remote()
        self.assertEqual(net.simple_interface(net.parse_yaml(self.path.read_bytes()),"ens34"),NEW)
        self.assertNotIn("token",self.manager.remote_status("admin","https://192.0.2.10:8443"))
        status=self.manager.remote_status("admin",start["origin"])
        self.assertEqual(status["state"],"awaiting_confirmation")
        with self.assertRaises(net.NetworkError):
            self.manager.confirm_remote("other",start["origin"],status["token"],"KEEP")
        with self.assertRaises(net.NetworkError):
            self.manager.confirm_remote("admin","https://192.0.2.10:8443",status["token"],"KEEP")
        self.assertEqual(self.manager.confirm_remote("admin",start["origin"],status["token"],"KEEP"),{"state":"confirmed"})
        self.assertFalse(self.manager.marker.exists())
        self.assertEqual(self.manager.remote_status("admin",start["origin"]),{"state":"none"})
        with self.assertRaises(net.NetworkError):
            self.manager.confirm_remote("admin",start["origin"],status["token"],"KEEP")

    def test_expired_trial_and_reboot_recovery_restore_exact_legacy_bytes(self):
        for boot in (False,True):
            self.clock=100.0
            start=self.queue()
            self.manager.apply_remote()
            status=self.manager.remote_status("admin",start["origin"])
            self.clock+=net.WEB_TIMEOUT
            with self.assertRaises(net.NetworkError):
                self.manager.confirm_remote("admin",start["origin"],status["token"],"KEEP")
            self.manager.recover(boot=boot)
            self.assertEqual(self.path.read_bytes(),LEGACY)
            self.assertFalse(self.manager.marker.exists())

    def test_unavailable_timer_or_failed_apply_never_commits(self):
        self.failure="timer"
        self.approve()
        p=self.manager.plan(NEW)["public"]
        with self.assertRaisesRegex(net.NetworkError,"rollback timer"):
            self.manager.begin_remote(NEW,"admin",p["fingerprint"],"APPLY")
        self.assertEqual(self.path.read_bytes(),LEGACY)
        self.assertFalse(self.manager.marker.exists())
        self.failure="apply"
        self.queue()
        with self.assertRaisesRegex(net.NetworkError,"previous settings restored"):
            self.manager.apply_remote()
        self.assertEqual(self.path.read_bytes(),LEGACY)
        self.assertFalse(self.manager.marker.exists())

    def test_unapproved_or_stale_preview_cannot_start(self):
        self.approve("https://192.0.2.10:8443")
        p=self.manager.plan(NEW)["public"]
        self.assertFalse(p["web_apply"])
        with self.assertRaises(net.NetworkError):
            self.manager.begin_remote(NEW,"admin",p["fingerprint"],"APPLY")
        self.approve()
        p=self.manager.plan(NEW)["public"]
        self.path.write_bytes(LEGACY+b"# modified\n")
        with self.assertRaises(net.NetworkError):
            self.manager.begin_remote(NEW,"admin",p["fingerprint"],"APPLY")
        self.assertFalse(self.manager.marker.exists())

    def test_dhcp_custom_dns_preview_preserves_override_flags(self):
        self.approve("https://192.0.2.10:8443")
        desired={"mode":"dhcp","address":None,"gateway":None,"dns":["192.0.2.55"]}
        p=self.manager.plan(desired)
        self.assertTrue(p["public"]["web_apply"])
        obj=net.parse_yaml(p["candidate"])["network"]["ethernets"]["ens34"]
        self.assertEqual(obj["nameservers"]["addresses"],["192.0.2.55"])
        self.assertEqual(obj["dhcp4-overrides"],{"use-dns":False})
        self.assertEqual(obj["dhcp6-overrides"],{"use-dns":False})
        self.assertEqual(self.path.read_bytes(),LEGACY)


if __name__ == "__main__":
    unittest.main()
