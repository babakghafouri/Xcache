#!/usr/bin/env python3
"""Root-owned, local-only, fixed-operation XCache host agent."""
import base64
import hashlib
import json
import logging
import os
import re
import secrets
import socket
import socketserver
import stat
import struct
import subprocess
import threading
import time
import zipfile
from pathlib import Path

LOG = logging.getLogger("xcache-ops")
UID = 10001
GID = 10001
REQUEST_LIMIT = 8192
BACKUP_LIMIT = 2 * 1024 * 1024
TERMINAL = {"succeeded", "failed", "interrupted"}
ACTOR = re.compile(r"[A-Za-z0-9_.-]{1,72}\Z")
IDENT = re.compile(r"[a-f0-9]{32}\Z")
UNITS = ("xcache-autotune.service", "xcache-lancache.service", "xcache-analytics.service")
# Never construct commands from request data.
RESTART = {
    "lancache": ("/usr/bin/systemctl", "restart", "xcache-lancache.service", "xcache-analytics.service"),
    "analytics": ("/usr/bin/systemctl", "restart", "xcache-analytics.service"),
    "clickhouse": ("/usr/bin/docker", "restart", "--time", "20", "lancache-analytics-clickhouse-1"),
    "collector": ("/usr/bin/docker", "restart", "--time", "20", "lancache-analytics-collector-1"),
    "backend": ("/usr/bin/docker", "restart", "--time", "20", "lancache-analytics-backend-1"),
    "frontend": ("/usr/bin/docker", "restart", "--time", "20", "lancache-analytics-frontend-1"),
}
CONTAINERS = ("lancache", "lancache-analytics-clickhouse-1", "lancache-analytics-collector-1", "lancache-analytics-backend-1", "lancache-analytics-frontend-1")
BACKUP_PATHS = (
    "/usr/local/sbin/xcache-autotune",
    "/usr/local/sbin/xcache-cache-profile",
    "/usr/local/sbin/xcache-analytics-profile",
    "/opt/lancache/compose.yaml",
    "/opt/lancache/hooks/90_xcache_tuning.sh",
    "/opt/lancache/storage.json",
    "/etc/systemd/system/xcache-autotune.service",
    "/etc/systemd/system/xcache-lancache.service",
    "/etc/systemd/system/xcache-analytics.service",
    "/usr/local/lib/xcache-ops/host_agent.py",
    "/etc/systemd/system/xcache-ops.service",
    "/etc/systemd/system/xcache-analytics.service.d/80-ops-dependency.conf",
    "/etc/systemd/system/xcache-analytics.service.d/81-ops-compose.conf",
    "/opt/xcache-analytics/analytics/docker-compose.operations.yml",
)


class Rejected(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def boot_id():
    return Path("/proc/sys/kernel/random/boot_id").read_text().strip()


def command(argv, timeout=90):
    # No shell, no user-controlled environment, no streaming output.
    return subprocess.run(argv, check=False, timeout=timeout, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True, cwd="/",
                          env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "HOME": "/root",
                               "LANG": "C", "DOCKER_HOST": "unix:///var/run/docker.sock"})


def scope(action, target):
    if action == "restart" and target in RESTART:
        return
    if (action, target) in (("backup", "configuration"), ("reboot", "host")):
        return
    raise Rejected(400, "Operation or target not allowed")


def safe_read(path):
    # Require regular root-owned, non-writable-to-others source and all real
    # parent directories. Never follow symlinks or archive a directory tree.
    for parent in path.parents:
        st = parent.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o022:
            raise OSError("Untrusted backup parent")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o022 or st.st_size > BACKUP_LIMIT:
            raise OSError("Untrusted backup file")
        with os.fdopen(fd, "rb", closefd=False) as f:
            data = f.read(BACKUP_LIMIT + 1)
        if len(data) > BACKUP_LIMIT:
            raise OSError("Backup entry too large")
        return data
    finally:
        os.close(fd)


