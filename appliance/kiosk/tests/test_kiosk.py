import importlib.machinery
import importlib.util
import os
import pathlib
import select
import struct
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "xcache-kiosk"
loader = importlib.machinery.SourceFileLoader("xcache_kiosk", str(SCRIPT))
spec = importlib.util.spec_from_loader(loader.name, loader)
kiosk = importlib.util.module_from_spec(spec)
loader.exec_module(kiosk)


class KioskTests(unittest.TestCase):
    def test_resources_and_state_only(self):
        self.assertEqual(kiosk.memory("MemTotal: 1048576 kB\nMemAvailable: 524288 kB"),
                         ("0.5 / 1.0 GiB", 50))
        self.assertEqual(kiosk.memory("garbage"), ("Unavailable", None))
        self.assertEqual(kiosk.disk("other mount data"), ("Unavailable", None))
        self.assertEqual(kiosk.service_state("unapproved"), ("Unknown", 0))
        result = type("Result", (), {"stdout": "active\n"})()
        self.assertEqual(kiosk.service_state("xcache-lancache.service", lambda *a, **k: result),
                         ("Active", 2))
        result.stdout = "unexpected hostname or secret"
        self.assertEqual(kiosk.service_state("xcache-lancache.service", lambda *a, **k: result),
                         ("Unknown", 0))

    def test_main_refuses_non_kiosk_terminal(self):
        result = subprocess.run([sys.executable, str(SCRIPT)], input="", text=True,
                                capture_output=True)
        self.assertEqual(result.returncode, 2)

    def test_real_curses_read_only_handoff(self):
        import fcntl
        import termios
        master, slave = os.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
        # Call renderer only, not privileged entry check. No real service query.
        fixture = ("import runpy; m=runpy.run_path(" + repr(str(SCRIPT)) + ");"
                   "m['ui'].__globals__['snapshot']=lambda:{"
                   "'resources':[('Memory','1.0 / 2.0 GiB',50),('XCache objects volume','2.0 / 5.0 GiB',40)],"
                   "'services':[('Cache','Active',2)],'network':'BBR enabled'};"
                   "m['curses'].wrapper(m['ui'])")
        proc = subprocess.Popen([sys.executable, "-c", fixture], stdin=slave, stdout=slave,
                                stderr=slave, env={**os.environ, "TERM": "xterm-256color"},
                                start_new_session=True)
        os.close(slave)
        data = bytearray()
        sent = False
        deadline = time.monotonic() + 10
        try:
            while time.monotonic() < deadline:
                if select.select([master], [], [], .1)[0]:
                    try:
                        data.extend(os.read(master, 8192))
                    except OSError:
                        break
                if b"Linux login" in data and not sent:
                    # Other menu keys cannot access logs/actions/shell.
                    os.write(master, b"23456q7")
                    sent = True
                if proc.poll() is not None:
                    break
            proc.wait(timeout=2)
            self.assertEqual(proc.returncode, 0)
            for label in (b"XCACHE", b"READ-ONLY", b"RESOURCE MONITOR", b"SERVICE STATUS",
                          b"Linux login", b"username + password", b"XCache objects volume"):
                self.assertIn(label, data)
            # Neutral frame/header, teal status, blue Linux login; no
            # green branding flood and no privileged menu entries.
            for codepoint in (252, 245, 73, 75):
                self.assertIn(f"\x1b[38;5;{codepoint}m".encode(), data)
            self.assertNotIn(b"/mnt/lancache", data)
            self.assertNotIn(b"LanCache", data)
            self.assertNotIn(b"Restart", data)
            self.assertNotIn(b"password change", data)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            os.close(master)

    def test_installer_and_launcher_boundaries(self):
        text = (ROOT / "install.sh").read_text()
        self.assertIn("getty@tty1.service.d", text)
        self.assertNotIn("systemctl restart", text)
        self.assertNotIn("systemctl enable", text)
        self.assertNotIn("sshd", text.replace("SSH", ""))
        launcher = (ROOT / "launch").read_text()
        self.assertIn("--clear-groups", launcher)
        self.assertIn("--bounding-set=-all", launcher)
        self.assertIn("--no-new-privs", launcher)
        self.assertIn("/usr/local/sbin/xcache-console --kiosk", launcher)
        self.assertIn("exec /sbin/agetty --noclear --login-program /bin/login", launcher)
        self.assertNotIn("--autologin", launcher)
        unit = (ROOT / "tty1.conf").read_text()
        self.assertEqual(unit.count("ExecStart="), 2)
        self.assertNotIn("User=root", unit)

    def test_mocked_install_and_rollback_preserve_no_live_restart(self):
        # Exercise the actual install script with fixture paths/commands.
        # No writes to /etc, no account creation, and no systemd invocation.
        with tempfile.TemporaryDirectory() as tmp:
            base = pathlib.Path(tmp)
            bindir = base / "bin"
            bindir.mkdir()
            source = base / "source"
            source.mkdir()
            for name in ("launch", "xcache-kiosk", "tty1.conf"):
                (source / name).write_bytes((ROOT / name).read_bytes())
            dest = base / "kiosk"
            drop = base / "dropin"
            console = base / "xcache-console"
            console.write_text("#!/bin/sh\n# XCache kiosk entry point\n")
            console.chmod(0o755)
            log = base / "systemctl.log"
            def mock(name, code):
                path = bindir / name
                path.write_text("#!/bin/bash\nset -e\n" + code + "\n")
                path.chmod(0o755)
            mock("id", 'case "$1" in -u) echo 0;; -G) echo 777;; -gn) echo xcache-kiosk;; *) exit 1;; esac')
            mock("getent", '[[ $1 == passwd ]] && echo "xcache-kiosk:x:777:777::/nonexistent:/usr/sbin/nologin"')
            mock("passwd", 'echo "xcache-kiosk L"')
            mock("stat", 'if [[ $1 == -c && $2 == %u ]]; then echo 0; else exec /usr/bin/stat "$@"; fi')
            mock("install", 'args=(); while (( $# )); do case "$1" in -o|-g) shift 2;; *) args+=("$1"); shift;; esac; done; exec /usr/bin/install "${args[@]}"')
            mock("systemctl", 'echo "$*" >> ' + str(log) + '\ncase "$*" in *FragmentPath*) echo /usr/lib/systemd/system/getty@.service;; *DropInPaths*) :;; daemon-reload) :;; *) exit 9;; esac')
            mock("useradd", 'exit 9')
            fixture = (ROOT / "install.sh").read_text().replace("/usr/local/lib/xcache-kiosk", str(dest)).replace(
                "/etc/systemd/system/getty@tty1.service.d", str(drop)).replace("/usr/local/sbin/xcache-console", str(console)).replace(
                "-c /dev/tty1", "-c /dev/null").replace("-x /sbin/agetty", "-x /usr/bin/true")
            script = source / "install.sh"
            script.write_text(fixture)
            env = {**os.environ, "PATH": str(bindir)+":"+os.environ["PATH"]}
            result = subprocess.run(["bash", str(script), "--install"], env=env,
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
            self.assertTrue((drop/"90-xcache-kiosk.conf").exists())
            result = subprocess.run(["bash", str(script), "--uninstall"], env=env,
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
            self.assertFalse((drop/"90-xcache-kiosk.conf").exists())
            self.assertEqual(log.read_text().splitlines(), [
                "show getty@tty1.service -p FragmentPath --value",
                "show getty@tty1.service -p DropInPaths --value",
                "daemon-reload", "daemon-reload"])


if __name__ == "__main__":
    unittest.main()
