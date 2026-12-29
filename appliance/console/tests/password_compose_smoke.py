#!/usr/bin/env python3
"""Real isolated Compose/frontend password rotation; synthetic credentials only.

Run on a disposable Docker-enabled CI VM as root, never on a production host.
The real helper retains fixed container/project names, so this test refuses
any pre-existing project of the same name and cleans only its own fixture.
"""
import base64
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("password", str(ROOT / "xcache-dashboard-password"))
spec = importlib.util.spec_from_loader(loader.name, loader)
pw = importlib.util.module_from_spec(spec)
loader.exec_module(pw)

OLD = "fixture-old-Password_12345"
NEW = "fixture-new-Password_45678!"
THIRD = "fixture-third-Password_7890"
IMAGE = "xcache-password-ci:fixture"
DOCKER = "/usr/bin/docker"


def call(args, *, cwd=None, capture=False, check=True):
    return subprocess.run((DOCKER, *args), cwd=cwd, check=check, timeout=180,
                          stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL)


def http(port, route, *, password=None, cookie=None, payload=None):
    origin = f"http://127.0.0.1:{port}"
    headers = {"Origin": origin}
    if password is not None:
        token = base64.b64encode(("admin:"+password).encode()).decode()
        headers["Authorization"] = "Basic "+token
    if cookie:
        headers["Cookie"] = cookie
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode()
    request = urllib.request.Request(origin+route, headers=headers, data=data)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.headers
    except urllib.error.HTTPError as error:
        return error.code, error.headers


def basic_status(port, password):
    return http(port, "/api/check", password=password)[0]


def login(port, password):
    status, headers = http(port, "/auth/login", payload={"username":"admin","password":password})
    cookie = headers.get("Set-Cookie", "").partition(";")[0]
    return status, cookie


def identifier(name):
    return call(("inspect", "-f", "{{.Id}}", name), capture=True).stdout.strip()


