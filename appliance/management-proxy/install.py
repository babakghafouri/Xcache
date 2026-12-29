#!/usr/bin/python3
"""Optional private TLS management proxy. Does not change cache or analytics."""
import argparse
import contextlib
import fcntl
import hashlib
import ipaddress
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path("/etc/xcache/management-https")
INPUT = Path("/etc/xcache/management-https-input")
NAME = "xcache-management-proxy"
ROLLBACK = NAME + "-rollback"
FRONTEND = "lancache-analytics-frontend-1"
LABEL = "com.admin98.xcache.management-https"
GEN_LABEL = LABEL + ".generation"
ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"}
DOCKER = "/usr/bin/docker"
OPENSSL = "/usr/bin/openssl"
CURL = "/usr/bin/curl"
PORT = 8443
PRIVATE = tuple(ipaddress.ip_network(x) for x in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
GEN = re.compile(r"generation-[A-Za-z0-9_]{8,32}$")
IMAGE = re.compile(r"sha256:[0-9a-f]{64}$")


class Failure(RuntimeError):
    pass


def invoke(argv, timeout=30, check=True):
    try:
        p = subprocess.run(argv, env=ENV, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Failure("Required local command failed or timed out.") from exc
    if check and p.returncode:
        # Never include subprocess data (may contain credentials or certificate material).
        raise Failure("Local command failed: " + Path(argv[0]).name)
    return p


def docker(*args, runner=invoke, timeout=30, check=True):
    return runner((DOCKER, *args), timeout=timeout, check=check)


def inspect(name, runner=invoke):
    p = docker("container", "inspect", name, runner=runner, check=False)
    if p.returncode:
        if b"No such object" in p.stderr or b"No such container" in p.stderr:
            return None
        raise Failure("Could not inspect Docker container state.")
    rows = json.loads(p.stdout)
    if not isinstance(rows, list) or len(rows) != 1:
        raise Failure("Unexpected Docker inspect response.")
    return rows[0]


def validate_bind(value, runner=invoke):
    try:
        ip = ipaddress.IPv4Address(value)
    except ipaddress.AddressValueError as exc:
        raise Failure("An explicit RFC1918 IPv4 address is required.") from exc
    if not any(ip in prefix for prefix in PRIVATE):
        raise Failure("Management bind must be private RFC1918 IPv4, not public, loopback or wildcard.")
    output = runner(("/usr/sbin/ip", "-j", "-4", "addr", "show")).stdout
    interfaces = json.loads(output)
    if sum(info.get("local") == str(ip) and info.get("scope") == "global"
           for dev in interfaces for info in dev.get("addr_info", [])) != 1:
        raise Failure("Management bind is not a unique configured local address.")
    return str(ip)


def frontend_image(runner=invoke):
    data = inspect(FRONTEND, runner)
    expected = [{"HostIp": "127.0.0.1", "HostPort": "8088"}]
    if data:
        env = (data.get("Config", {}).get("Env") or [])
        markers = [row for row in env if isinstance(row,str) and row.startswith("DASHBOARD_SETUP_REQUIRED=")]
        if markers not in ([],["DASHBOARD_SETUP_REQUIRED=0"]):
            raise Failure("Finish local initial dashboard setup before enabling a management proxy.")
    if (not data or data.get("State", {}).get("Running") is not True
            or data.get("NetworkSettings", {}).get("Ports", {}).get("8080/tcp") != expected
            or not IMAGE.fullmatch(data.get("Image", ""))):
        raise Failure("Dashboard must already be running with exact loopback bind 127.0.0.1:8088.")
    return data["Image"]


def managed_generation(data):
    labels = data.get("Config", {}).get("Labels") or {}
    generation = labels.get(GEN_LABEL, "")
    if labels.get(LABEL) != "1" or not GEN.fullmatch(generation):
        raise Failure("Existing container is not a managed XCache TLS proxy; no changes made.")
    return generation


def safe_directory(path, *, create=False):
    if create:
        try:
            path.mkdir(mode=0o700)
        except FileExistsError:
            pass
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
        raise Failure("Unsafe management directory owner or permissions.")


@contextlib.contextmanager
def serialized():
    safe_directory(ROOT.parent)
    safe_directory(ROOT, create=True)
    fd = os.open(ROOT / ".lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077:
            raise Failure("Unsafe management lock.")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Failure("Another private proxy operation is already in progress.") from exc
        yield
    finally:
        os.close(fd)


def read_root_file(path, *, private=False, managed_key=False):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        forbidden = 0o037 if managed_key else 0o077 if private else 0o022
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & forbidden
                or (managed_key and info.st_gid != 101)):
            raise Failure("Invalid input ownership, type or mode.")
        data = stream.read(262145)
    if not data or len(data) > 262144:
        raise Failure("Invalid certificate file size.")
    return data


def write_file(path, data, mode, group=0):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
        os.fchown(stream.fileno(), 0, group)
        os.fchmod(stream.fileno(), mode)


def config(bind):
    return f"""worker_processes 1;
pid /tmp/nginx.pid;
error_log /dev/stderr warn;
events {{ worker_connections 512; }}
http {{
    server_tokens off;
    access_log off;
    client_body_temp_path /tmp/client_body;
    proxy_temp_path /tmp/proxy;
    fastcgi_temp_path /tmp/fastcgi;
    uwsgi_temp_path /tmp/uwsgi;
    scgi_temp_path /tmp/scgi;
    map $http_upgrade $connection_upgrade {{ default upgrade; '' close; }}
    server {{
        listen {bind}:{PORT} ssl;
        server_name {bind};
        ssl_certificate /etc/xcache-proxy/tls.crt;
        ssl_certificate_key /etc/xcache-proxy/tls.key;
        ssl_protocols TLSv1.2 TLSv1.3;
        ssl_session_cache shared:TLS:1m;
        ssl_session_tickets off;
        client_max_body_size 16m;
        if ($http_host != "{bind}:{PORT}") {{ return 421; }}
        location / {{
            proxy_pass http://127.0.0.1:8088;
            proxy_http_version 1.1;
            proxy_set_header Host $http_host;
            proxy_set_header Origin $http_origin;
            proxy_set_header Authorization $http_authorization;
            proxy_set_header X-Forwarded-Host $http_host;
            proxy_set_header X-Forwarded-Proto https;
            proxy_set_header X-Forwarded-For $remote_addr;
            proxy_set_header X-XCache-Relay "";
            proxy_set_header X-XCache-Operator "";
            proxy_set_header Upgrade $http_upgrade;
            proxy_set_header Connection $connection_upgrade;
            proxy_read_timeout 100s;
            proxy_send_timeout 45s;
            proxy_buffering off;
            proxy_request_buffering off;
        }}
    }}
}}
""".encode()


def ssl(*args, runner=invoke):
    return runner((OPENSSL, *map(str, args))).stdout


def verify_tls(directory, bind, mode, runner=invoke):
    cert, key = directory / "tls.crt", directory / "tls.key"
    ssl("x509", "-in", cert, "-noout", "-checkend", "604800", runner=runner)
    # verify_ip checks SAN (no CN fallback for IP); check key is noninteractive and matches.
    if ssl("x509", "-in", cert, "-pubkey", "-noout", runner=runner) != ssl(
            "pkey", "-in", key, "-pubout", "-passin", "pass:", runner=runner):
        raise Failure("Certificate and key do not match.")
    ca = directory / "trust.crt"
    args = ["verify", "-purpose", "sslserver", "-verify_ip", bind]
    if mode == "selfsigned":
        args += ["-CAfile", str(cert)]
    elif ca.is_file():
        args += ["-CAfile", str(ca), "-untrusted", str(cert)]
    else:
        args += ["-untrusted", str(cert)]
    ssl(*args, cert, runner=runner)


def create_tls(directory, bind, mode, runner=invoke):
    cert, key = directory / "tls.crt", directory / "tls.key"
    if mode == "selfsigned":
        ssl("req", "-new", "-x509", "-newkey", "rsa:3072", "-nodes", "-days", "365",
            "-subj", "/CN=XCache Private Management",
            "-addext", "subjectAltName=IP:" + bind,
            "-addext", "basicConstraints=critical,CA:FALSE",
            "-addext", "keyUsage=critical,digitalSignature,keyEncipherment",
            "-addext", "extendedKeyUsage=serverAuth",
            "-out", cert, "-keyout", key, runner=runner)
        os.chmod(cert, 0o644)
        os.chown(key, 0, 101)
        os.chmod(key, 0o640)
    else:
        safe_directory(INPUT)
        write_file(cert, read_root_file(INPUT / "tls.crt"), 0o644)
        write_file(key, read_root_file(INPUT / "tls.key", private=True), 0o640, 101)
        if (INPUT / "trust.crt").exists() or (INPUT / "trust.crt").is_symlink():
            write_file(directory / "trust.crt", read_root_file(INPUT / "trust.crt"), 0o644)
    verify_tls(directory, bind, mode, runner)


def container_options(directory):
    return ("--network", "host", "--user", "101:101", "--read-only",
            "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=64m,mode=1777",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true",
            "--memory", "128m", "--pids-limit", "32", "--log-opt", "max-size=5m",
            "--log-opt", "max-file=2", "--mount",
            f"type=bind,src={directory},dst=/etc/xcache-proxy,readonly",
            "--entrypoint", "/usr/sbin/nginx")


def verify_health(directory, bind, mode, runner=invoke):
    args = [CURL, "--silent", "--show-error", "--noproxy", "*", "--proto", "=https",
            "--max-time", "8", "--output", "/dev/null", "--write-out", "%{http_code}"]
    if mode == "selfsigned":
        args += ["--cacert", str(directory / "tls.crt")]
    elif (directory / "trust.crt").is_file():
        args += ["--cacert", str(directory / "trust.crt")]
    base = f"https://{bind}:{PORT}"
    # The container is started asynchronously; wait briefly for verified HTTPS.
    for attempt in range(4):
        try:
            if runner((*args, base + "/health"), timeout=12).stdout == b"200":
                break
        except Failure:
            pass
        if attempt == 3:
            raise Failure("TLS health check failed; refusing activation.")
        time.sleep(1)
    # Legacy Basic auth challenges root; the branded login page may be public
    # or redirect to a login route. Neither mode may expose protected API data.
    if runner((*args, base + "/"), timeout=12).stdout not in (b"200", b"302", b"401"):
        raise Failure("Unexpected dashboard/login response; refusing activation.")
    for path in ("/api/kpi", "/api/appliance/status"):
        if runner((*args, base + path), timeout=12).stdout != b"401":
            raise Failure("Protected API authentication guard failed; refusing activation.")


def activate(directory, bind, image, mode, *, runner=invoke, health=verify_health):
    if inspect(ROLLBACK, runner):
        raise Failure("Previous rollback container remains; inspect before retrying.")
    old = inspect(NAME, runner)
    if old:
        managed_generation(old)
    # Syntax and key permissions verified in a throwaway, non-listening container.
    docker("run", "--rm", *container_options(directory), image,
           "-t", "-c", "/etc/xcache-proxy/nginx.conf", runner=runner, timeout=60)
    old_running = bool(old and old.get("State", {}).get("Running"))
    renamed = False
    try:
        if old:
            if old_running:
                docker("stop", "--time", "10", NAME, runner=runner)
            docker("rename", NAME, ROLLBACK, runner=runner)
            renamed = True
        docker("run", "-d", "--name", NAME, "--restart", "unless-stopped",
               "--label", LABEL + "=1", "--label", GEN_LABEL + "=" + directory.name,
               *container_options(directory), image, "-c", "/etc/xcache-proxy/nginx.conf",
               "-g", "daemon off;", runner=runner, timeout=60)
        health(directory, bind, mode, runner)
    except (Failure, OSError, ValueError):
        # Remove only the new managed generation; never remove an unmanaged container.
        try:
            active = inspect(NAME, runner)
            if active and active.get("Id") != (old or {}).get("Id"):
                if managed_generation(active) != directory.name:
                    raise Failure("Unexpected container; refusing removal.")
                docker("rm", "-f", NAME, runner=runner)
            if renamed:
                docker("rename", ROLLBACK, NAME, runner=runner)
            if old_running:
                docker("start", NAME, runner=runner)
        except (Failure, OSError, ValueError) as exc:
            raise Failure("Proxy activation failed; rollback incomplete. Inspect proxy state before retrying.") from exc
        raise Failure("Proxy activation failed; previous proxy state restored.")
    if renamed:
        docker("rm", ROLLBACK, runner=runner)
    return True


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def install(bind, mode, runner=invoke):
    bind = validate_bind(bind, runner)
    image = frontend_image(runner)
    safe_directory(ROOT.parent)
    safe_directory(ROOT, create=True)
    old = inspect(NAME, runner)
    if inspect(ROLLBACK, runner):
        raise Failure("Unresolved rollback container exists.")
    previous = ROOT / managed_generation(old) if old else None
    if previous:
        safe_directory(previous)
    requested = {"schema": 1, "bind": bind, "tls": mode, "image": image,
                 "config_sha256": hashlib.sha256(config(bind)).hexdigest()}
    directory = Path(tempfile.mkdtemp(prefix="generation-", dir=ROOT))
    os.chown(directory, 0, 101)
    os.chmod(directory, 0o750)
    try:
        saved = {}
        if previous:
            saved = json.loads(read_root_file(previous / "manifest.json"))
        # Keep the existing self-signed leaf stable across image/config upgrades
        # on the same address. Explicit expiration/rotation requires remove/install.
        if previous and saved.get("bind") == bind and saved.get("tls") == mode == "selfsigned":
            write_file(directory / "tls.crt", read_root_file(previous / "tls.crt"), 0o644)
            data = read_root_file(previous / "tls.key", managed_key=True)
            write_file(directory / "tls.key", data, 0o640, 101)
            verify_tls(directory, bind, mode, runner)
        else:
            create_tls(directory, bind, mode, runner)
        requested["certificate_sha256"] = digest(directory / "tls.crt")
        requested["trust_sha256"] = digest(directory / "trust.crt") if (directory / "trust.crt").is_file() else None
        write_file(directory / "nginx.conf", config(bind), 0o644)
        write_file(directory / "manifest.json", (json.dumps(requested, sort_keys=True) + "\n").encode(), 0o600)
        if (previous and saved == requested and digest(previous / "nginx.conf") == requested["config_sha256"]
                and digest(previous / "tls.crt") == requested["certificate_sha256"]
                and (digest(previous / "trust.crt") if (previous / "trust.crt").is_file() else None) == requested["trust_sha256"]
                and old.get("Image") == image and old.get("State", {}).get("Running")):
            verify_tls(previous, bind, mode, runner)
            verify_health(previous, bind, mode, runner)
            print(f"XCache private HTTPS already active at https://{bind}:{PORT}")
            shutil.rmtree(directory)
            return
        activate(directory, bind, image, mode, runner=runner)
        print(f"XCache private HTTPS verified at https://{bind}:{PORT}; dashboard authentication retained.")
        print("Certificate: " + str(directory / "tls.crt"))
    except Exception:
        # Keep generated files if either Docker state is uncertain or the new
        # generation could still be active. Never destroy config used by a proxy.
        try:
            attached = any(data and managed_generation(data) == directory.name
                           for data in (inspect(NAME, runner), inspect(ROLLBACK, runner)))
            if not attached:
                shutil.rmtree(directory)
        except (Failure, OSError, ValueError):
            pass
        raise


def remove(runner=invoke):
    if inspect(ROLLBACK, runner):
        raise Failure("Unresolved rollback container exists; inspect before removal.")
    current = inspect(NAME, runner)
    if current:
        managed_generation(current)
        docker("rm", "-f", NAME, runner=runner)
    print("Private HTTPS proxy removed; loopback dashboard and cache services unchanged.")
    print("Root-owned certificate generations retained for explicit administrator cleanup.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="action", required=True)
    add = subs.add_parser("install")
    add.add_argument("--bind", required=True)
    add.add_argument("--tls", choices=("selfsigned", "provided"), required=True)
    subs.add_parser("remove")
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.exit(1, "Root required.\n")
    try:
        with serialized():
            if args.action == "install":
                install(args.bind, args.tls)
            else:
                remove()
    except (Failure, OSError, ValueError, KeyError) as exc:
        parser.exit(1, f"Private proxy not verified: {exc if isinstance(exc, Failure) else 'Invalid local configuration or permissions.'}\n")


if __name__ == "__main__":
    main()
