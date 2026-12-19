import importlib.util
from pathlib import Path
import unittest

MODULE_PATH = Path(__file__).resolve().parents[1] / "xcache-disk-inventory.py"
SPEC = importlib.util.spec_from_file_location("xcache_disk_inventory", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(MODULE)

collect_system_paths = MODULE.collect_system_paths
device_ancestors = MODULE.device_ancestors
norm_mounts = MODULE.norm_mounts


class DiskInventoryTests(unittest.TestCase):
    def test_only_system_mount_targets_are_protected(self):
        mounts = [
            {"source": "/dev/mapper/vg-root", "target": "/", "fstype": "ext4"},
            {"source": "/dev/sda2", "target": "/boot", "fstype": "ext4"},
            {"source": "/dev/sdb", "target": "/mnt/cache", "fstype": "xfs"},
        ]
        self.assertEqual(
            collect_system_paths(mounts),
            {"/dev/mapper/vg-root", "/dev/sda2"},
        )

    def test_system_partition_protects_parent_disk(self):
        tree = [{
            "name": "sda", "path": "/dev/sda", "type": "disk",
            "children": [{
                "name": "sda2", "path": "/dev/sda2", "type": "part",
                "children": [],
            }],
        }, {
            "name": "sdb", "path": "/dev/sdb", "type": "disk",
            "children": [],
        }]
        protected = device_ancestors(tree, {"/dev/sda2"})
        self.assertIn("/dev/sda", protected)
        self.assertIn("/dev/sda2", protected)
        self.assertNotIn("/dev/sdb", protected)

    def test_mount_normalization(self):
        self.assertEqual(norm_mounts(None), [])
        self.assertEqual(norm_mounts("/mnt/cache"), ["/mnt/cache"])
        self.assertEqual(norm_mounts(["/mnt/a", None, "/mnt/b"]), ["/mnt/a", "/mnt/b"])


if __name__ == "__main__":
    unittest.main()