def main():
    if os.geteuid() != 0:
        raise RuntimeError("Run on isolated CI as root.")
    # Do not clean existing resources, even on a developer machine.
    existing = call(("ps", "-aq", "--filter", "label=com.docker.compose.project=lancache-analytics"),
                    capture=True).stdout.strip()
    if existing:
        raise RuntimeError("Refusing to use an existing Compose project.")
    if call(("inspect", pw.FRONTEND), capture=True, check=False).returncode == 0:
        raise RuntimeError("Refusing to use an existing dashboard container.")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with tempfile.TemporaryDirectory(prefix="xcache-password-ci-") as directory:
        base = Path(directory)
        generated = base / "limits.json"
        ops = base / "docker-compose.operations.yml"
        compose = base / "docker-compose.yml"
        envfile = base / ".env"
        envfile.write_text(f"DASHBOARD_USER=admin\nDASHBOARD_PASSWORD={OLD}\n"
                           "UNRELATED=keep-unchanged\n")
        envfile.chmod(0o600)
        # Exact standard project/service and the same three layer names.
        # Build the actual frontend image separately, not a surrogate auth script.
        compose.write_text(json.dumps({"name": "lancache-analytics", "services": {
            "frontend": {"image": IMAGE, "environment": {
                "DASHBOARD_USER": "${DASHBOARD_USER}",
                "DASHBOARD_PASSWORD": "${DASHBOARD_PASSWORD}",
                "DASHBOARD_SETUP_REQUIRED":"${DASHBOARD_SETUP_REQUIRED:-0}",
                "XCACHE_DASHBOARD_BIND":"${DASHBOARD_BIND:-127.0.0.1}"},
                "ports": [f"127.0.0.1:{port}:8080"],
                "healthcheck": {"test": ["CMD-SHELL", "wget -q -O /dev/null http://127.0.0.1:8080/health"],
                                "interval": "3s", "timeout": "2s", "retries": 15}},
            "backend": {"image": IMAGE, "entrypoint": ["sh", "-c",
                "printf 'server { listen 8000; location / { return 200; } }\\n' > /etc/nginx/conf.d/default.conf; exec nginx -g 'daemon off;'"]},
        }}))
        generated.write_text(json.dumps({"services": {"frontend": {"mem_limit": "512m"}}}))
        ops.write_text(json.dumps({"services": {"frontend": {"environment": {"XCACHE_OPS_RELAY": "a"*64}}}}))
        args = ("compose", "--project-name", "lancache-analytics", "--env-file", str(envfile),
                "-f", str(compose), "-f", str(generated), "-f", str(ops))
        try:
            call(args + ("up", "-d", "--no-build", "--wait", "--wait-timeout", "60"), cwd=base)
            observer = identifier("lancache-analytics-backend-1")
            original = identifier(pw.FRONTEND)
            rot = pw.Rotator(base, generated, owner=0, verify_paths=False)
            assert rot.hash_status("admin", OLD) == 0
            assert basic_status(port, OLD) == 200 and basic_status(port, NEW) == 401
            # This same CI test also runs after the graphical login feature is
            # integrated: that implementation declares the /auth/ route.
            nginx = (ROOT.parents[1] / "analytics/frontend/nginx.conf").read_text()
            login_mode = "/auth/" in nginx or "/auth/login" in nginx
            session_cookie = ""
            if login_mode:
                status, session_cookie = login(port, OLD)
                assert status == 204 and session_cookie.startswith("xcache_session=")
                assert http(port, "/auth/session", cookie=session_cookie)[0] == 204
            rot.rotate({"current_password": OLD, "new_password": NEW})
            assert identifier(pw.FRONTEND) != original
            assert identifier("lancache-analytics-backend-1") == observer
            assert rot.hash_status("admin", NEW) == 0 and rot.hash_status("admin", OLD) == 3
            assert basic_status(port, OLD) == 401 and basic_status(port, NEW) == 200
            if login_mode:
                assert http(port, "/auth/session", cookie=session_cookie)[0] == 401
                assert login(port, OLD)[0] == 401
                status, session_cookie = login(port, NEW)
                assert status == 204 and session_cookie.startswith("xcache_session=")
            assert "UNRELATED=keep-unchanged" in envfile.read_text()
            assert not rot.rollback.exists()
            print("Real frontend-only recreation and new/old credential verification passed.")

            class VerifyFailure(pw.Rotator):
                """Inject a false verification result after a real candidate recreate."""
                def recreate(self, compose_args, username, password):
                    ok = super().recreate(compose_args, username, password)
                    return False if password == THIRD else ok

            rollback = VerifyFailure(base, generated, owner=0, verify_paths=False)
            before = identifier(pw.FRONTEND)
            try:
                rollback.rotate({"current_password": NEW, "new_password": THIRD})
            except pw.RotationError as error:
                assert str(error) == "Password change failed; previous password restored."
            else:
                raise AssertionError("Expected rollback")
            assert identifier(pw.FRONTEND) != before
            assert identifier("lancache-analytics-backend-1") == observer
            assert rot.hash_status("admin", NEW) == 0 and rot.hash_status("admin", THIRD) == 3
            assert basic_status(port, THIRD) == 401 and basic_status(port, NEW) == 200
            if login_mode:
                assert http(port, "/auth/session", cookie=session_cookie)[0] == 401
                assert login(port, THIRD)[0] == 401
                assert login(port, NEW)[0] == 204
            assert not rot.rollback.exists()
            print("Real frontend rollback and unaffected observer verified.")
            # A fresh marked installer state on this isolated fixture is locked, even
            # though the initial password hash exists. No normal web session or API access.
            envfile.write_text("DASHBOARD_USER=admin\nDASHBOARD_PASSWORD=xcache\nDASHBOARD_SETUP_REQUIRED=1\nDASHBOARD_BIND=127.0.0.1\nUNRELATED=keep-unchanged\n")
            call(args+("up","-d","--no-deps","--force-recreate","--no-build","--wait","--wait-timeout","60","frontend"),cwd=base)
            assert rot.hash_status("admin","xcache")==0
            assert basic_status(port,"xcache")==401
            assert login(port,"xcache")[0]==423
            assert http(port,"/auth/setup-state")[0]==200
            rot.initial_ready()
            rot.rotate({"current_password":"xcache","new_password":THIRD},initial_setup=True)
            assert "DASHBOARD_SETUP_REQUIRED=0" in envfile.read_text()
            assert basic_status(port,"xcache")==401 and basic_status(port,THIRD)==200
            assert login(port,THIRD)[0]==204
            assert identifier("lancache-analytics-backend-1")==observer
            assert not rot.rollback.exists()
            print("Real locked initial install and two-phase rotation verified.")
        finally:
            call(args + ("down", "--volumes", "--remove-orphans"), cwd=base, check=False)


if __name__ == "__main__":
    main()