class Agent:
    def __init__(self, state_dir, runner=command, boot=boot_id, now=time.time,
                 delay=time.sleep, backup_paths=BACKUP_PATHS, reader=safe_read):
        self.state = Path(state_dir)
        self.state.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.backups = self.state / "backups"
        self.backups.mkdir(mode=0o700, exist_ok=True)
        self.runner, self.boot, self.now, self.delay = runner, boot, now, delay
        self.backup_paths, self.reader = backup_paths, reader
        self.lock = threading.RLock()
        self.pending = {}
        self.jobs = []
        p = self.state / "jobs.json"
        if p.exists():
            self.jobs = json.loads(p.read_text())
            for job in self.jobs:
                if job["state"] not in TERMINAL:
                    job["state"] = ("succeeded" if job["action"] == "reboot" and
                                    job["state"] == "reboot_requested" and
                                    job["boot_id"] != self.boot() else "interrupted")
                    job["finished_at"] = self.now()
            self.persist()

    def persist(self):
        p = self.state / "jobs.tmp"
        # State directory is root-only; replace atomically and sync before a reboot.
        with p.open("w") as f:
            json.dump(self.jobs[-30:], f, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
        p.chmod(0o600)
        p.replace(self.state / "jobs.json")
        fd = os.open(self.state, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def expire(self):
        now = self.now()
        self.pending = {k: v for k, v in self.pending.items() if v[0] > now}
        for job in self.jobs:
            if job["state"] == "reboot_requested" and now - job["created_at"] > 180:
                job.update(state="failed", finished_at=now)
                self.persist()

    def challenge(self, actor, action, target):
        scope(action, target)
        with self.lock:
            self.expire()
            if len(self.pending) >= 128:
                raise Rejected(429, "Too many pending confirmations")
            nonce = secrets.token_hex(32)
            self.pending[hashlib.sha256(nonce.encode()).hexdigest()] = (self.now() + 60, actor, action, target)
            return {"nonce": nonce, "expires_in": 60}

    def submit(self, actor, action, target, nonce, confirmation):
        scope(action, target)
        if not isinstance(nonce, str) or not re.fullmatch(r"[a-f0-9]{64}", nonce):
            raise Rejected(400, "Invalid confirmation")
        if action == "reboot" and confirmation != "REBOOT":
            raise Rejected(400, "Type REBOOT to confirm reboot")
        with self.lock:
            self.expire()
            key = hashlib.sha256(nonce.encode()).hexdigest()
            item = self.pending.get(key)
            if item is None or item[1:] != (actor, action, target):
                raise Rejected(409, "Expired, used or mismatched confirmation")
            if any(j["state"] not in TERMINAL for j in self.jobs):
                raise Rejected(409, "Another host operation is active")
            del self.pending[key]
            job = {"id": secrets.token_hex(16), "actor": actor, "action": action,
                   "target": target, "state": "queued", "created_at": self.now(),
                   "boot_id": self.boot()}
            self.jobs.append(job)
            self.jobs = self.jobs[-30:]
            self.persist()
            LOG.info("accepted operation id=%s actor=%s action=%s target=%s",
                     job["id"], actor, action, target)
            threading.Thread(target=self.worker, args=(job,), daemon=True).start()
            return dict(job)

    def worker(self, job):
        self.delay(2)  # Return to the browser before potentially restarting it.
        with self.lock:
            job["state"] = "reboot_requested" if job["action"] == "reboot" else "running"
            self.persist()
        try:
            if job["action"] == "backup":
                self.backup(job["id"])
            elif job["action"] == "reboot":
                result = self.runner(("/usr/bin/systemctl", "--no-block", "reboot"), timeout=15)
                if result.returncode:
                    raise RuntimeError("Reboot request failed")
                # The next boot reconciles this state using the boot ID.
                return
            else:
                result = self.runner(RESTART[job["target"]], timeout=420)
                if result.returncode:
                    raise RuntimeError("Restart failed")
            result_state = "succeeded"
        except Exception as exc:
            LOG.warning("operation failed id=%s error=%s", job["id"], type(exc).__name__)
            result_state = "failed"
        with self.lock:
            job.update(state=result_state, finished_at=self.now())
            self.persist()
            LOG.info("operation id=%s state=%s", job["id"], result_state)

    def backup(self, job_id):
        files, missing, total = {}, [], 0
        for path in self.backup_paths:
            try:
                content = self.reader(Path(path))
            except FileNotFoundError:
                missing.append(path)
                continue
            total += len(content)
            if total > BACKUP_LIMIT:
                raise OSError("Backup is too large")
            files[path.lstrip("/")] = content
        if not files:
            raise OSError("No approved configuration files found")
        manifest = {"schema": 1, "id": job_id, "created_at": self.now(),
                    "files": {p: hashlib.sha256(v).hexdigest() for p, v in files.items()},
                    "missing": missing, "scope": "configuration only; not a data or secrets backup"}
        p = self.backups / (job_id + ".tmp")
        with zipfile.ZipFile(p, "w", compression=zipfile.ZIP_DEFLATED) as z:
            for name, data in files.items():
                z.writestr(name, data)
            z.writestr("manifest.json", json.dumps(manifest, indent=2))
        p.chmod(0o600)
        if p.stat().st_size > BACKUP_LIMIT:
            p.unlink()
            raise OSError("Backup archive too large")
        p.replace(self.backups / (job_id + ".zip"))
        for old in sorted(self.backups.glob("*.zip"), key=lambda f: f.stat().st_mtime, reverse=True)[10:]:
            old.unlink()

    def download(self, actor, job_id):
        if not isinstance(job_id, str) or not IDENT.fullmatch(job_id):
            raise Rejected(400, "Invalid backup ID")
        with self.lock:
            if not any(j["id"] == job_id and j["actor"] == actor and j["action"] == "backup" and
                       j["state"] == "succeeded" for j in self.jobs):
                raise Rejected(404, "Backup unavailable")
            path = self.backups / (job_id + ".zip")
            if not path.is_file() or path.stat().st_size > BACKUP_LIMIT:
                raise Rejected(404, "Backup expired")
            return {"archive": base64.b64encode(path.read_bytes()).decode("ascii")}

    def status(self, actor):
        with self.lock:
            self.expire()
            jobs = [dict(j) for j in self.jobs if j["actor"] == actor][-20:]
        units, containers = {}, {name: "missing" for name in CONTAINERS}
        for unit in UNITS:
            try:
                out = self.runner(("/usr/bin/systemctl", "is-active", unit), timeout=3).stdout.strip()
                units[unit] = out if out in ("active", "inactive", "failed", "activating", "deactivating", "reloading") else "unknown"
            except Exception:
                units[unit] = "unknown"
        try:
            result = self.runner(("/usr/bin/docker", "ps", "-a", "--format", "{{.Names}}\t{{.State}}"), timeout=3)
            if result.returncode:
                raise RuntimeError()
            for line in result.stdout.splitlines():
                name, sep, state = line.partition("\t")
                if sep and name in containers:
                    containers[name] = state if state in ("running", "exited", "created", "paused", "restarting", "dead", "removing") else "unknown"
        except Exception:
            containers = {name: "unknown" for name in CONTAINERS}
        return {"available": True, "units": units, "containers": containers, "jobs": jobs,
                "restart_targets": list(RESTART), "backup_ids": [
                    j["id"] for j in jobs if j["action"] == "backup" and j["state"] == "succeeded" and
                    (self.backups / (j["id"] + ".zip")).is_file()]}

    def dispatch(self, data):
        if not isinstance(data, dict):
            raise Rejected(400, "Invalid request")
        actor = data.get("actor")
        if not isinstance(actor, str) or not ACTOR.fullmatch(actor):
            raise Rejected(403, "Invalid operator")
        op = data.get("op")
        valid = {"status": {"op", "actor"}, "challenge": {"op", "actor", "action", "target"},
                 "submit": {"op", "actor", "action", "target", "nonce", "confirmation"},
                 "download": {"op", "actor", "id"}}
        if not isinstance(op, str) or op not in valid or set(data) != valid[op]:
            raise Rejected(400, "Invalid operation")
        if op == "status":
            return self.status(actor)
        if op == "download":
            return self.download(actor, data["id"])
        action, target = data["action"], data["target"]
        if not isinstance(action, str) or not isinstance(target, str):
            raise Rejected(400, "Invalid action or target")
        if op == "challenge":
            return self.challenge(actor, action, target)
        return self.submit(actor, action, target, data["nonce"], data["confirmation"])


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(4)
        try:
            _, uid, gid = struct.unpack("3i", self.request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if uid != UID or gid != GID:
                raise Rejected(403, "Unauthorized local peer")
            raw = self.rfile.readline(REQUEST_LIMIT + 1)
            if len(raw) > REQUEST_LIMIT or not raw.endswith(b"\n"):
                raise Rejected(400, "Request too large or incomplete")
            response = {"ok": True, "data": self.server.agent.dispatch(json.loads(raw))}
        except Rejected as exc:
            response = {"ok": False, "status": exc.status, "message": str(exc)}
        except (ValueError, UnicodeError, TimeoutError):
            response = {"ok": False, "status": 400, "message": "Malformed request"}
        except Exception as exc:
            LOG.warning("agent failure: %s", type(exc).__name__)
            response = {"ok": False, "status": 500, "message": "Host operation unavailable"}
        try:
            self.wfile.write(json.dumps(response, separators=(",", ":")).encode() + b"\n")
        except OSError:
            pass


def main():
    if os.geteuid() != 0:
        raise SystemExit("Host agent must run as root")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    root = Path("/run/xcache-ops")
    root.mkdir(mode=0o750, exist_ok=True)
    st = root.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != 0:
        raise SystemExit("Untrusted socket directory")
    os.chown(root, 0, GID)
    root.chmod(0o750)
    path = root / "agent.sock"
    if path.exists() or path.is_symlink():
        if not stat.S_ISSOCK(path.lstat().st_mode):
            raise SystemExit("Unexpected socket path")
        path.unlink()
    with socketserver.UnixStreamServer(str(path), Handler) as server:
        server.agent = Agent("/var/lib/xcache-ops")
        os.chown(path, 0, GID)
        path.chmod(0o660)
        notify = os.environ.get("NOTIFY_SOCKET")
        if notify:
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as control:
                control.connect("\0" + notify[1:] if notify.startswith("@") else notify)
                control.sendall(b"READY=1")
        server.serve_forever()


if __name__ == "__main__":
    main()
