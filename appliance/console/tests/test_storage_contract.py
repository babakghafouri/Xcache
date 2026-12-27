import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import tempfile
from contextlib import nullcontext
import unittest
from unittest.mock import patch

loader = importlib.machinery.SourceFileLoader("storage_contract", str(Path(__file__).parents[1] / "xcache-storage"))
spec = importlib.util.spec_from_loader(loader.name, loader)
s = importlib.util.module_from_spec(spec)
loader.exec_module(s)
UUID = "12345678-1234-1234-1234-123456789abc"


class MemoryStore:
    def __init__(self):
        self.data = None
    def put(self, data):
        self.data = data.copy()
    def get(self):
        if self.data is None:
            raise ValueError("Preview missing or already used.")
        return self.data.copy()
    def consume(self):
        self.data = None


class StorageContractTests(unittest.TestCase):
    def setUp(self):
        self.source = {"device":"/dev/sdb","uuid":UUID,"maj:min":"8:16",
                       "device_bytes":4*s.GIB,"filesystem":2*s.GIB-4096,
                       "xfs_data_bytes":2*s.GIB,"can_grow":True}
        self.store = MemoryStore()
        self.now = 100
        self.growth = []

    def planner(self):
        return self.source.copy()

    def grow(self, current, confirm, *, planner):
        self.growth.append((current, confirm))
        self.source.update(filesystem=4*s.GIB-4096, xfs_data_bytes=4*s.GIB, can_grow=False)
        return self.source.copy()

    def dispatch(self, request, **overrides):
        kwargs = dict(euid=0, planner=self.planner, grow=self.grow, locker=nullcontext,
                      store=self.store, monotonic=lambda:self.now)
        kwargs.update(overrides)
        return s.json_dispatch(request, **kwargs)

    def test_preview_apply_and_token_is_one_use(self):
        preview=self.dispatch({"op":"preview","action":"grow"})["preview"]
        self.assertRegex(preview["token"],r"^[a-f0-9]{64}$")
        self.assertEqual(preview["confirmation"],"GROW "+UUID)
        self.assertEqual(preview["added_bytes"],2*s.GIB)
        request={"op":"apply","action":"grow","token":preview["token"],
                 "confirmation":preview["confirmation"]}
        result=self.dispatch(request)
        self.assertTrue(result["result"]["verified"])
        self.assertEqual(len(self.growth),1)
        with self.assertRaises(ValueError):
            self.dispatch(request)
        self.assertEqual(len(self.growth),1)

    def test_wrong_token_without_invalidation_and_wrong_confirmation_consumes(self):
        preview=self.dispatch({"op":"preview","action":"grow"})["preview"]
        with self.assertRaises(ValueError):
            self.dispatch({"op":"apply","action":"grow","token":"a"*64,"confirmation":preview["confirmation"]})
        self.assertIsNotNone(self.store.data)
        with self.assertRaises(ValueError):
            self.dispatch({"op":"apply","action":"grow","token":preview["token"],"confirmation":"wrong"})
        self.assertIsNone(self.store.data)
        self.assertEqual(self.growth,[])

    def test_preview_expiry_and_stale_identity_consume_without_mutation(self):
        for mission in ("expiry","stale"):
            preview=self.dispatch({"op":"preview","action":"grow"})["preview"]
            if mission == "expiry":
                self.now += s.PREVIEW_TTL+1
            else:
                self.source["maj:min"]="8:32"
            with self.assertRaises(ValueError):
                self.dispatch({"op":"apply","action":"grow","token":preview["token"],
                               "confirmation":preview["confirmation"]})
            self.assertIsNone(self.store.data)
        self.assertEqual(self.growth,[])

    def test_root_gate_unsupported_and_extra_parameters_rejected(self):
        for req in ({"op":"status","device":"/dev/sda"}, {"op":"preview","action":"add"},
                    {"op":"apply","action":"remove","token":"a"*64,"confirmation":"yes"},
                    {"op":"apply","action":"grow","token":"a"*64,"confirmation":"yes","device":"/dev/sda"},
                    {"op":"preview","action":"shrink"}, []):
            with self.assertRaises(ValueError):
                self.dispatch(req)
        with self.assertRaises(ValueError):
            self.dispatch({"op":"status"},euid=1000)
        self.assertEqual(self.growth,[])

    def test_no_growth_no_preview(self):
        self.source["can_grow"]=False
        with self.assertRaises(ValueError):
            self.dispatch({"op":"preview","action":"grow"})
        self.assertIsNone(self.store.data)

    def test_token_replaced_by_new_preview(self):
        first=self.dispatch({"op":"preview","action":"grow"})["preview"]
        second=self.dispatch({"op":"preview","action":"grow"})["preview"]
        self.assertNotEqual(first["token"],second["token"])
        with self.assertRaises(ValueError):
            self.dispatch({"op":"apply","action":"grow","token":first["token"],
                           "confirmation":first["confirmation"]})
        self.assertEqual(self.store.data["token"],second["token"])

    def test_bounded_request_rejects_duplicate_and_unexpected_types(self):
        for value in (b"",b" "*8193,b'{"op":"status","op":"preview"}',b'{"op":NaN}'):
            with self.assertRaises(ValueError):
                s.parse_request(value)
        self.assertEqual(s.parse_request(b'{"op":"status"}'),{"op":"status"})

    def test_status_uses_protected_roles_and_real_capacity(self):
        disks=[{"path":"/dev/sda","type":"disk","size":300*s.GIB,"maj:min":"8:0",
                "children":[{"type":"part","maj:min":"8:1","mountpoints":["/"]}]},
               {"path":"/dev/sdb","type":"disk","size":4*s.GIB,"maj:min":"8:16"},
               {"path":"/dev/sdc","type":"disk","size":4*s.GIB,"maj:min":"8:32"}]
        def runner(args):
            if args[0].endswith("lsblk"):
                return json.dumps({"blockdevices":disks})
            return json.dumps({"filesystems":[{"maj:min":"8:1","fstype":"ext4","source":"/dev/sda1"}]})
        status=s.json_status(runner=runner,planner=self.planner,usage=lambda:(123,456),
            candidates=lambda source:[{"device":"/dev/sdc","identity":"/dev/disk/by-id/scsi-fixture",
                                      "size":4*s.GIB,"used":123,"reserve":50*s.GIB,"status":"preview only"},
                                     {"device":"/dev/sdx","status":"blocked"}])
        self.assertEqual([x["role"] for x in status["disks"]],["system","cache","additional"])
        self.assertEqual(len(status["candidates"]),1)
        self.assertEqual(status["volume"]["used_bytes"],123)
        self.assertEqual(status["volume"]["available_bytes"],456)
        self.assertTrue(status["operations"]["grow"]["available"])
        for action in ("add","remove","shrink"):
            self.assertFalse(status["operations"][action]["supported"])
        self.assertNotIn(UUID,json.dumps(status))
        self.assertNotIn("/mnt/lancache",json.dumps(status))

    def test_status_failure_does_not_claim_available(self):
        def runner(args):
            return json.dumps({"blockdevices":[{"type":"disk","path":"/dev/sda","maj:min":"8:0","size":300*s.GIB,
                   "children":[{"type":"part","maj:min":"8:1","mountpoints":["/"]}]}]}) if args[0].endswith("lsblk") else json.dumps(
                {"filesystems":[{"maj:min":"8:1"}]})
        def fail():
            raise ValueError("No /mnt/lancache detected")
        status=s.json_status(runner=runner,planner=fail)
        self.assertIsNone(status["volume"]["device"])
        self.assertFalse(status["operations"]["grow"]["available"])
        self.assertNotIn("/mnt/lancache",json.dumps(status))

    @unittest.skipUnless(os.geteuid()==0,"isolated root runtime fixture only")
    def test_actual_lock_and_store_root_ownership(self):
        with tempfile.TemporaryDirectory() as dest, patch.object(s,"RUNTIME",Path(dest)/"state"):
            with s.storage_lock():
                with self.assertRaisesRegex(ValueError,"progress"):
                    with s.storage_lock():
                        pass
                store=s.PreviewStore()
                store.put({"test":1})
                self.assertEqual(store.get(),{"test":1})
                store.consume()
                with self.assertRaises(ValueError):
                    store.get()
            with s.storage_lock():
                self.assertEqual((s.RUNTIME/"operation.lock").stat().st_mode & 0o777,0o600)


if __name__=="__main__":
    unittest.main()
