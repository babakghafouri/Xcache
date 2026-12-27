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
SCRIPT = ROOT / "xcache-console"
loader = importlib.machinery.SourceFileLoader("xcache_console", str(SCRIPT))
spec = importlib.util.spec_from_loader(loader.name, loader)
console = importlib.util.module_from_spec(spec)
loader.exec_module(console)


class ConsoleUnitTests(unittest.TestCase):
    def test_root_confirmation_and_allowlist(self):
        calls = []

        def run(argv, timeout):
            calls.append(argv)
            return 0, ""

        self.assertFalse(console.perform(0, "NO", euid=0, runner=run)[0])
        self.assertFalse(console.perform(0, "RESTART", euid=1000, runner=run)[0])
        self.assertFalse(console.perform(-1, "REBOOT", euid=0, runner=run)[0])
        self.assertFalse(console.perform(len(console.ACTIONS)-1, "RESTART", euid=0, runner=run)[0])
        self.assertEqual(calls, [])
        self.assertTrue(console.perform(0, "RESTART", euid=0, runner=run)[0])
        self.assertEqual(calls[0], (
            "/usr/bin/systemctl", "--no-block", "restart",
            "xcache-lancache.service", "xcache-analytics.service"))
        self.assertTrue(console.perform(len(console.ACTIONS)-1, "REBOOT", euid=0, runner=run)[0])
        self.assertEqual(calls[1], ("/usr/bin/systemctl", "--no-block", "reboot"))
        self.assertTrue(console.perform(4, "RESTART", euid=0, runner=run)[0])
        self.assertEqual(calls[2], ("/usr/bin/docker", "restart", "--time", "20",
                                   "lancache-analytics-collector-1"))

    def test_failed_action_not_claimed_successful(self):
        ok, message = console.perform(2, "RESTART", euid=0,
                                      runner=lambda *_a, **_kw: (1, "secret"))
        self.assertFalse(ok)
        self.assertIn("failed", message)
        self.assertNotIn("secret", message)

    def test_secret_and_control_redaction(self):
        self.assertEqual(console.clean_line("Authorization: Bearer abc"),
                         "[credential-like line hidden]")
        self.assertEqual(console.clean_line("DNS https://foo:bar@host/"),
                         "[credential-like line hidden]")
        self.assertEqual(console.clean_line("\x1b[31mERROR\x1b[0m /f?abc123"),
                         "ERROR /f?[redacted]")
        self.assertNotIn("\x1b", console.clean_line("\x1b]0;title\x07line"))
        self.assertLessEqual(len(console.clean_line("a" * 10000)), 500)

    def test_log_mount_gate_and_bounded_selection(self):
        calls = []

        def run(argv, **kwargs):
            calls.append(argv)
            return 0, "ext4"

        self.assertIn("not mounted", console.read_log(0, runner=run)[0])
        self.assertEqual(len(calls), 1)
        self.assertEqual(console.read_log(-1, runner=run), ["Invalid log selection."])

        def mounted(argv, **kwargs):
            if argv[0].endswith("findmnt"):
                return 0, "xfs"
            return 0, "\n".join(str(i) for i in range(100))

        self.assertEqual(console.read_log(0, runner=mounted),
                         [str(i) for i in range(20, 100)])

    def test_status_parse(self):
        self.assertEqual(console.state_label("running"), ("Running", 1))
        self.assertEqual(console.state_label("failed"), ("Failed", 3))
        self.assertEqual(console.state_label("anything else"), ("Unknown", 0))
        self.assertEqual(console.container_state("not a container"), "unknown")
        self.assertEqual(console.container_state("lancache",
                         runner=lambda *_a: (0, "running unhealthy")), "unhealthy")

    def test_storage_and_ram(self):
        self.assertEqual(console.storage_summary(lambda *_: (1, "")),
                         "Object disk: XFS mount unavailable")
        self.assertIn("50%", console.mem_summary("MemTotal: 1048576 kB\nMemAvailable: 524288 kB"))
        self.assertEqual(console.mem_summary("garbage"), "RAM: unavailable")

    def test_runner_caps_output(self):
        self.assertEqual(console.run((sys.executable, "-c",
                                      "print('x'*70000)"), timeout=2), (125, ""))
        self.assertEqual(console.run((sys.executable, "-c",
                                      "import time;time.sleep(5)"), timeout=.05), (125, ""))

    def test_noninteractive_console_and_login(self):
        result = subprocess.run([sys.executable, str(SCRIPT)], input="", text=True,
                                capture_output=True, env={**os.environ, "TERM": "xterm"})
        self.assertEqual(result.returncode, 2)
        self.assertIn("interactive terminal", result.stderr)
        env = {**os.environ, "SSH_TTY": "/dev/pts/99", "TERM": "xterm"}
        result = subprocess.run(["bash", "-c", f'source "{ROOT / "login.sh"}"; echo SHELL_OK'],
                                text=True, capture_output=True, env=env)
        self.assertEqual(result.stdout.strip(), "SHELL_OK")
        self.assertEqual(result.returncode, 0)


