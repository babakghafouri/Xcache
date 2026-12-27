import importlib.machinery
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

loader = importlib.machinery.SourceFileLoader("storage", str(Path(__file__).parents[1] / "xcache-storage"))
spec = importlib.util.spec_from_loader(loader.name, loader)
s = importlib.util.module_from_spec(spec)
loader.exec_module(s)
UUID = "12345678-1234-1234-1234-123456789abc"


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.item = {"name":"sdb","path":"/dev/sdb","type":"disk","size":4*s.GIB,
                     "fstype":"xfs","uuid":UUID,"mountpoints":[s.MOUNT],
                     "ro":False,"rm":False,"maj:min":"8:16"}
        self.root = {"source":"/dev/sda1","fstype":"ext4","maj:min":"8:1","options":"rw"}
        self.mount = {"source":"/dev/sdb","fstype":"xfs","maj:min":"8:16","options":"rw"}
        self.rows = [self.item]
        self.calls = []
        self.bytes = 2*s.GIB
        self.conf = {"mount":s.MOUNT, "uuid":UUID}

    def fake_run(self, argv, timeout=15):
        self.calls.append(argv)
        if argv[0].endswith("lsblk"):
            return json.dumps({"blockdevices":self.rows})
        if argv[0].endswith("findmnt"):
            return json.dumps({"filesystems":[self.mount if argv[3] == s.MOUNT else self.root]})
        if argv[0].endswith("blkid"):
            return UUID
        if argv[0].endswith("blockdev"):
            return str(self.item["size"])
        if argv == s.RESTART:
            self.bytes = 4*s.GIB
            return ""
        if argv[1] == "is-active":
            return "active"
        self.fail(f"Unexpected command {argv}")

    def preview(self):
        return s.plan(runner=self.fake_run, configuration=lambda:self.conf,
            number=lambda path:"8:16", capacity=lambda path:self.bytes,
            device_stat=lambda p:SimpleNamespace(st_dev=1 if p=="/" else 2))

    def test_expanded_device_verified_and_only_fixed_restart(self):
        preview = self.preview()
        self.assertTrue(preview["can_grow"])
        result = s.apply(preview, "GROW "+UUID, euid=0, planner=self.preview, runner=self.fake_run)
        self.assertEqual(result["filesystem"], 4*s.GIB)
        self.assertEqual(self.calls.count(s.RESTART),1)

    def test_cancel_nonroot_and_stale_preview(self):
        preview = self.preview()
        for answer, euid in (("WRONG", 0), ("GROW "+UUID,1000)):
            with self.assertRaises(ValueError):
                s.apply(preview, answer, euid=euid, planner=self.preview, runner=self.fake_run)
        self.item["size"] += s.GIB
        with self.assertRaises(ValueError):
            s.apply(preview, "GROW "+UUID, euid=0, planner=self.preview, runner=self.fake_run)
        self.assertNotIn(s.RESTART,self.calls)

    def test_bad_mount_and_uuid_rejected(self):
        for mutation in ({"fstype":"ext4"}, {"maj:min":"8:1"}, {"options":"ro"}):
            original = self.mount.copy()
            self.mount.update(mutation)
            with self.assertRaises(ValueError):
                self.preview()
            self.mount = original
        self.item["uuid"]="different"
        with self.assertRaises(ValueError):
            self.preview()

    def test_occupied_or_partitioned_disks_rejected(self):
        for mutation in ({"mountpoints":[s.MOUNT,"/other"]}, {"type":"part"},
                         {"rm":True}, {"children":[{"type":"part"}]}):
            original = self.item.copy()
            self.item.update(mutation)
            with self.assertRaises(ValueError):
                self.preview()
            self.item.clear()
            self.item.update(original)

    def test_new_independent_disk_not_counted(self):
        self.rows.append({"name":"sdc","path":"/dev/sdc","type":"disk",
                          "size":4*s.GIB,"maj:min":"8:32","uuid":None})
        self.assertEqual(self.preview()["device"],"/dev/sdb")
        self.rows[-1]["uuid"] = UUID
        with self.assertRaises(ValueError):
            self.preview()

    def migration_fixture(self, **overrides):
        target = {"path":"/dev/sdc", "type":"disk", "size":2*1024*s.GIB,
                  "maj:min":"8:32", "mountpoints":[None], "fstype":None,
                  "uuid":None, "ro":False, "rm":False}
        target.update(overrides)
        self.rows.append(target)
        identity = "/dev/disk/by-id/scsi-fixture"
        def runner(argv, timeout=15):
            if argv[0].endswith("blockdev") and argv[-1] == "/dev/sdc":
                return str(target["size"])
            return self.fake_run(argv, timeout)
        source = self.preview()
        return (source, runner, lambda path:"8:32" if path in ("/dev/sdc", identity) else "8:16",
                lambda path:identity)

    def test_independent_lvm_preview_only_with_capacity_and_identity(self):
        source, runner, number, identity = self.migration_fixture()
        rows=s.migration_previews(source,runner=runner,number=number,identity=identity,
                                   has_holders=lambda dev:False,probe=lambda path:True,
                                   used=lambda:40*s.GIB)
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["status"],"preview only")
        self.assertEqual(rows[0]["identity"],"/dev/disk/by-id/scsi-fixture")
        self.assertGreater(rows[0]["reserve"],50*s.GIB)
        self.assertNotIn(s.RESTART,self.calls)

    def test_independent_lvm_rejects_probes_holders_identity_or_capacity(self):
        source, runner, number, identity = self.migration_fixture()
        for options in ({"has_holders":lambda dev:True}, {"probe":lambda path:False},
                        {"identity":lambda path:None}, {"used":lambda:2040*s.GIB},
                        {"number":lambda path:"8:1"}):
            kwargs=dict(runner=runner,number=number,identity=identity,has_holders=lambda dev:False,
                        probe=lambda path:True,used=lambda:40*s.GIB)
            kwargs.update(options)
            self.assertEqual(s.migration_previews(source,**kwargs)[0]["status"],"blocked")
        self.assertNotIn(s.RESTART,self.calls)

    def test_independent_lvm_rejects_occupied_signed_and_partitioned(self):
        source, runner, number, identity = self.migration_fixture()
        target=self.rows[-1]
        for options in ({"fstype":"xfs"}, {"uuid":UUID}, {"mountpoints":["/"]},
                        {"children":[{"type":"part"}]}, {"ro":True}, {"rm":True}):
            original=target.copy()
            target.update(options)
            rows=s.migration_previews(source,runner=runner,number=number,identity=identity,
                                       has_holders=lambda dev:False,probe=lambda path:True,
                                       used=lambda:40*s.GIB)
            self.assertEqual(rows[0]["status"],"blocked")
            target.clear()
            target.update(original)

    def test_no_growth_no_restart(self):
        self.bytes = self.item["size"] - 16*1024**2
        preview = self.preview()
        self.assertFalse(preview["can_grow"])
        with self.assertRaises(ValueError):
            s.apply(preview,"GROW "+UUID,euid=0, planner=self.preview,runner=self.fake_run)
        self.assertNotIn(s.RESTART,self.calls)


if __name__ == "__main__":
    unittest.main()
