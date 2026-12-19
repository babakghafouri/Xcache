import importlib.util
from pathlib import Path
import unittest

MODULE_PATH = Path(__file__).resolve().parents[1] / "xcache-storage-agent.py"
SPEC = importlib.util.spec_from_file_location("xcache_storage_agent", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(MODULE)


class StorageAgentContractTests(unittest.TestCase):
    def test_inventory_is_fixed_read_only_command(self):
        command = MODULE.command_for_request({"action": "inventory"})
        self.assertEqual(command[-1], "/usr/local/lib/xcache-appliance/xcache-disk-inventory.py")

    def test_mount_command_has_only_fixed_arguments(self):
        command = MODULE.command_for_request({
            "action": "mount",
            "uuid": "550e8400-e29b-41d4-a716-446655440000",
            "expectedId": "/dev/disk/by-id/wwn-test-part1",
        })
        self.assertIn("--action", command)
        self.assertIn("mount", command)
        self.assertNotIn("shell", command)

    def test_arbitrary_operation_is_rejected(self):
        with self.assertRaises(ValueError):
            MODULE.command_for_request({"action": "format", "device": "/dev/sda"})

    def test_missing_or_oversized_mount_identity_is_rejected(self):
        with self.assertRaises(ValueError):
            MODULE.command_for_request({"action": "mount", "uuid": "abc"})
        with self.assertRaises(ValueError):
            MODULE.command_for_request({"action": "unmount", "uuid": "x" * 65, "expectedId": "/dev/disk/by-id/x"})

    def test_peer_uid_is_explicitly_configured(self):
        self.assertEqual(MODULE.API_UID, 33)


if __name__ == "__main__":
    unittest.main()
