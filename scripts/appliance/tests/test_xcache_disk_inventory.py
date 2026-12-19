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
collect_by_id_links = MODULE.collect_by_id_links
collect_uuid_collisions = MODULE.collect_uuid_collisions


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

    def test_stable_by_id_aliases_are_grouped_by_target(self):
        aliases = collect_by_id_links([
            ("/dev/disk/by-id/wwn-a", "/dev/sdb"),
            ("/dev/disk/by-id/serial-b", "/dev/sdb"),
            ("/dev/disk/by-id/wwn-c", "/dev/sdc"),
        ])
        self.assertEqual(
            aliases["/dev/sdb"],
            ["/dev/disk/by-id/serial-b", "/dev/disk/by-id/wwn-a"],
        )
        self.assertEqual(aliases["/dev/sdc"], ["/dev/disk/by-id/wwn-c"])

    def test_duplicate_uuids_are_reported(self):
        nodes = [{
            "name": "sda", "children": [
                {"path": "/dev/sda1", "uuid": "duplicate"},
            ],
        }, {
            "name": "sdb", "children": [
                {"path": "/dev/sdb1", "uuid": "duplicate"},
            ],
        }]
        self.assertEqual(
            collect_uuid_collisions(nodes),
            {"duplicate": ["/dev/sda1", "/dev/sdb1"]},
        )


if __name__ == "__main__":
    unittest.main()
