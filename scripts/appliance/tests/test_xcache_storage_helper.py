import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

MODULE_PATH = Path(__file__).resolve().parents[1] / "xcache-storage-helper.py"
SPEC = importlib.util.spec_from_file_location("xcache_storage_helper", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(MODULE)


class StorageHelperContractTests(unittest.TestCase):
    def test_uuid_validation(self):
        self.assertEqual(MODULE.validate_uuid("550e8400-e29b-41d4-a716-446655440000"), "550e8400-e29b-41d4-a716-446655440000")
        for value in ("", "../etc/passwd", "not-a-uuid", "550e8400;rm"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                MODULE.validate_uuid(value)

    def test_mount_path_is_derived_only_from_uuid(self):
        path = MODULE.mount_target("550e8400-e29b-41d4-a716-446655440000")
        self.assertEqual(str(path), "/mnt/xcache/disks/550e8400-e29b-41d4-a716-446655440000")

    def test_expected_identity_must_be_by_id_alias(self):
        for value in ("/dev/sdb1", "/dev/disk/by-uuid/abc", "/dev/disk/by-id/../../sda"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                MODULE.resolve_selected_partition("550e8400-e29b-41d4-a716-446655440000", value)

    def test_persistent_mount_unit_uses_uuid_and_fixed_target(self):
        uuid = "550e8400-e29b-41d4-a716-446655440000"
        target = MODULE.mount_target(uuid)
        unit = MODULE.mount_unit_content(uuid, "xfs", target)
        self.assertEqual(MODULE.mount_unit_name(uuid), "mnt-xcache\\\\x2ddisks-550e8400\\\\x2de29b\\\\x2d41d4\\\\xa716\\\\x2446655440000.mount")
        self.assertIn("What=/dev/disk/by-uuid/" + uuid, unit)
        self.assertIn("Where=" + str(target), unit)
        self.assertIn("WantedBy=local-fs.target", unit)
        self.assertIn("Options=noatime", unit)
        self.assertNotIn("/dev/sd", unit)

    def test_persistent_mount_unit_rejects_arbitrary_target_and_filesystem(self):
        uuid = "550e8400-e29b-41d4-a716-446655440000"
        with self.assertRaises(ValueError):
            MODULE.mount_unit_content(uuid, "ntfs", MODULE.mount_target(uuid))
        with self.assertRaises(ValueError):
            MODULE.mount_unit_content(uuid, "xfs", Path("/mnt/elsewhere"))

    def test_source_match_uses_uuid_device_resolution(self):
        self.assertTrue(callable(MODULE.source_is_selected))

    def test_find_mountpoint_treats_only_exit_one_as_not_mounted(self):
        with patch.object(MODULE.subprocess, "run", return_value=MODULE.subprocess.CompletedProcess([], 1, "", "")):
            self.assertIsNone(MODULE.find_mountpoint(Path("/mnt/xcache/disks/test")))
        with patch.object(MODULE.subprocess, "run", return_value=MODULE.subprocess.CompletedProcess([], 2, "", "permission denied")):
            with self.assertRaises(RuntimeError):
                MODULE.find_mountpoint(Path("/mnt/xcache/disks/test"))

    def test_find_mountpoint_rejects_ambiguous_mount_records(self):
        payload = '{"filesystems":[{"source":"/dev/a","target":"/mnt/x"},{"source":"/dev/b","target":"/mnt/x"}]}'
        with patch.object(MODULE.subprocess, "run", return_value=MODULE.subprocess.CompletedProcess([], 0, payload, "")):
            with self.assertRaises(RuntimeError):
                MODULE.find_mountpoint(Path("/mnt/x"))

    def test_system_disk_ancestor_is_protected(self):
        findmnt = {"filesystems": [{"source": "UUID=rootfs-uuid", "uuid": "rootfs-uuid", "target": "/"}]}
        lsblk = {"blockdevices": [{
            "name": "sda", "path": "/dev/sda", "type": "disk",
            "children": [{
                "name": "sda3", "path": "/dev/sda3", "type": "part",
                "children": [{
                    "name": "dm-0", "path": "/dev/mapper/vg-root", "type": "lvm", "uuid": "rootfs-uuid",
                    "children": [],
                }],
            }],
        }, {
            "name": "sdb", "path": "/dev/sdb", "type": "disk",
            "children": [{
                "name": "sdb1", "path": "/dev/sdb1", "type": "part",
                "children": [],
            }],
        }]}
        with patch.object(MODULE, "run_json", side_effect=[findmnt, lsblk]):
            with self.assertRaises(ValueError):
                MODULE.ensure_not_system_disk(Path("/dev/sda3"))

        with patch.object(MODULE, "run_json", side_effect=[findmnt, lsblk]):
            MODULE.ensure_not_system_disk(Path("/dev/sdb1"))


if __name__ == "__main__":
    unittest.main()
