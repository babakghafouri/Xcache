import importlib.machinery
import importlib.util
import pathlib
import tempfile
import unittest
import os
import shutil
import subprocess

ROOT = pathlib.Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("password", str(ROOT / "xcache-dashboard-password"))
spec = importlib.util.spec_from_loader(loader.name, loader)
pw = importlib.util.module_from_spec(spec)
loader.exec_module(pw)

# Synthetic test fixtures only; no real credentials.
OLD = "old-fixture-Password_123"
NEW = "new-fixture-Password_456!"
RAW = (f"# sample\r\nDASHBOARD_USER=admin\r\nDASHBOARD_PASSWORD={OLD}\r\n"
       "CLICKHOUSE_PASSWORD=fixture-unrelated-preserve\r\n").encode()


class RotationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.temp.name)
        self.env = self.base / ".env"
        self.env.write_bytes(RAW)
        self.env.chmod(0o600)
        self.generated = self.base / "limits.json"
        self.active = OLD
        self.calls = []
        self.failure = None
        self.up_count = 0
        self.rot = pw.Rotator(self.base, self.generated, owner=os.geteuid(),
                              runner=self.run_command, verify_paths=False)

    def tearDown(self):
        self.temp.cleanup()

    def run_command(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        if argv[1:3] == ("inspect", "-f"):
            if "Config.Labels" in argv[3]:
                if self.failure == "labels":
                    return 0, b"other-project"
                return 0, (f"{self.base}|{self.base}/docker-compose.yml,{self.generated},"
                           f"{self.base}/docker-compose.operations.yml|lancache-analytics|frontend").encode()
            if "NetworkSettings.Ports" in argv[3]:
                return 0, b'[{"HostIp":"127.0.0.1","HostPort":"8088"}]'
            return 0, b"true healthy"
        if argv[1:3] == ("exec", "-i"):
            return (0 if kwargs["data"].strip().decode() == self.active else 3), b""
        if "config" in argv:
            return 0, b""
        if "up" in argv:
            self.up_count += 1
            if self.failure == "update" and self.up_count == 1 or self.failure == "both":
                return 1, b""
            self.active = next(line.partition("=")[2] for line in
                               self.env.read_text().splitlines() if line.startswith("DASHBOARD_PASSWORD="))
            return 0, b""
        raise AssertionError(argv)

    def change(self, current=OLD, new=NEW):
        return self.rot.rotate({"current_password": current, "new_password": new})

    def test_atomic_frontend_only_success(self):
        self.change()
        self.assertEqual(self.env.read_bytes(), RAW.replace(OLD.encode(), NEW.encode()))
        self.assertEqual(self.env.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.active, NEW)
        self.assertFalse(self.rot.rollback.exists())
        commands = [args for args, _ in self.calls if "up" in args]
        self.assertEqual(len(commands), 1)
        self.assertEqual(commands[0][-1], "frontend")
        for flag in ("--no-deps", "--no-build", "--force-recreate", "--wait", "--pull"):
            self.assertIn(flag, commands[0])
        for argv, kw in self.calls:
            self.assertNotIn(OLD, " ".join(argv))
            self.assertNotIn(NEW, " ".join(argv))
            if kw.get("data"):
                self.assertEqual(argv[1:3], ("exec", "-i"))
        self.assertEqual(self.up_count, 1)

    def test_failed_rotation_restores_previous_credential(self):
        self.failure = "update"
        with self.assertRaisesRegex(pw.RotationError, "previous password restored"):
            self.change()
        self.assertEqual(self.env.read_bytes(), RAW)
        self.assertEqual(self.active, OLD)
        self.assertFalse(self.rot.rollback.exists())
        self.assertEqual(self.up_count, 2)

    def test_failed_rollback_retains_root_only_recovery_marker(self):
        self.failure = "both"
        with self.assertRaisesRegex(pw.RotationError, "local recovery"):
            self.change()
        self.assertEqual(self.rot.rollback.read_bytes(), RAW)
        self.assertEqual(self.rot.rollback.stat().st_mode & 0o777, 0o600)
        with self.assertRaisesRegex(pw.RotationError, "prior rotation"):
            self.change()

    def test_invalid_wrong_or_duplicate_input_no_command(self):
        for current, new in (("bad-current-password-fixture", NEW), (OLD, OLD),
                             (OLD, "short"), (OLD, "new-$untrusted-fixture")):
            with self.assertRaises(pw.RotationError):
                self.change(current, new)
        self.env.write_bytes(RAW + b"DASHBOARD_PASSWORD=duplicate-fixture-value\n")
        with self.assertRaises(pw.RotationError):
            self.change()
        self.assertEqual(self.calls, [])
        self.assertFalse(self.rot.rollback.exists())

    def test_current_running_password_must_match(self):
        self.active = NEW
        with self.assertRaisesRegex(pw.RotationError, "authentication differs"):
            self.change()
        self.assertEqual(self.env.read_bytes(), RAW)
        self.assertEqual(self.up_count, 0)

    def test_legacy_rotation_requires_explicit_profile_and_exact_overlay(self):
        def runner(argv, **kwargs):
            if argv[1:3] == ("inspect", "-f") and "Config.Labels" in argv[3]:
                return 0, (f"{self.base}|{self.base}/docker-compose.yml,{self.base}/docker-compose.override.yml,"
                           f"{self.base}/docker-compose.operations.yml|lancache-analytics|frontend").encode()
            return self.run_command(argv, **kwargs)
        self.rot = pw.Rotator(self.base, self.generated, owner=os.geteuid(),
                              runner=runner, verify_paths=False, legacy_profile=False)
        with self.assertRaises(pw.RotationError):
            self.change()
        self.assertEqual(self.env.read_bytes(), RAW)
        self.rot = pw.Rotator(self.base, self.generated, owner=os.geteuid(),
                              runner=runner, verify_paths=False, legacy_profile=True)
        self.change()
        command = next(args for args, _ in self.calls if "up" in args)
        self.assertIn(str(self.base/"docker-compose.override.yml"), command)
        self.assertIn(str(self.base/"docker-compose.operations.yml"), command)
        self.assertNotIn(str(self.generated), command)
        self.assertEqual(command[-1], "frontend")

    def test_initial_setup_never_uses_legacy_profile(self):
        raw=b"DASHBOARD_USER=admin\nDASHBOARD_PASSWORD=xcache\nDASHBOARD_SETUP_REQUIRED=1\nDASHBOARD_BIND=127.0.0.1\n"
        self.env.write_bytes(raw)
        self.active="xcache"
        self.rot = pw.Rotator(self.base, self.generated, owner=os.geteuid(),
                              runner=self.run_command, verify_paths=False, legacy_profile=True)
        with self.assertRaisesRegex(pw.RotationError,"not a legacy profile"):
            self.rot.rotate({"current_password":"xcache","new_password":NEW},initial_setup=True)
        self.assertEqual(self.env.read_bytes(),raw)
        self.assertEqual(self.up_count,0)
        self.assertFalse(self.rot.rollback.exists())

    def test_unrecognized_compose_does_not_change_env(self):
        self.failure = "labels"
        with self.assertRaisesRegex(pw.RotationError, "Unsupported running"):
            self.change()
        self.assertEqual(self.env.read_bytes(), RAW)
        self.assertEqual(self.up_count, 0)

    @unittest.skipUnless(shutil.which("htpasswd"), "apache2-utils not available")
    def test_actual_htpasswd_stdin_verify_and_rejection(self):
        path = self.base / "htpasswd"
        def run(args, password):
            return subprocess.run(["htpasswd", *args, str(path), "admin"],
                                  input=(password+"\n").encode(),
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
        self.assertEqual(run(["-icB"], NEW), 0)
        self.assertEqual(run(["-iv"], NEW), 0)
        self.assertEqual(run(["-iv"], OLD), 3)

    def test_no_symlink_or_group_readable_env(self):
        self.env.chmod(0o640)
        with self.assertRaises(pw.RotationError):
            self.change()
        self.env.unlink()
        self.env.symlink_to(self.base / "some-other-file")
        with self.assertRaises(OSError):
            self.change()
        self.assertEqual(self.calls, [])

    def test_initial_setup_is_explicit_and_two_phase(self):
        raw=b"DASHBOARD_USER=admin\nDASHBOARD_PASSWORD=xcache\nDASHBOARD_SETUP_REQUIRED=1\nDASHBOARD_BIND=127.0.0.1\nUNRELATED=keep\n"
        self.env.write_bytes(raw)
        self.active="xcache"
        with self.assertRaises(pw.RotationError):
            self.change("xcache",NEW)
        self.rot.initial_ready()
        self.rot.rotate({"current_password":"xcache","new_password":NEW},initial_setup=True)
        self.assertEqual(self.env.read_bytes(),raw.replace(b"xcache",NEW.encode()).replace(b"REQUIRED=1",b"REQUIRED=0"))
        self.assertEqual(self.up_count,2)
        self.assertFalse(self.rot.rollback.exists())
        with self.assertRaises(pw.RotationError):
            self.rot.rotate({"current_password":"xcache","new_password":NEW},initial_setup=True)

    def test_initial_candidate_failure_restores_locked_state(self):
        raw=b"DASHBOARD_USER=admin\nDASHBOARD_PASSWORD=xcache\nDASHBOARD_SETUP_REQUIRED=1\nDASHBOARD_BIND=127.0.0.1\n"
        self.env.write_bytes(raw);self.active="xcache";self.failure="update"
        with self.assertRaisesRegex(pw.RotationError,"previous password restored"):
            self.rot.rotate({"current_password":"xcache","new_password":NEW},initial_setup=True)
        self.assertEqual(self.env.read_bytes(),raw)
        self.assertEqual(self.active,"xcache")
        self.assertFalse(self.rot.rollback.exists())

    def test_initial_setup_refuses_public_bind_and_unmarked_default(self):
        self.env.write_bytes(b"DASHBOARD_USER=admin\nDASHBOARD_PASSWORD=xcache\nDASHBOARD_SETUP_REQUIRED=1\nDASHBOARD_BIND=0.0.0.0\n")
        with self.assertRaises(pw.RotationError):
            self.rot.rotate({"current_password":"xcache","new_password":NEW},initial_setup=True)
        self.env.write_bytes(b"DASHBOARD_USER=admin\nDASHBOARD_PASSWORD=xcache\n")
        with self.assertRaises(pw.RotationError):
            self.rot.rotate({"current_password":"xcache","new_password":NEW},initial_setup=True)
        self.assertEqual(self.calls,[])


if __name__ == "__main__":
    unittest.main()
