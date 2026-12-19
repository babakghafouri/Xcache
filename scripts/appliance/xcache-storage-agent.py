#!/usr/bin/env python3
"""Root-owned local IPC broker for fixed XCache storage operations.

The agent accepts one bounded JSON request per Unix-socket connection.
Only the configured API UID may connect. No shell, arbitrary path, or command
execution is exposed. User authorization and audit attribution remain the
responsibility of the authenticated backend API.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import socketserver
import struct
import subprocess
import sys
from typing import Any

SOCKET_PATH = Path(os.environ.get("XCACHE_STORAGE_SOCKET_PATH", "/run/xcache-appliance/storage.sock"))
API_UID = int(os.environ.get("XCACHE_API_UID", "33"))
API_GID = int(os.environ.get("XCACHE_API_GID", "33"))
SCRIPT_DIR = Path(os.environ.get("XCACHE_APPLIANCE_LIB", "/usr/local/lib/xcache-appliance"))
MAX_REQUEST_BYTES = 8192
COMMAND_TIMEOUT_SECONDS = 120


def command_for_request(request: dict[str, Any]) -> list[str]:
    action = request.get("action")
    if action == "inventory":
        return [sys.executable, str(SCRIPT_DIR / "xcache-disk-inventory.py")]
    if action in ("mount", "unmount"):
        uuid = request.get("uuid")
        expected_id = request.get("expectedId")
        if not isinstance(uuid, str) or not isinstance(expected_id, str):
            raise ValueError("mount/unmount require uuid and expectedId")
        if len(uuid) > 64 or len(expected_id) > 512:
            raise ValueError("request field exceeds its size limit")
        return [
            sys.executable,
            str(SCRIPT_DIR / "xcache-storage-helper.py"),
            "--action", action,
            "--uuid", uuid,
            "--expected-id", expected_id,
        ]
    raise ValueError("unsupported storage operation")


def execute_request(request: dict[str, Any]) -> dict[str, Any]:
    command = command_for_request(request)
    result = subprocess.run(
        command,
        check=True,
        capture_output=True,
        text=True,
        timeout=COMMAND_TIMEOUT_SECONDS,
    )
    try:
        payload = json.loads(result.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise RuntimeError("storage helper returned invalid JSON") from exc
    return {"ok": True, "data": payload}


class StorageRequestHandler(socketserver.StreamRequestHandler):
    def setup(self) -> None:
        self.request.settimeout(5)
        super().setup()

    def handle(self) -> None:
        try:
            credentials = self.request.getsockopt(
                socket.SOL_SOCKET,
                socket.SO_PEERCRED,
                struct.calcsize("3i"),
            )
            peer_pid, peer_uid, peer_gid = struct.unpack("3i", credentials)
            if peer_uid != API_UID:
                self.write_response({"ok": False, "error": "unauthorized local peer"})
                return

            raw = self.rfile.readline(MAX_REQUEST_BYTES + 1)
            if not raw or len(raw) > MAX_REQUEST_BYTES or not raw.endswith(b"\n"):
                self.write_response({"ok": False, "error": "invalid or oversized request"})
                return
            request = json.loads(raw.decode("utf-8"))
            if not isinstance(request, dict):
                raise ValueError("request must be a JSON object")
            response = execute_request(request)
            self.write_response(response)
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            self.write_response({"ok": False, "error": str(exc)})
        except subprocess.CalledProcessError:
            self.write_response({"ok": False, "error": "storage operation failed; inspect appliance logs"})
        except subprocess.TimeoutExpired:
            self.write_response({"ok": False, "error": "storage operation timed out"})
        except (OSError, RuntimeError) as exc:
            self.write_response({"ok": False, "error": str(exc)})

    def write_response(self, payload: dict[str, Any]) -> None:
        self.wfile.write((json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8"))
        self.wfile.flush()


class ThreadedUnixServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True


def prepare_socket() -> None:
    SOCKET_PATH.parent.mkdir(parents=True, exist_ok=True)
    if SOCKET_PATH.exists() or SOCKET_PATH.is_symlink():
        if not SOCKET_PATH.is_socket():
            raise RuntimeError(f"refusing to replace non-socket path: {SOCKET_PATH}")
        SOCKET_PATH.unlink()


def main() -> int:
    if os.geteuid() != 0:
        print("xcache-storage-agent: must run as root", file=sys.stderr)
        return 2
    server = None
    owns_socket_path = False
    try:
        listen_fds = int(os.environ.get("LISTEN_FDS", "0"))
        listen_pid = int(os.environ.get("LISTEN_PID", "0"))
        if listen_fds == 1 and listen_pid == os.getpid():
            # systemd socket activation keeps the socket inode stable across
            # agent restarts, so containers retain a valid bind-mounted socket.
            server = ThreadedUnixServer(str(SOCKET_PATH), StorageRequestHandler, bind_and_activate=False)
            server.socket.close()
            server.socket = socket.fromfd(3, socket.AF_UNIX, socket.SOCK_STREAM)
            server.server_address = str(SOCKET_PATH)
        else:
            prepare_socket()
            server = ThreadedUnixServer(str(SOCKET_PATH), StorageRequestHandler)
            os.chown(SOCKET_PATH, 0, API_GID)
            os.chmod(SOCKET_PATH, 0o660)
            owns_socket_path = True
        with server:
            server.serve_forever(poll_interval=0.5)
        return 0
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"xcache-storage-agent: {exc}", file=sys.stderr)
        return 2
    finally:
        if owns_socket_path:
            try:
                if SOCKET_PATH.is_socket():
                    SOCKET_PATH.unlink()
            except OSError:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