class ConsolePTYTests(unittest.TestCase):
    def start_pty(self, argv, env, wait_for, keys=None):
        import fcntl
        import termios
        master, slave = os.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 26, 100, 0, 0))
        proc = subprocess.Popen(argv, stdin=slave, stdout=slave, stderr=slave,
                                env=env, start_new_session=True)
        os.close(slave)
        data = bytearray()
        sent = False
        deadline = time.monotonic() + 25
        try:
            while time.monotonic() < deadline:
                if select.select([master], [], [], .2)[0]:
                    try:
                        chunk = os.read(master, 8192)
                    except OSError:
                        break
                    data.extend(chunk)
                if wait_for in data and keys is not None and not sent:
                    os.write(master, keys)
                    sent = True
                if proc.poll() is not None:
                    break
            proc.wait(timeout=3)
            return proc.returncode, bytes(data)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            os.close(master)

    def test_real_curses_ui_quits_to_shell(self):
        env = {**os.environ, "TERM": "xterm-256color"}
        code, data = self.start_pty([sys.executable, str(SCRIPT)],
                                    env, b"XCACHE", b"q")
        self.assertIn(b"XCACHE", data)
        self.assertIn(b"Operations overview", data)
        self.assertEqual(code, 0)

    def test_login_hook_returns_to_shell_and_bypass(self):
        # Exercise the actual sourced hook with isolated fixture paths instead
        # of modifying /etc or /usr/local/sbin in the test runner.
        with tempfile.TemporaryDirectory() as d:
            base = pathlib.Path(d)
            stub = base / "console"
            stub.write_text("#!/bin/sh\necho CONSOLE_STARTED\n")
            stub.chmod(0o755)
            users = base / "users"
            users.write_text(subprocess.check_output(["id", "-un"], text=True))
            hook = base / "profile.sh"
            hook.write_text((ROOT / "login.sh").read_text()
                            .replace("/usr/local/sbin/xcache-console", str(stub))
                            .replace("/etc/xcache-console/login-users", str(users)))
            env = {**os.environ, "TERM": "xterm", "SSH_TTY": "/dev/pts/test"}
            shell = ["bash", "--noprofile", "--norc", "-i", "-c",
                     f'source "{hook}"; source "{hook}"; echo SHELL_OK']
            code, data = self.start_pty(shell, env, b"SHELL_OK")
            self.assertEqual(code, 0)
            self.assertEqual(data.count(b"CONSOLE_STARTED"), 1)
            self.assertIn(b"SHELL_OK", data)
            code, data = self.start_pty(shell, {**env, "XCACHE_NO_TUI": "1"}, b"SHELL_OK")
            self.assertEqual(code, 0)
            self.assertNotIn(b"CONSOLE_STARTED", data)


if __name__ == "__main__":
    unittest.main()
