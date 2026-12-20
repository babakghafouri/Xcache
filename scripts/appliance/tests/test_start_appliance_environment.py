from pathlib import Path
import subprocess
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "start-appliance.sh"


class ApplianceStartupEnvironmentTests(unittest.TestCase):
    def test_appliance_exports_are_separate_shell_commands(self):
        lines = SCRIPT.read_text(encoding="utf-8").splitlines()
        exports = [line.strip() for line in lines if line.lstrip().startswith("export XCACHE_")]
        self.assertEqual(
            exports,
            [
                'export XCACHE_BIND_ADDRESS="$LAN_IP"',
                'export XCACHE_STORAGE_SOCKET="/run/xcache-appliance/storage.sock"',
                'export XCACHE_STORAGE_GID="33"',
            ],
        )

    def test_appliance_environment_values_survive_shell_evaluation(self):
        lines = SCRIPT.read_text(encoding="utf-8").splitlines()
        exports = [line.strip() for line in lines if line.lstrip().startswith("export XCACHE_")]
        script = "\n".join(['LAN_IP="192.168.10.5"', *exports, 'printf "%s\\n" "$XCACHE_BIND_ADDRESS" "$XCACHE_STORAGE_SOCKET" "$XCACHE_STORAGE_GID"'])
        result = subprocess.run(["bash", "-c", script], check=True, capture_output=True, text=True)
        self.assertEqual(
            result.stdout.splitlines(),
            ["192.168.10.5", "/run/xcache-appliance/storage.sock", "33"],
        )


if __name__ == "__main__":
    unittest.main()
