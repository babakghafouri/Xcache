#!/usr/bin/env python3
"""Root-owned, local-only, fixed-operation XCache host agent."""
import base64
import fcntl
import hashlib
import hmac
import io
import ipaddress
import json
import logging
import os
import re
import secrets
import selectors
import signal
import socket
import socketserver
import stat
import struct
import subprocess
import threading
import time
import tempfile
import zipfile
from pathlib import Path

LOG = logging.getLogger("xcache-ops")
UID = 10001
GID = 10001
REQUEST_LIMIT = 8192
BACKUP_LIMIT = 2 * 1024 * 1024
HEX64 = re.compile(r"[a-f0-9]{64}\Z")
UUID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}\Z")
STORAGE = "/opt/lancache/storage.json"
COMPOSE = "/opt/lancache/compose.yaml"
# Only the reviewed bridge template can be restored by the privileged
# web agent, and only with the reviewed active guard dependency. Legacy
# host-network archives remain inspectable but never executable.
COMPOSE_SHA = "739992897975b23c61c981b70a193269c2b584e9df2f116f93d6375e0e96ce78"
LEGACY_HOST_COMPOSE_SHA = "359f0463793d6e2c78007ffaed5458c0dc023d56629c3387c74e7d6401e8f857"
GUARD_DROPIN = "/etc/systemd/system/xcache-lancache.service.d/90-xcache-sni-guard.conf"
GUARD_DROPIN_SHA = "a40ff052494c6a7fd74a04d73cbdaf15af97ecf8c3c4aebfa4ef1bedb6737639"
RESTORE_PATHS = (COMPOSE, STORAGE)
PASSWORD_HELPER = "/usr/local/sbin/xcache-dashboard-password"
ADMIN_HELPERS = {
    "storage": ("/usr/local/sbin/xcache-storage", b"XCache storage JSON protocol: 1"),
    "prepare": ("/usr/local/sbin/xcache-prepare-disk", b"XCache disk preparation JSON protocol: 1"),
    "network": ("/usr/local/sbin/xcache-network", b"XCache managed network:"),
}
NETWORK_ROLLBACK_MARKER = "/etc/netplan/.xcache-network-rollback.json"
PREPARE_WORKER = "xcache-disk-prepare.service"
PREPARE_UNIT = Path("/etc/systemd/system/xcache-disk-prepare.service")
PREPARE_UNIT_SHA = "4ccb899fb9feed2d0660c519ac9074607e15d643c7bf22ad20e4caff517c31a4"
PREPARE_SPOOL = Path("/var/lib/xcache-ops")
PREPARE_APPROVAL = Path("/etc/xcache/disk-preparation-approved.json")
PREPARE_WORKER_LOCK = threading.Lock()
ADMIN_OUTPUT_LIMIT = 65536
MAX_BYTES = (1 << 53) - 1
PREPARE_ID = re.compile(r"(?:wwn-|scsi-|nvme-|ata-|virtio-)[A-Za-z0-9._:+-]{1,120}\Z")
GROW_CONFIRMATION = re.compile(r"GROW [a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}\Z")
PASSWORD_ROLLBACK = "/opt/xcache-analytics/analytics/.env.password-rollback"
PASSWORD_FORMAT = re.compile(r"[A-Za-z0-9._~!@%+=,:/-]{16,72}\Z")
TERMINAL = {"succeeded", "failed", "interrupted"}
POWEROFF_APPROVAL = "/etc/xcache/remote-poweroff-approved"
POWEROFF_MARKER = b"XCACHE REMOTE POWEROFF: OOB RECOVERY VERIFIED\n"
POWEROFF = ("/usr/bin/systemctl", "--no-block", "poweroff")
# A timezone identifier is a single argv value and must also occur in the host list.
TIMEZONE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_+\-]*(?:/[A-Za-z0-9][A-Za-z0-9_+\-]*){0,3}\Z")
TZ_LIST = ("/usr/bin/timedatectl", "--no-pager", "list-timezones")
TZ_CURRENT = ("/usr/bin/timedatectl", "show", "-p", "Timezone", "--value")
TZ_SET = ("/usr/bin/timedatectl", "set-timezone")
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

# Branded logical layout; exact root paths are never supplied by an archive.
ARCHIVE_NAMES = dict(zip(BACKUP_PATHS, (
    "xcache/bin/autotune", "xcache/bin/cache-profile", "xcache/bin/analytics-profile",
    "xcache/cache/compose.yaml", "xcache/cache/hooks/90_xcache_tuning.sh",
    "xcache/cache/storage.json", "xcache/services/autotune.service",
    "xcache/services/cache.service", "xcache/services/analytics.service",
    "xcache/maintenance/host-agent.py", "xcache/services/maintenance.service",
    "xcache/services/analytics.d/80-maintenance-dependency.conf",
    "xcache/services/analytics.d/81-maintenance-compose.conf",
    "xcache/analytics/docker-compose.operations.yml",
)))


# Explicit opt-in legacy profile. No adaptive units or device enrollment are fabricated.
LEGACY_COMPOSE = "/opt/lancache/docker-compose.yml"
LEGACY_GUARD = "/etc/systemd/system/xcache-sni-loop-guard.service"
LEGACY_PROFILE = "/etc/xcache-legacy-ops.json"
LEGACY_FILES = {
    LEGACY_COMPOSE: "xcache/legacy/cache/docker-compose.yml",
    LEGACY_GUARD: "xcache/legacy/services/xcache-sni-loop-guard.service",
    "/opt/lancache/hooks/12_worker_tuning.sh": "xcache/legacy/cache/hooks/12_worker_tuning.sh",
    "/opt/lancache/hooks/14_admin98_host_network.sh": "xcache/legacy/cache/hooks/14_admin98_host_network.sh",
    "/opt/xcache-analytics/analytics/docker-compose.override.yml": "xcache/legacy/analytics/docker-compose.override.yml",
    "/opt/xcache-analytics/analytics/clickhouse/config.d/zz-xcache-analytics.xml": "xcache/legacy/analytics/clickhouse/config.xml",
}
ARCHIVE_NAMES.update(LEGACY_FILES)
LEGACY_RESTART_TARGETS = ("lancache", "clickhouse", "collector", "backend", "frontend")
SECRET_MARKER = re.compile(rb"(?i)password|secret|token|api[_-]?key|authorization|private[_-]?key")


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
    if (action, target) in (("backup", "configuration"), ("reboot", "host"), ("password", "dashboard")):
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


def password_recovery_pending():
    return os.path.lexists(PASSWORD_ROLLBACK)


def password_helper_ready():
    try:
        path = Path(PASSWORD_HELPER)
        content = safe_read(path)
        st = path.lstat()
        return (st.st_nlink == 1 and bool(st.st_mode & stat.S_IXUSR)
                and b"XCache managed dashboard password:" in content)
    except OSError:
        return False


def password_command(current, new):
    # Fixed root-owned helper, only bounded stdin, never argv/env or logs.
    # Descendant cleanup on timeout leaves the helper's durable recovery marker.
    if not password_helper_ready() or password_recovery_pending():
        raise RuntimeError("Password helper unavailable or recovery pending")
    data = json.dumps({"current_password": current, "new_password": new},
                      separators=(",", ":")).encode()
    with subprocess.Popen((PASSWORD_HELPER, "--stdin"), stdin=subprocess.PIPE,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          cwd="/", start_new_session=True,
                          env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "HOME": "/root",
                               "LANG": "C", "DOCKER_HOST": "unix:///var/run/docker.sock"}) as proc:
        try:
            proc.communicate(input=data, timeout=300)
        except subprocess.TimeoutExpired:
            try: os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError: pass
            try: proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try: os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError: pass
                proc.wait()
            raise RuntimeError("Password helper timed out")
        if proc.returncode:
            raise RuntimeError("Password helper failed")


def prepare_worker_ready():
    """Only the fixed reviewed systemd unit may perform remote preparation."""
    try:
        if digest(safe_read(PREPARE_UNIT))!=PREPARE_UNIT_SHA:
            return False
        # The file is a separate root opt-in for this exact device; a local-only
        # approval or missing file must not start a privileged worker.
        approval=json.loads(local_private_read(PREPARE_APPROVAL,8192))
        if approval.get("remote") is not True:
            return False
        result=command(("/usr/bin/systemctl","show",PREPARE_WORKER,
                        "-p","LoadState","-p","FragmentPath","-p","DropInPaths"),timeout=3)
        props=dict(line.split("=",1) for line in result.stdout.splitlines() if "=" in line)
        return (not result.returncode and props.get("LoadState")=="loaded"
                and props.get("FragmentPath")==str(PREPARE_UNIT) and props.get("DropInPaths")=="")
    except (OSError,ValueError,KeyError,TypeError,AttributeError,subprocess.SubprocessError):
        return False


def prepare_worker_request(payload,timeout=520):
    """Relay one fixed request through the separate host mount namespace worker.

    The agent unit retains its existing read-only system protection. No disk
    mutation or fstab write runs in that sandbox, and no dynamic systemd unit or
    arbitrary command is constructed from request data.
    """
    if not PREPARE_WORKER_LOCK.acquire(blocking=False):
        raise Rejected(409,"Disk preparation worker is already busy")
    try:
        if not prepare_worker_ready():
            raise Rejected(409,"Reviewed preparation worker or exact root approval unavailable")
        info=PREPARE_SPOOL.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid!=0 or info.st_mode & 0o077:
            raise OSError("Untrusted preparation spool")
        req=PREPARE_SPOOL/"disk-preparation-request.json"
        res=PREPARE_SPOOL/"disk-preparation-response.json"
        state=command(("/usr/bin/systemctl","show",PREPARE_WORKER,"-p","ActiveState","--value"),timeout=3)
        if state.returncode or state.stdout.strip() not in ("inactive","failed") or os.path.lexists(req) or os.path.lexists(res):
            raise Rejected(409,"Previous preparation request requires local review")
        request_id=secrets.token_hex(16)
        raw=json.dumps({"request_id":request_id,"payload":payload},separators=(",",":")).encode()
        if len(raw)>2048:
            raise Rejected(400,"Invalid preparation request")
        atomic_file(req,raw)
        # systemd starts a single reviewed oneshot. Timeout/failure is uncertain:
        # never resubmit or discard the spool automatically.
        result=command(("/usr/bin/systemctl","start","--wait",PREPARE_WORKER),timeout=timeout)
        if result.returncode:
            raise Rejected(409,"Preparation worker failed; inspect local state before retrying")
        data=json.loads(local_private_read(res,ADMIN_OUTPUT_LIMIT))
        if (not isinstance(data,dict) or set(data)!={"request_id","reply"}
                or data["request_id"]!=request_id or not isinstance(data["reply"],dict)
                or os.path.lexists(req)):
            raise Rejected(409,"Unverified preparation worker result; inspect local state")
        res.unlink()
        return data["reply"]
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError):
        raise Rejected(409,"Preparation worker result unavailable; inspect before retrying") from None
    finally:
        PREPARE_WORKER_LOCK.release()


def admin_helper_ready(kind):
    if kind not in ADMIN_HELPERS:
        return False
    path, marker = ADMIN_HELPERS[kind]
    try:
        p = Path(path)
        content = safe_read(p)
        st = p.lstat()
        return (st.st_nlink == 1 and bool(st.st_mode & stat.S_IXUSR) and marker in content
                and (kind!="prepare" or prepare_worker_ready()))
    except OSError:
        return False


def admin_helper_argv(kind,payload):
    # The long-running host agent remains read-only for /etc and has no
    # INET/CAP_NET_ADMIN access. Only the two exact web-trial transitions
    # need the root helper to write/verify the private Netplan transaction.
    # PID 1 starts a short, separately constrained one-shot helper. No
    # request fields become command-line arguments, paths or unit properties.
    args=(ADMIN_HELPERS[kind][0],"--stdin")
    if kind=="network" and payload.get("op") in ("web_begin","web_confirm"):
        return ("/usr/bin/systemd-run","--quiet","--wait","--pipe","--collect",
                "--service-type=oneshot","--working-directory=/",
                "--property=TimeoutStartSec=45s","--property=UMask=0077",
                "--property=NoNewPrivileges=yes","--property=ProtectSystem=strict",
                "--property=ReadWritePaths=/etc/netplan",
                "--property=ProtectHome=yes","--property=PrivateTmp=yes",
                "--property=ProtectKernelTunables=yes","--property=ProtectKernelModules=yes",
                "--property=ProtectControlGroups=yes","--property=LockPersonality=yes",
                "--property=RestrictAddressFamilies=AF_UNIX AF_NETLINK AF_INET AF_INET6",
                "--property=CapabilityBoundingSet=CAP_NET_RAW CAP_DAC_OVERRIDE CAP_DAC_READ_SEARCH CAP_FOWNER CAP_CHOWN",
                "--",*args)
    return args


def admin_helper(kind, payload, timeout=16):
    # Fixed executable and argument, bounded stdin/stdout, no arbitrary paths
    # or unfiltered diagnostics from a privileged subprocess.
    if not admin_helper_ready(kind):
        raise Rejected(409, "Reviewed administration helper unavailable")
    if kind=="prepare":
        return prepare_worker_request(payload,timeout=timeout)
    raw = json.dumps(payload, separators=(",", ":")).encode()
    if len(raw) > 2048:
        raise Rejected(400, "Invalid administration request")
    data = bytearray()
    deadline = time.monotonic() + timeout
    argv = admin_helper_argv(kind,payload)
    with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, cwd="/", start_new_session=True,
                          env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "HOME": "/root",
                               "LANG": "C", "DOCKER_HOST": "unix:///var/run/docker.sock"}) as proc:
        try:
            proc.stdin.write(raw)
            proc.stdin.close()
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout, selectors.EVENT_READ)
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not selector.select(remaining):
                        raise TimeoutError()
                    chunk = os.read(proc.stdout.fileno(), min(4096, ADMIN_OUTPUT_LIMIT+1-len(data)))
                    if not chunk:
                        break
                    data.extend(chunk)
                    if len(data) > ADMIN_OUTPUT_LIMIT:
                        raise ValueError()
            remaining = deadline - time.monotonic()
            if remaining <= 0 or proc.wait(timeout=remaining):
                raise ValueError()
            result = json.loads(data)
            if not isinstance(result, dict) or result.get("ok") is not True:
                raise ValueError()
            return result
        except (ValueError, OSError, UnicodeError, TimeoutError, subprocess.TimeoutExpired):
            if proc.poll() is None:
                try: os.killpg(proc.pid, signal.SIGTERM)
                except ProcessLookupError: pass
                try: proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    try: os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError: pass
                    proc.wait()
            raise Rejected(409, "Administration helper did not verify the operation") from None


def admin_text(value, limit=240, nullable=False):
    if value is None and nullable:
        return None
    if not isinstance(value, str) or not 1 <= len(value) <= limit or not value.isprintable():
        raise ValueError("Invalid helper text")
    return value


def admin_bytes(value, nullable=False):
    if value is None and nullable:
        return None
    if type(value) is not int or not 0 <= value <= MAX_BYTES:
        raise ValueError("Invalid helper metric")
    return value


def admin_bool(value):
    if type(value) is not bool:
        raise ValueError("Invalid helper flag")
    return value


def admin_rows(value, limit=128):
    if not isinstance(value, list) or len(value) > limit or any(not isinstance(row, dict) for row in value):
        raise ValueError("Invalid helper inventory")
    return value


def storage_preparation_candidate(row):
    """Read-only detection, never a proof that a disk contains no valuable data."""
    try:
        if (row.get("type")!="disk" or row.get("children") or row.get("ro") is not False
                or row.get("rm") is not False or row.get("fstype") or row.get("uuid")
                or any(row.get("mountpoints") or []) or type(row.get("size")) is not int
                or not 512*1024**2 <= row["size"] <= MAX_BYTES):
            return None
        device=admin_text(row["path"],128)
        if not re.fullmatch(r"/dev/[A-Za-z0-9._-]+",device):
            return None
        info=os.stat(device)
        if not stat.S_ISBLK(info.st_mode):
            return None
        if row.get("maj:min")!=f"{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}":
            return None
        aliases=[]
        for path in Path("/dev/disk/by-id").glob("*"):
            if (path.is_symlink() and re.fullmatch(r"(?:wwn-|scsi-|nvme-|ata-|virtio-)[A-Za-z0-9._:+-]{1,120}",path.name)
                    and not re.search(r"-part\d+$",path.name)):
                try:
                    other=path.stat()
                    if stat.S_ISBLK(other.st_mode) and info.st_rdev==other.st_rdev:
                        aliases.append(path.name)
                except OSError:
                    continue
        if not aliases:
            return None
        stable=sorted(aliases,key=lambda name:(not name.startswith("wwn-"),name))[0]
        return {"device":device,"size_bytes":row["size"],"identity":stable}
    except (OSError,ValueError,TypeError,KeyError):
        return None


def storage_status_data(reply):
    if reply.get("schema") != 1 or reply.get("ok") is not True:
        raise ValueError("Unsupported storage contract")
    s = reply["status"]
    if not isinstance(s, dict):
        raise ValueError("Invalid storage status")
    v = s.get("volume")
    volume = None
    if v is not None:
        volume = {"device":admin_text(v.get("device"),128,True),
                  **{k:admin_bytes(v.get(k), True) for k in ("filesystem_bytes","device_bytes","used_bytes","available_bytes")},
                  "can_grow":admin_bool(v["can_grow"]),"error":admin_text(v.get("error"),240,True)}
    disks = [{"device":admin_text(row["device"],128),"size_bytes":admin_bytes(row["size_bytes"],True),
              "role":row["role"] if row["role"] in ("system","cache","additional") else "unknown",
              "label":admin_text(row.get("label") or "Unknown",240)}
             for row in admin_rows(s["disks"])]
    # Stable device identifiers stay inside the root helper; the browser never
    # supplies a device path, identifier, or arbitrary executor operation.
    candidates = [{"device":admin_text(row["device"],128),
                   **{k:admin_bytes(row.get(k),True) for k in ("size_bytes","used_bytes","reserve_bytes")}}
                  for row in admin_rows(s["candidates"])]
    operations={}
    for key in ("grow","add","remove","shrink"):
        item=s["operations"][key]
        operations[key]={"supported":admin_bool(item["supported"]) if key=="grow" else False,
                         "available":admin_bool(item["available"]) if key=="grow" and item["supported"] is True else False,
                         "reason":admin_text(item["reason"])}
    if not volume or not volume["can_grow"]:
        operations["grow"]["available"]=False
    preparation=[{"device":admin_text(row["device"],128),
                  "size_bytes":admin_bytes(row["size_bytes"]),
                  "identity":admin_text(row["identity"],128)}
                 for row in admin_rows(s.get("preparation_candidates",[]))]
    return {"volume":volume,"disks":disks,"candidates":candidates,"preparation_candidates":preparation,"candidate_error":admin_text(s.get("candidate_error"),240,True),"operations":operations}


def prepare_disk_fields(row):
    identity=admin_text(row["identity"],128)
    device=admin_text(row["device"],128)
    filesystem=row["filesystem"]
    if (not PREPARE_ID.fullmatch(identity) or re.search(r"-part\d+$",identity)
            or not re.fullmatch(r"/dev/[A-Za-z0-9._-]+",device)
            or filesystem not in ("xfs","ext4")):
        raise ValueError("Invalid spare disk identity")
    size=admin_bytes(row["size_bytes"])
    if size < 512*1024**2:
        raise ValueError("Invalid spare disk size")
    return {"identity":identity,"device":device,"size_bytes":size,"filesystem":filesystem}


def prepare_disk_status_data(reply):
    if reply.get("schema")!=1 or reply.get("ok") is not True:
        raise ValueError("Invalid preparation status")
    row=reply["status"]
    available=admin_bool(row["available"])
    status={"available":available,"reason":admin_text(row["reason"],240)}
    return status|prepare_disk_fields(row) if available else status


def prepare_disk_preview_data(reply):
    if reply.get("schema")!=1 or reply.get("ok") is not True:
        raise ValueError("Invalid preparation preview")
    row=reply["preview"]
    fields=prepare_disk_fields(row)
    if (row["action"]!="prepare-disk" or not isinstance(row.get("token"),str)
            or not HEX64.fullmatch(row["token"]) or row["confirmation"]!="PREPARE "+fields["identity"]
            or type(row["expires_in"]) is not int or not 1<=row["expires_in"]<=120):
        raise ValueError("Invalid preparation confirmation")
    return fields|{"action":"prepare-disk","token":row["token"],"confirmation":row["confirmation"],"expires_in":row["expires_in"]}


def prepare_disk_result_data(reply,plan):
    if reply.get("schema")!=1 or reply.get("ok") is not True:
        raise ValueError("Invalid preparation result")
    row=reply["result"]
    uuid=row["uuid"]
    if (not isinstance(uuid,str) or not UUID.fullmatch(uuid) or row["filesystem"]!=plan["filesystem"]
            or row["mount"]!="/mnt/xcache-prepared/"+uuid
            or row["verified"] is not True or row["cache_enrolled"] is not False):
        raise ValueError("Separate mount was not verified")
    return {"verified":True,"cache_enrolled":False,"filesystem":row["filesystem"],"mount":row["mount"]}


def storage_preview_data(reply):
    if reply.get("schema") != 1 or reply.get("ok") is not True:
        raise ValueError("Unsupported storage contract")
    p=reply["preview"]
    if p["action"]!="grow" or not isinstance(p["token"],str) or not HEX64.fullmatch(p["token"]):
        raise ValueError("Invalid growth preview")
    if not isinstance(p["confirmation"],str) or not GROW_CONFIRMATION.fullmatch(p["confirmation"]):
        raise ValueError("Invalid growth confirmation")
    result={"action":"grow","token":p["token"],"confirmation":p["confirmation"],
            "device":admin_text(p["device"],128),"filesystem_bytes":admin_bytes(p["filesystem_bytes"]),
            "device_bytes":admin_bytes(p["device_bytes"]),"added_bytes":admin_bytes(p["added_bytes"]),
            "warning":admin_text(p["warning"],600)}
    expires=p["expires_in"]
    if type(expires) is not int or not 1<=expires<=300:
        raise ValueError("Invalid preview expiry")
    if result["added_bytes"]<=0 or result["device_bytes"]<=result["filesystem_bytes"]:
        raise ValueError("Growth not available")
    result["expires_in"]=min(120,expires)
    return result


def storage_result_data(reply, plan):
    if reply.get("schema") != 1 or reply.get("ok") is not True:
        raise ValueError("Unsupported storage contract")
    r=reply["result"]
    result={"action":"grow","filesystem_bytes":admin_bytes(r["filesystem_bytes"]),
            "device_bytes":admin_bytes(r["device_bytes"]),"verified":admin_bool(r["verified"])}
    if (r["action"]!="grow" or not result["verified"] or
            not plan["filesystem_bytes"]<result["filesystem_bytes"]<=result["device_bytes"] or
            result["device_bytes"]!=plan["device_bytes"]):
        raise ValueError("Growth result not verified")
    return result


def network_details(row):
    if not isinstance(row,dict):
        raise ValueError("Invalid network status")
    dns=row.get("dns") or []
    if not isinstance(dns,list) or len(dns)>8:
        raise ValueError("Invalid DNS status")
    return {"mode":row["mode"] if row.get("mode") in ("dhcp","static","unknown") else "unknown",
            "address":admin_text(row.get("address") or None,100,True),
            "gateway":admin_text(row.get("gateway") or None,100,True),
            "dns":[admin_text(value,100) for value in dns]}


def network_status_data(reply):
    if reply.get("ok") is not True:
        raise ValueError("Unsupported network contract")
    d=reply["data"]
    if not isinstance(d,dict):
        raise ValueError("Invalid network status")
    return {"interface":admin_text(d.get("interface") or None,128,True),
            "current":network_details(d["current"]),"configured":network_details(d["configured"]),
            "desired":network_details(d["desired"]) if d.get("desired") is not None else None,
            "supported_apply":admin_bool(d["supported_apply"]),
            "apply_reason":admin_text(d["apply_reason"],600),
            "ipv6_preserved":admin_bool(d["ipv6_preserved"]),"web_apply":admin_bool(d.get("web_apply",False)),
            "web_origin":network_origin(d["web_origin"]) if d.get("web_origin") is not None else None,
            "fingerprint":d["fingerprint"] if isinstance(d.get("fingerprint"),str) and HEX64.fullmatch(d["fingerprint"]) else None}


def network_origin(value):
    if not isinstance(value,str):
        raise ValueError("Invalid management origin")
    m=re.fullmatch(r"https://([0-9.]+)(?::([0-9]{1,5}))?",value)
    if not m or str(ipaddress.IPv4Address(m[1]))!=m[1]:
        raise ValueError("Invalid management origin")
    if m[2] is not None and (not 1<=int(m[2])<=65535 or int(m[2])==443 or str(int(m[2]))!=m[2]):
        raise ValueError("Invalid management port")
    return value


def network_trial_data(reply):
    if reply.get("ok") is not True:
        raise ValueError("Invalid network trial")
    d=reply["data"]
    if d.get("state") in ("none","confirmed") and set(d)=={"state"}:
        return {"state":d["state"]}
    if d.get("state") not in ("queued","awaiting_confirmation") or not {"state","origin","expires_in"}<=set(d)<={"state","origin","expires_in","token"}:
        raise ValueError("Invalid network trial")
    if type(d["expires_in"]) is not int or not 0<=d["expires_in"]<=180:
        raise ValueError("Invalid trial expiry")
    result={"state":d["state"],"origin":network_origin(d["origin"]),"expires_in":d["expires_in"]}
    if "token" in d:
        if d["state"]!="awaiting_confirmation" or not isinstance(d["token"],str) or not HEX64.fullmatch(d["token"]):
            raise ValueError("Invalid network confirmation")
        result["token"]=d["token"]
    return result


def network_preview_request(fields):
    mode=fields.get("mode")
    if mode=="dhcp" and set(fields) in ({"mode"},{"mode","dns"}):
        dns=fields.get("dns",[])
        if not isinstance(dns,list) or len(dns)>4 or any(not isinstance(v,str) or len(v)>64 for v in dns):
            raise Rejected(400,"Invalid DNS addresses")
        try: return {"op":"preview","mode":"dhcp",**({"dns":[str(ipaddress.ip_address(v)) for v in dns]} if dns else {})}
        except ValueError: raise Rejected(400,"Invalid DNS addresses") from None
    if mode!="static" or set(fields)!={"mode","address","gateway","dns"}:
        raise Rejected(400,"Invalid network preview")
    if not isinstance(fields["address"],str) or not isinstance(fields["gateway"],str):
        raise Rejected(400,"Invalid network preview")
    dns=fields["dns"]
    if not isinstance(dns,list) or not 1<=len(dns)<=4 or any(not isinstance(v,str) or len(v)>64 for v in dns):
        raise Rejected(400,"Invalid DNS addresses")
    try:
        if len(fields["address"])>64 or "/" not in fields["address"] or len(fields["gateway"])>64:
            raise ValueError()
        address=ipaddress.IPv4Interface(fields["address"])
        gateway=ipaddress.IPv4Address(fields["gateway"])
        if gateway not in address.network or gateway==address.ip:
            raise ValueError()
        servers=[str(ipaddress.ip_address(v)) for v in dns]
    except ValueError:
        raise Rejected(400,"Invalid network preview") from None
    return {"op":"preview","mode":"static","address":str(address),"gateway":str(gateway),"dns":servers}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def manifest_signature(manifest, key):
    fields = {k: v for k, v in manifest.items() if k != "signature"}
    return hmac.new(key, json.dumps(fields, sort_keys=True, separators=(",", ":")).encode(),
                    hashlib.sha256).hexdigest()


def local_private_read(path, limit=BACKUP_LIMIT):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        st = os.fstat(fd)
        if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid()
                or st.st_mode & 0o077 or st.st_size > limit):
            raise OSError("Untrusted private archive")
        with os.fdopen(fd, "rb", closefd=False) as f:
            data = f.read(limit + 1)
        if len(data) > limit:
            raise OSError("Private archive too large")
        return data
    finally:
        os.close(fd)


def atomic_file(path, data, mode=0o600):
    """Atomic replacement within an already trusted parent directory."""
    path = Path(path)
    fd, temp = tempfile.mkstemp(prefix=".xcache-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            if os.geteuid() == 0:
                os.fchown(f.fileno(), 0, 0)
            os.fchmod(f.fileno(), mode)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
        fd = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def trusted_restore_write(path, data):
    path = Path(path)
    if str(path) not in RESTORE_PATHS:
        raise OSError("Restore target not allowed")
    for parent in path.parents:
        st = parent.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o022:
            raise OSError("Untrusted restore parent")
    try:
        safe_read(path)
    except FileNotFoundError:
        pass
    if data is None:
        path.unlink(missing_ok=True)
        fd = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    else:
        atomic_file(path, data, 0o600)


def validate_archive(raw, job_id, key, paths=BACKUP_PATHS):
    """No extraction. Only exact names and bounded regular entries."""
    legacy_names = {p.lstrip("/"): p for p in paths}
    branded_names = {ARCHIVE_NAMES[p]: p for p in paths}
    allowed = set(legacy_names) | set(branded_names)
    if not 4 <= len(raw) <= BACKUP_LIMIT:
        raise ValueError("Invalid archive size")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        infos = z.infolist()
        names = {i.filename for i in infos}
        if (len(infos) != len(names) or len(infos) > len(paths)+1
                or "manifest.json" not in names or not names <= allowed | {"manifest.json"}):
            raise ValueError("Invalid archive entries")
        if sum(i.file_size for i in infos) > BACKUP_LIMIT:
            raise ValueError("Expanded archive too large")
        entries = {}
        for i in infos:
            if (i.is_dir() or stat.S_IFMT(i.external_attr >> 16) not in (0, stat.S_IFREG)
                    or i.flag_bits & 1 or i.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                raise ValueError("Invalid archive member")
            with z.open(i) as f:
                data = f.read(i.file_size+1)
            if len(data) != i.file_size:
                raise ValueError("Invalid archive member size")
            entries[i.filename] = data
    manifest = json.loads(entries.pop("manifest.json"))
    fields = {"schema", "id", "created_at", "files", "missing", "scope"}
    if not isinstance(manifest, dict) or type(manifest.get("schema")) is not int or manifest["schema"] not in (1, 2):
        raise ValueError("Invalid manifest")
    signed = manifest["schema"] == 2
    known = branded_names if signed else legacy_names
    allowed = set(known)
    if set(manifest) != fields | ({"signature"} if signed else set()) or manifest["id"] != job_id:
        raise ValueError("Invalid manifest ID or fields")
    if manifest["scope"] != "configuration only; not a data or secrets backup":
        raise ValueError("Invalid manifest scope")
    if (not isinstance(manifest["missing"], list)
            or any(not isinstance(p, str) or (p if signed else p.lstrip("/")) not in allowed
                   or (not signed and p != "/"+p.lstrip("/")) for p in manifest["missing"])
            or len(set(manifest["missing"])) != len(manifest["missing"])
            or set(entries) & {p if signed else p.lstrip("/") for p in manifest["missing"]}
            or set(entries) | {p if signed else p.lstrip("/") for p in manifest["missing"]} != allowed
            or manifest["files"] != {p: digest(data) for p, data in entries.items()}):
        raise ValueError("Invalid manifest entries or checksums")
    if signed and (not isinstance(manifest["signature"], str)
                   or not hmac.compare_digest(manifest["signature"], manifest_signature(manifest, key))):
        raise ValueError("Invalid backup signature")
    return {known[name]: data for name, data in entries.items()}, signed


# Read-only update inventory, based exclusively on local host information.
# Never refresh apt indexes, resolve registry tags remotely, pull or apply updates.
UPDATE_IMAGE_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,255}\Z")
UPDATE_IMAGE_ID = re.compile(r"sha256:[a-f0-9]{64}\Z")
UPDATE_PACKAGE = re.compile(r"([a-z0-9][a-z0-9+.-]{0,127})/[^\s]+(?:\s+)(\S+)\s+(\S+)\s+\[upgradable from: (\S+)\]\s*\Z")
UPDATE_REVISION = re.compile(r"[a-f0-9]{7,64}\Z")
UPDATE_DIGEST = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/+-]{0,255}@sha256:[a-f0-9]{64}\Z")

def cached_package_index_timestamp():
    # mtime of the most recently stored package list, not proof of freshness.
    times = []
    try:
        for path in Path("/var/lib/apt/lists").glob("*_Packages*"):
            if path.is_file() and not path.is_symlink():
                times.append(path.stat().st_mtime)
    except OSError:
        return None
    return max(times) if times else None

KERNEL_PACKAGE=re.compile(r"^(?:linux-(?:image|modules|headers|generic|virtual|lowlatency|hwe|aws|azure|gcp|oracle|oem|restricted|signed|cloud-tools|tools|buildinfo|kvm|rt|raspi)(?:-|$)|(?:bpftool|linux-libc-dev|linux-perf)(?::[a-z0-9-]+)?$|linux-main-modules-(?:zfs|v4l2loopback)-[0-9][A-Za-z0-9.+-]{1,100}(?::[a-z0-9-]+)?$)")
KERNEL_RELEASE=re.compile(r"[A-Za-z0-9._+~:-]{1,128}\Z")

def kernel_inventory(runner):
    out={"running":None,"installed_images":None,"candidate_count":None,"candidates":[],
         "candidate_state":"unavailable","reboot_required":None,"kernel_reboot_requested":None,
         "apply_supported":False}
    try:
        r=runner(("/usr/bin/uname","-r"),timeout=1)
        if r.returncode==0 and KERNEL_RELEASE.fullmatch(r.stdout.strip()):
            out["running"]=r.stdout.strip()
    except Exception:
        pass
    try:
        r=runner(("/usr/bin/dpkg-query","-W","-f=${db:Status-Status}\\t${Package}\\t${Version}\\n","linux-image-*"),timeout=2)
        if r.returncode in (0,1) and len(r.stdout)<=65536:
            items=[]
            for line in r.stdout.splitlines():
                parts=line.split("\t")
                if len(parts)==3 and parts[0]=="installed" and re.fullmatch(r"linux-image-(?:unsigned-)?[0-9][A-Za-z0-9.+~:-]{1,120}",parts[1]) and KERNEL_RELEASE.fullmatch(parts[2]):
                    name=parts[1]
                    release=name.removeprefix("linux-image-").removeprefix("unsigned-")
                    items.append({"package":name,"version":parts[2],"running":release==out["running"]})
            out["installed_images"]=items[:30]
    except Exception:
        pass
    try:
        r=runner(("/usr/bin/test","-e","/run/reboot-required"),timeout=1)
        if r.returncode in (0,1):
            out["reboot_required"]=r.returncode==0
        if out["reboot_required"]:
            r=runner(("/usr/bin/cat","/run/reboot-required.pkgs"),timeout=1)
            if r.returncode==0 and len(r.stdout)<=8192:
                out["kernel_reboot_requested"]=any(KERNEL_PACKAGE.match(x.strip()) for x in r.stdout.splitlines())
        elif out["reboot_required"] is False:
            out["kernel_reboot_requested"]=False
    except Exception:
        pass
    return out


def product_release_identity(runner):
    rows=[]
    for name in ("lancache-analytics-backend-1","lancache-analytics-frontend-1"):
        revision=None
        ident=None
        try:
            r=runner(("/usr/bin/docker","container","inspect","--format","{{json .Image}}",name),timeout=2)
            ident=json.loads(r.stdout.strip()) if not r.returncode else None
            if isinstance(ident,str) and UPDATE_IMAGE_ID.fullmatch(ident):
                r=runner(("/usr/bin/docker","image","inspect","--format",'{{json (index .Config.Labels "org.opencontainers.image.revision")}}',ident),timeout=2)
                rev=json.loads(r.stdout.strip()) if not r.returncode else None
                if isinstance(rev,str) and UPDATE_REVISION.fullmatch(rev):
                    revision=rev
        except Exception:
            pass
        rows.append({"name":name,"running":{"revision":revision,"id":ident if isinstance(ident,str) and UPDATE_IMAGE_ID.fullmatch(ident) else None}})
    return {"containers":rows}


def update_inventory(runner, now=time.time, index_timestamp=cached_package_index_timestamp):
    # Stay below the relay socket timeout even if all local probes hang.
    deadline = time.monotonic() + 16
    original_runner = runner
    def runner(argv, timeout):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Update inventory deadline")
        return original_runner(argv, timeout=min(timeout, remaining))
    os_release = None
    try:
        result = runner(("/usr/bin/cat", "/etc/os-release"), timeout=1)
        if result.returncode == 0:
            fields = {}
            for line in result.stdout.splitlines():
                key, sep, value = line.partition("=")
                if sep and key in ("PRETTY_NAME", "VERSION_ID", "ID"):
                    clean = value.strip().strip('"').strip("'")
                    if len(clean) <= 120 and clean.isprintable():
                        fields[key] = clean
            if fields.get("ID"):
                os_release = fields
    except Exception:
        pass
    kernel=kernel_inventory(runner)
    packages = {"state": "unavailable", "count": None, "items": [], "index_timestamp": None}
    try:
        stamp = index_timestamp()
        packages["index_timestamp"] = stamp
        if stamp is not None:
            result = runner(("/usr/bin/apt", "list", "--upgradable"), timeout=4)
            if result.returncode == 0:
                rows = []
                unparsed = False
                for line in result.stdout.splitlines():
                    if not line.strip() or line.startswith("Listing"):
                        continue
                    m = UPDATE_PACKAGE.fullmatch(line)
                    if m is None or any(len(v) > 160 or not v.isprintable() for v in m.groups()):
                        unparsed = True
                        continue
                    name, candidate, arch, installed = m.groups()
                    rows.append({"package": name, "installed": installed, "candidate": candidate, "architecture": arch})
                kernel_rows=[row for row in rows if KERNEL_PACKAGE.match(row["package"])]
                os_rows=[row for row in rows if not KERNEL_PACKAGE.match(row["package"])]
                state="partial" if unparsed else "cached"
                packages.update(state=state,count=len(os_rows),items=os_rows[:100])
                kernel.update(candidate_state=state,candidate_count=len(kernel_rows),
                              candidates=sorted(kernel_rows,key=lambda row:(not row["package"].startswith("linux-image"),row["package"]))[:40],
                              index_timestamp=stamp)
    except Exception:
        pass
    containers = []
    def inspect_image(ref):
        # The reference was either a validated local image ID or a validated
        # Config.Image from Docker; inspect does not pull missing images.
        r = runner(("/usr/bin/docker", "image", "inspect", "--format",
                    '{{json .Id}}\t{{json .RepoDigests}}\t{{json (index .Config.Labels "org.opencontainers.image.revision")}}',
                    ref), timeout=1)
        if r.returncode:
            return None
        values = [json.loads(part) for part in r.stdout.strip().split("\t")]
        if len(values) != 3 or not isinstance(values[0], str) or not UPDATE_IMAGE_ID.fullmatch(values[0]):
            return None
        digests = values[1] if isinstance(values[1], list) else []
        revision = values[2]
        return {"id": values[0], "digests": [x for x in digests if isinstance(x,str) and UPDATE_DIGEST.fullmatch(x)][:8],
                "revision": revision if isinstance(revision,str) and UPDATE_REVISION.fullmatch(revision) else None}
    for name in CONTAINERS:
        row = {"name": name, "state": "unavailable", "configured": None, "running": None,
               "local_candidate": None}
        try:
            result = runner(("/usr/bin/docker", "container", "inspect", "--format",
                             '{{json .Config.Image}}\t{{json .Image}}', name), timeout=1)
            if result.returncode == 0:
                ref, current = [json.loads(part) for part in result.stdout.strip().split("\t")]
                if (isinstance(ref,str) and UPDATE_IMAGE_REF.fullmatch(ref)
                        and isinstance(current,str) and UPDATE_IMAGE_ID.fullmatch(current)):
                    row.update(configured=ref, running={"id": current, "digests": [], "revision": None})
                    # The immutable current ID is useful even if image metadata
                    # has disappeared; the mutable tag is only a local candidate.
                    try:
                        observed = inspect_image(current)
                        if observed and observed["id"] == current:
                            row["running"] = observed
                    except Exception:
                        pass
                    try:
                        row["local_candidate"] = inspect_image(ref)
                    except Exception:
                        pass
                    row["state"] = ("local-different" if row["local_candidate"]["id"] != current else "local-same"
                                    ) if row["local_candidate"] else "local-unknown"
        except Exception:
            pass
        containers.append(row)
    return {"observed_at": now(), "os": os_release, "packages": packages, "kernel":kernel, "containers": containers,
            "remote_images_checked": False, "release_checked": False, "apply_supported": False}

# Fixed opt-in unit: only refresh signed APT indexes, never install packages.
UPDATE_UNIT = "xcache-apt-refresh.service"
UPDATE_UNIT_FILE = "/etc/systemd/system/" + UPDATE_UNIT
UPDATE_CONF_FILE = "/etc/xcache/apt-refresh.conf"
UPDATE_UNIT_BYTES = "[Unit]\nDescription=XCache operator-confirmed package index refresh (no package installation)\nBindsTo=xcache-ops.service\nAfter=xcache-ops.service\n\n[Service]\nType=oneshot\nUMask=0022\nTimeoutStartSec=180\nExecStart=/usr/bin/apt-get -c /etc/xcache/apt-refresh.conf -o APT::Update::Error-Mode=any update\nProtectSystem=strict\nReadWritePaths=/var/lib/apt/lists /var/cache/apt\nProtectHome=yes\nPrivateTmp=yes\nNoNewPrivileges=yes\nProtectKernelTunables=yes\nProtectKernelModules=yes\nProtectControlGroups=yes\nRestrictAddressFamilies=AF_UNIX AF_INET AF_INET6 AF_NETLINK\nInaccessiblePaths=-/run/systemd/private -/run/dbus/system_bus_socket\nCapabilityBoundingSet=~CAP_SYS_ADMIN CAP_SYS_BOOT CAP_NET_ADMIN CAP_NET_RAW\n".encode()
UPDATE_CONF_BYTES = "// XCache dedicated index refresh: no update hooks or package actions.\n#clear APT::Update::Pre-Invoke;\n#clear APT::Update::Post-Invoke;\n#clear APT::Update::Post-Invoke-Success;\nAcquire::AllowInsecureRepositories \"false\";\nAcquire::AllowDowngradeToInsecureRepositories \"false\";\nAPT::Get::AllowUnauthenticated \"false\";\nAcquire::Retries \"1\";\nAcquire::http::Timeout \"25\";\nAcquire::https::Timeout \"25\";\n".encode()
UPDATE_REFRESH = ("/usr/bin/systemctl", "start", UPDATE_UNIT)
UPDATE_SIMULATE = ("/usr/bin/apt-get", "-s", "upgrade", "--no-remove")
FRONTEND_UPDATE_HELPER = "/usr/local/lib/xcache-ops/frontend-update.py"
FRONTEND_UPDATE_SHA = "2442d5f7d8f09627597df904a4a5f37012a4805b5bb1a91c28a6089eb7757645"
FRONTEND_UPDATE_PHASES = {"preflight","protecting","pulling","replacing","verifying","rolling_back",
                          "completed","rolled_back","failed_before_change","recovery_required"}

def frontend_worker_status(runner):
    try:
        if digest(safe_read(Path(FRONTEND_UPDATE_HELPER))) != FRONTEND_UPDATE_SHA:
            raise ValueError()
        result=runner(("/usr/bin/python3","-I",FRONTEND_UPDATE_HELPER,"--status"),timeout=3)
        if result.returncode or len(result.stdout)>4096:
            raise ValueError()
        data=json.loads(result.stdout)
        if not isinstance(data,dict) or set(data)!={"supported","plan_sha","job"}:
            raise ValueError()
        token=data["plan_sha"]
        supported=data["supported"] is True and isinstance(token,str) and HEX64.fullmatch(token)
        job=data["job"]
        if (not isinstance(job,dict) or set(job)!={"id","phase"} or
                not isinstance(job["id"],str) or not IDENT.fullmatch(job["id"]) or
                job["phase"] not in FRONTEND_UPDATE_PHASES):
            job=None
        return {"supported":bool(supported),"plan_sha":token if supported else None,"job":job}
    except Exception:
        return {"supported":False,"plan_sha":None,"job":None}




def maintenance_lock(state,create=False):
    """Fixed root-owned shared lock; no worker keeps it while starting another."""
    path=Path(state)/"maintenance.lock"
    parent=path.parent.lstat()
    if not stat.S_ISDIR(parent.st_mode) or parent.st_uid!=os.geteuid() or parent.st_mode&0o077:
        raise OSError("Untrusted maintenance state")
    fd=os.open(path,os.O_RDWR|os.O_NOFOLLOW|os.O_NONBLOCK|(os.O_CREAT if create else 0),0o600)
    try:
        info=os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or info.st_nlink!=1 or info.st_mode&0o077):
            raise OSError("Untrusted maintenance lock")
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        return fd
    except Exception:
        os.close(fd);raise


def maintenance_lock_busy(state):
    try:
        fd=maintenance_lock(state)
    except FileNotFoundError:
        return False
    except Exception:
        return True
    else:
        os.close(fd)
        return False


def durable_web_busy(state,worker,marker):
    job=worker.get("job")
    return (os.path.lexists(Path(state)/marker) and not job) or bool(job and job.get("phase") not in
           {"completed","rolled_back","failed_before_change"})


PRODUCT_UPDATE_HELPER="/usr/local/lib/xcache-ops/product-update.py"
PRODUCT_UPDATE_PROTOCOL="/usr/local/lib/xcache-ops/release_protocol.py"
PRODUCT_UPDATE_SHA="2020208184f2ddeefe9a85bb22c6cdb4756b6cab6947792522bcda363cf5a694"
PRODUCT_PROTOCOL_SHA="3947461114f7aafb921cc30c88413b828fa357eba94273b25d9ebd1649d646c1"

def product_worker_status(runner, bundle=None, prepare=False):
    empty={"supported":False,"plan_sha":None,"candidate_sha":None,"job":None}
    try:
        if (digest(safe_read(Path(PRODUCT_UPDATE_HELPER)))!=PRODUCT_UPDATE_SHA or
                digest(safe_read(Path(PRODUCT_UPDATE_PROTOCOL)))!=PRODUCT_PROTOCOL_SHA):
            return empty
        args=("/usr/bin/python3","-I",PRODUCT_UPDATE_HELPER,"--status") if bundle is None else (
            "/usr/bin/python3","-I",PRODUCT_UPDATE_HELPER,"--channel-prepare" if prepare else "--channel-check",*bundle)
        result=runner(args,timeout=10 if bundle else 4)
        if result.returncode or len(result.stdout)>4096:return empty
        data=json.loads(result.stdout)
        if not isinstance(data,dict) or set(data)!=set(empty):return empty
        token=data["plan_sha"]
        candidate=data["candidate_sha"]
        supported=(data["supported"] is True and ((bundle is not None and not prepare and token is None) or
                   (isinstance(token,str) and HEX64.fullmatch(token))) and isinstance(candidate,str) and HEX64.fullmatch(candidate))
        job=data["job"]
        if (not isinstance(job,dict) or set(job)!={"id","phase"} or
                not isinstance(job["id"],str) or not IDENT.fullmatch(job["id"]) or
                job["phase"] not in FRONTEND_UPDATE_PHASES):
            job=None
        return {"supported":bool(supported),"plan_sha":token if supported else None,
                "candidate_sha":candidate if supported else None,"job":job}
    except Exception:return empty


SERVICE_UPDATE_HELPER = "/usr/local/lib/xcache-ops/service-update.py"
SERVICE_UPDATE_SHA = "8f33d72d8d6da34ef5d14bf353d36947c047cbe706b5a063809f5f4f99418c20"
SERVICE_KINDS = {"cache","collector"}
SERVICE_PHASES = FRONTEND_UPDATE_PHASES
SERVICE_TERMINAL = {"completed","rolled_back","failed_before_change","recovery_required"}


def service_recovery_pending(state):
    """Cheap durable gate for every other mutation; no Docker or catalog reads."""
    try:
        activation=state/"service-update-activation.json"
        if os.path.lexists(activation):
            pending=json.loads(local_private_read(activation,4096))
            kind=pending.get("kind")
            if kind not in SERVICE_KINDS or not IDENT.fullmatch(pending.get("job","")):return True
            marker=state/("service-update-"+kind+".json")
            record=json.loads(local_private_read(marker,32768))
            if (record.get("job")!=pending["job"] or record.get("plan_sha")!=pending.get("plan")
                    or record.get("phase") not in SERVICE_TERMINAL-{"recovery_required"}):return True
            # A matching terminal record is written only after verified final
            # recovery or successful update. Reconcile an agent interruption.
            activation.unlink()
            fd=os.open(state,os.O_DIRECTORY)
            try:os.fsync(fd)
            finally:os.close(fd)
        for k in SERVICE_KINDS:
            marker=state/("service-update-"+k+".json")
            if os.path.lexists(marker):
                r=json.loads(local_private_read(marker,32768))
                if r.get("kind")!=k or r.get("phase") not in SERVICE_TERMINAL-{"recovery_required"}:return True
        return False
    except Exception:return True


def service_worker_status(runner,state=Path("/var/lib/xcache-ops")):
    activation=os.path.lexists(state/"service-update-activation.json")
    rows={k:{"supported":False,"plan_sha":None,"version":None,"job":None,
             "reason":"Once-reviewed enrollment and signed compatible release required"} for k in SERVICE_KINDS}
    busy=activation;recovery=False
    for kind in SERVICE_KINDS:
        marker=state/("service-update-"+kind+".json")
        if not os.path.lexists(marker):continue
        try:
            r=json.loads(local_private_read(marker,32768))
            if r.get("kind")!=kind or not IDENT.fullmatch(r.get("job","")) or r.get("phase") not in SERVICE_PHASES:
                raise ValueError()
            rows[kind]["job"]={"id":r["job"],"phase":r["phase"]}
            busy|=r["phase"] not in SERVICE_TERMINAL
            recovery|=r["phase"]=="recovery_required"
        except Exception:recovery=True
    unavailable={"services":rows,"busy":busy,"recovery_required":recovery or activation}
    try:
        if digest(safe_read(Path(SERVICE_UPDATE_HELPER)))!=SERVICE_UPDATE_SHA:raise ValueError()
        result=runner(("/usr/bin/python3","-I",SERVICE_UPDATE_HELPER,"--status"),timeout=10)
        if result.returncode or len(result.stdout)>8192:raise ValueError()
        data=json.loads(result.stdout)
        if not isinstance(data,dict) or set(data)!={"services","busy","recovery_required"} or set(data["services"])!=SERVICE_KINDS:
            raise ValueError()
        for kind,row in data["services"].items():
            if not isinstance(row,dict) or set(row)!={"supported","plan_sha","version","job","reason"}:raise ValueError()
            supported=row["supported"] is True and isinstance(row["plan_sha"],str) and HEX64.fullmatch(row["plan_sha"]) and isinstance(row["version"],str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,47}",row["version"])
            job=row["job"]
            if not isinstance(job,dict) or set(job)!={"id","phase"} or not isinstance(job["id"],str) or not IDENT.fullmatch(job["id"]) or job["phase"] not in SERVICE_PHASES:job=rows[kind]["job"]
            rows[kind]={"supported":bool(supported),"plan_sha":row["plan_sha"] if supported else None,
                        "version":row["version"] if supported else None,"job":job,
                        "reason":"Signed compatible release available; service continuity will be revalidated" if supported else "Once-reviewed enrollment and signed compatible release required"}
        return {"services":rows,"busy":busy or data["busy"] is True,
                "recovery_required":recovery or data["recovery_required"] is True}
    except Exception:return unavailable


def service_worker_command(kind,plan,job):
    if kind not in SERVICE_KINDS or not isinstance(plan,str) or not HEX64.fullmatch(plan) or not isinstance(job,str) or not IDENT.fullmatch(job):
        raise ValueError("Invalid reviewed service identity")
    # PID 1 starts only the exact root-owned worker outside the web agent's
    # read-only sandbox. No browser strings become paths or systemd properties.
    return ("/usr/bin/systemd-run","--quiet","--wait","--collect","--unit=xcache-service-update",
            "--service-type=oneshot","--working-directory=/","--property=TimeoutStartSec=1200s",
            "--property=UMask=0077","--property=NoNewPrivileges=yes","--property=ProtectSystem=strict",
            "--property=ReadWritePaths=/opt/lancache /opt/xcache-analytics/analytics /var/lib/xcache-ops",
            "--property=ProtectHome=yes","--property=PrivateTmp=yes","--property=ProtectKernelTunables=yes",
            "--property=ProtectKernelModules=yes","--property=ProtectControlGroups=yes","--property=LockPersonality=yes",
            "--property=RestrictAddressFamilies=AF_UNIX AF_NETLINK AF_INET AF_INET6",
            "--property=CapabilityBoundingSet=CAP_NET_ADMIN CAP_DAC_OVERRIDE CAP_DAC_READ_SEARCH CAP_FOWNER CAP_CHOWN","--",
            "/usr/bin/python3","-I",SERVICE_UPDATE_HELPER,"--apply",kind,plan,job)


OS_UPGRADE_HELPER = "/usr/local/lib/xcache-ops/os-upgrade.py"
OS_UPGRADE_UNIT = "xcache-os-upgrade.service"
OS_UPGRADE_UNIT_FILE = "/etc/systemd/system/" + OS_UPGRADE_UNIT
OS_UPGRADE_HELPER_SHA = "8ab1a5efdba6743a1fa1fc9183e560749e15747c871951a18ccf10815905cd97"
OS_UPGRADE_UNIT_SHA = "65f651a6c1bc44b76cedb03f81da36e48ac0fa1232f23aa431878065196a5e96"
OS_UPGRADE_START = ("/usr/bin/systemctl", "start", OS_UPGRADE_UNIT)
OS_PHASES = {"verifying","simulating","applying","verifying-result","completed","refused","recovery-required"}
OS_ACTIVE_PHASES = {"verifying","simulating","applying","verifying-result"}
OS_PACKAGE = re.compile(r"[a-z0-9][a-z0-9+.-]{1,127}\Z")
OS_VERSION = re.compile(r"[0-9][A-Za-z0-9.+:~\-]{0,127}\Z")
OS_ARCH = re.compile(r"[a-z0-9][a-z0-9-]{0,31}\Z")

def os_worker_status(runner):
    """Report only the pinned fixed worker, strict fields and observed state."""
    marker=os.path.lexists("/var/lib/xcache-os-upgrade/active.json")
    activation=Path("/var/lib/xcache-ops/os-upgrade-activation.json")
    try:
        age=time.time()-activation.lstat().st_mtime
        pending=True
        stale=age>120 or age<0
    except FileNotFoundError:
        pending=stale=False
    except OSError:
        pending=stale=True
    unavailable={"supported":False,"plan_sha":None,"packages":[],"expires":None,
                 "job":None,"busy":marker or pending,"recovery_required":marker or stale}
    try:
        # Never invoke a worker or systemd if the independently installed fixed
        # files are absent or modified. No broadening of the web-agent sandbox.
        if (digest(safe_read(Path(OS_UPGRADE_HELPER))) != OS_UPGRADE_HELPER_SHA or
                digest(safe_read(Path(OS_UPGRADE_UNIT_FILE))) != OS_UPGRADE_UNIT_SHA):
            return unavailable
        result=runner(("/usr/bin/systemctl","show",OS_UPGRADE_UNIT,"-p","LoadState",
                       "-p","FragmentPath","-p","DropInPaths","-p","ActiveState"),timeout=2)
        fields=dict(line.split("=",1) for line in result.stdout.splitlines())
        if (result.returncode or set(fields)!={"LoadState","FragmentPath","DropInPaths","ActiveState"} or
                fields["LoadState"]!="loaded" or fields["FragmentPath"]!=OS_UPGRADE_UNIT_FILE or
                fields["DropInPaths"]!=""):
            return unavailable
        unit_active=fields["ActiveState"] in {"activating","active","deactivating","reloading"}
        result=runner(("/usr/bin/python3","-I",OS_UPGRADE_HELPER,"--status"),timeout=3)
        if result.returncode or len(result.stdout)>16384:
            return {**unavailable,"busy":unit_active or pending,"recovery_required":True}
        data=json.loads(result.stdout)
        if not isinstance(data,dict) or set(data)!={"supported","plan_sha","package_count","expires",
                                                  "packages","job","requires_external_recovery"} or data["requires_external_recovery"] is not True:
            return {**unavailable,"busy":unit_active or pending,"recovery_required":True}
        job=data["job"]
        if job is not None:
            if (not isinstance(job,dict) or not isinstance(job.get("id"),str) or not IDENT.fullmatch(job["id"])
                    or job.get("phase") not in OS_PHASES or type(job.get("updated_at")) is not int):
                return {**unavailable,"busy":unit_active or pending,"recovery_required":True}
            phase=job["phase"]
            if phase=="completed" and not (job.get("verified") is True and job.get("percent")==100):
                phase="recovery-required"
            if phase in OS_ACTIVE_PHASES and not unit_active:
                phase="recovery-required"
            job={"id":job["id"],"phase":phase,"percent":100 if phase=="completed" else None,
                 "updated_at":job["updated_at"]}
        recovery=bool(job and job["phase"]=="recovery-required") or (marker and not unit_active) or stale
        packages=data["packages"]
        if (not isinstance(packages,list) or len(packages)>25 or type(data["package_count"]) is not int
                or data["package_count"]!=len(packages)):
            return {**unavailable,"busy":unit_active or pending,"recovery_required":recovery}
        for item in packages:
            if (not isinstance(item,dict) or set(item)!={"name","from","to","arch"} or
                    not all(isinstance(item[k],str) for k in item) or not OS_PACKAGE.fullmatch(item["name"]) or
                    not OS_VERSION.fullmatch(item["from"]) or not OS_VERSION.fullmatch(item["to"]) or
                    not OS_ARCH.fullmatch(item["arch"])):
                return {**unavailable,"busy":unit_active or pending,"recovery_required":recovery}
        supported=(data["supported"] is True and not unit_active and not pending and not recovery and
                   fields["ActiveState"]=="inactive" and isinstance(data["plan_sha"],str) and
                   HEX64.fullmatch(data["plan_sha"]) and type(data["expires"]) is int and bool(packages))
        return {"supported":bool(supported),"plan_sha":data["plan_sha"] if supported else None,
                "packages":packages if supported else [],"expires":data["expires"] if supported else None,
                "job":job,"busy":unit_active or pending,"recovery_required":recovery}
    except Exception:
        return unavailable


POLICY_UPDATE_HELPER="/usr/local/lib/xcache-ops/os-policy-update.py"
POLICY_UPDATE_HELPER_SHA="62f03a2bc8c56ba8cf8b3548088e0e4e151af71f84707835affe1fbd89fff843"
POLICY_UPDATE_UNITS={
    ("routine","prepare"):("xcache-os-policy-routine.service","d993c088984f948fb49043793bcb3d8f4c4326795c740b7e7b2cc12b574ac74d"),
    ("kernel","prepare"):("xcache-os-policy-kernel.service","e2ceaaa8f964b59e17fd6ac5b69de69bf1f33cab7d3a90d5043b3d58ef3b4df6"),
    ("routine","apply"):("xcache-os-policy-apply.service","e18fcfe4507f23cf1e14a48e18b4a154fb5ce77394fd306f76ade505701682bd"),
    ("kernel","apply"):("xcache-os-policy-apply.service","e18fcfe4507f23cf1e14a48e18b4a154fb5ce77394fd306f76ade505701682bd")}
POLICY_PHASES={"checking","reviewing","downloading","verifying","simulating","applying",
               "verifying-result","completed","refused","recovery-required"}
POLICY_ACTIVE=POLICY_PHASES-{"completed","refused","recovery-required"}

def policy_worker_status(runner):
    marker=os.path.lexists("/var/lib/xcache-policy-update/active.json")
    activation=Path("/var/lib/xcache-ops/os-policy-activation.json")
    try:
        age=time.time()-activation.lstat().st_mtime
        pending=True;stale=age>120 or age<0
    except FileNotFoundError:
        pending=stale=False
    except OSError:
        pending=stale=True
    unavailable={"supported":False,"kernel_supported":False,"policy_sha":None,"plans":{},
                 "job":None,"busy":marker or pending,"recovery_required":marker or stale}
    busy=False
    try:
        if (digest(safe_read(Path(POLICY_UPDATE_HELPER)))!=POLICY_UPDATE_HELPER_SHA or
                digest(safe_read(Path(OS_UPGRADE_HELPER)))!=OS_UPGRADE_HELPER_SHA):
            return unavailable
        busy=False;loaded=True
        for unit,pin in set(POLICY_UPDATE_UNITS.values()):
            path="/etc/systemd/system/"+unit
            if digest(safe_read(Path(path)))!=pin:
                return unavailable
            r=runner(("/usr/bin/systemctl","show",unit,"-p","LoadState","-p","FragmentPath",
                      "-p","DropInPaths","-p","NeedDaemonReload","-p","ActiveState"),timeout=2)
            fields=dict(line.split("=",1) for line in r.stdout.splitlines())
            if (r.returncode or set(fields)!={"LoadState","FragmentPath","DropInPaths","NeedDaemonReload","ActiveState"}
                    or fields["LoadState"]!="loaded" or fields["FragmentPath"]!=path
                    or fields["DropInPaths"]!="" or fields["NeedDaemonReload"]!="no"):
                return unavailable
            busy|=fields["ActiveState"] in {"activating","active","deactivating","reloading"}
            loaded &= fields["ActiveState"] in {"inactive","failed","active","activating","deactivating","reloading"}
        r=runner(("/usr/bin/python3","-I",POLICY_UPDATE_HELPER,"--status"),timeout=3)
        if r.returncode or len(r.stdout)>512*1024:
            return {**unavailable,"busy":busy or pending,"recovery_required":True}
        d=json.loads(r.stdout)
        if not isinstance(d,dict) or set(d)!={"supported","kernel_supported","policy_sha","plans","job","recovery_required"}:
            return {**unavailable,"busy":busy or pending,"recovery_required":True}
        job=d["job"]; recovery=d["recovery_required"] is True and not busy or stale or (marker and not busy)
        if job is not None:
            if (not isinstance(job,dict) or not isinstance(job.get("id"),str) or not IDENT.fullmatch(job["id"])
                    or job.get("kind") not in {"routine","kernel"} or job.get("action") not in {"prepare","apply"}
                    or job.get("phase") not in POLICY_PHASES or type(job.get("updated_at")) is not int):
                return {**unavailable,"busy":busy or pending,"recovery_required":True}
            phase=job["phase"]
            if phase=="completed" and not(job.get("verified") is True and job.get("percent")==100):
                phase="recovery-required"
            if phase in POLICY_ACTIVE and not busy:
                phase="recovery-required" if job["action"]=="apply" else "refused"
            recovery|=phase=="recovery-required"
            safe={"id":job["id"],"kind":job["kind"],"action":job["action"],"phase":phase,
                  "percent":100 if phase=="completed" else None,"updated_at":job["updated_at"],
                  "reboot_required":phase=="completed" and job["action"]=="apply" and job["kind"]=="kernel" and job.get("reboot_required") is True}
            for k in ("package_count","deferred"):
                if type(job.get(k)) is int and 0<=job[k]<=10000:safe[k]=job[k]
            job=safe
        plans=d["plans"]
        if not isinstance(plans,dict) or not set(plans)<={"routine","kernel"}:
            return {**unavailable,"busy":busy or pending,"recovery_required":recovery}
        for kind,p in plans.items():
            if (not isinstance(p,dict) or set(p)!={"pin","count","expires","items","deferred"}
                    or not isinstance(p["pin"],str) or not HEX64.fullmatch(p["pin"]) or
                    type(p["count"]) is not int or not 1<=p["count"]<=1000 or
                    type(p["deferred"]) is not int or not 0<=p["deferred"]<=10000 or type(p["expires"]) is not int
                    or not isinstance(p["items"],list) or len(p["items"])!=p["count"]):
                return {**unavailable,"busy":busy or pending,"recovery_required":recovery}
            for item in p["items"]:
                if (not isinstance(item,dict) or set(item)!={"name","arch","from","to"} or
                        not all(isinstance(item[k],str) for k in ("name","arch","to")) or
                        not OS_PACKAGE.fullmatch(item["name"]) or not OS_ARCH.fullmatch(item["arch"]) or
                        not OS_VERSION.fullmatch(item["to"]) or
                        (item["from"] is not None and (not isinstance(item["from"],str) or not OS_VERSION.fullmatch(item["from"])))):
                    return {**unavailable,"busy":busy or pending,"recovery_required":recovery}
        supported=(loaded and d["supported"] is True and isinstance(d["policy_sha"],str) and HEX64.fullmatch(d["policy_sha"]))
        return {"supported":bool(supported),"kernel_supported":bool(supported and d["kernel_supported"] is True),
                "policy_sha":d["policy_sha"] if supported else None,"plans":plans if supported else {},
                "job":job,"busy":busy or pending,"recovery_required":bool(recovery)}
    except Exception:
        return {**unavailable,"busy":busy or marker or pending}

PROTECTED_PACKAGE = re.compile(r"^(?:linux(?:-|$)|docker(?:-|\.)|containerd|runc(?:-|$)|systemd|libsystemd|libc6|libc-bin|dbus|iptables|nftables|netplan|openssh|nginx|clickhouse|unbound|xcache|lancache)", re.I)
# APT 3 annotates transient dependency states after Inst records. This is display-only:
# accept exactly one bounded set of package:architecture tokens, never arbitrary suffixes.
UPDATE_INST = re.compile(r"Inst ([a-z0-9][a-z0-9+.:\-]{0,159})(?: \[([^\s\]]+)\])? \(([^\s()]+)(?: [^()\r\n]*)?\)(?: \[((?:[a-z0-9][a-z0-9+.-]{0,127}:[a-z0-9-]{1,32} ){0,32})\])?\Z")

def update_refresh_ready(runner):
    try:
        if safe_read(Path(UPDATE_UNIT_FILE)) != UPDATE_UNIT_BYTES or safe_read(Path(UPDATE_CONF_FILE)) != UPDATE_CONF_BYTES:
            return False
        state = runner(("/usr/bin/systemctl", "show", UPDATE_UNIT, "-p", "LoadState",
                       "-p", "FragmentPath", "-p", "DropInPaths", "-p", "ActiveState"), timeout=2)
        fields = dict(line.split("=", 1) for line in state.stdout.splitlines())
        return state.returncode == 0 and fields.get("ActiveState") in ("inactive","failed") and fields == {
                   "LoadState":"loaded","FragmentPath":UPDATE_UNIT_FILE,"DropInPaths":"","ActiveState":fields.get("ActiveState")}
    except Exception:
        return False

def update_upgrade_preview(runner):
    """Simulate only. Any real package installation needs a reviewed maintenance window."""
    try:
        result = runner(UPDATE_SIMULATE, timeout=12)
        if result.returncode or len(result.stdout) > 1024*1024:
            raise ValueError()
        items = []
        dependency_annotations = 0
        for line in result.stdout.splitlines():
            if line.startswith(("Remv ", "Purg ")):
                raise ValueError()
            if line.startswith("Inst "):
                match = UPDATE_INST.fullmatch(line)
                if not match:
                    raise ValueError()
                name, installed, candidate, dependency_annotation = match.groups()
                dependency_annotations += bool(dependency_annotation)
                items.append({"package":name,"installed":installed,"candidate":candidate,
                              "protected":bool(PROTECTED_PACKAGE.match(name)),"new_dependency":installed is None})
        kernel_count=sum(bool(KERNEL_PACKAGE.match(row["package"])) for row in items)
        items=[row for row in items if not KERNEL_PACKAGE.match(row["package"])]
        return {"state":"simulated","count":len(items),"items":items[:100],"kernel_count":kernel_count,
                "protected_count":sum(row["protected"] or row["new_dependency"] for row in items),
                "dependency_annotation_count":dependency_annotations,
                "apply_supported":False,
                "reason":("Preview includes transient dependency annotations; no install is authorized." if dependency_annotations
                          else "Package installation requires a reviewed maintenance window; no web upgrade executor.")}
    except Exception:
        return {"state":"unavailable","count":None,"items":[],"protected_count":None,
                "apply_supported":False,"reason":"APT simulation unavailable; no upgrade applied."}


def timezone_inventory(runner):
    """Use only the actual host's installed timezone database."""
    try:
        listed = runner(TZ_LIST, timeout=4)
        current = runner(TZ_CURRENT, timeout=3)
        if listed.returncode or current.returncode or len(listed.stdout)>65536:
            raise ValueError()
        zones = sorted({line for line in listed.stdout.splitlines()
                        if len(line)<=96 and TIMEZONE.fullmatch(line)})
        zone = current.stdout.strip()
        if not zones or len(zones)>2048 or len(zone)>96 or not TIMEZONE.fullmatch(zone):
            raise ValueError()
        return {"supported":True,"current":zone,"zones":zones}
    except Exception:
        return {"supported":False,"current":None,"zones":[]}


def host_information(runner, now=time.time):
    """Bounded read-only host configuration, no guessed public WAN address."""
    deadline = time.monotonic() + 13
    out = {"observed_at":now(),"os":None,"version":None,"cpu_model":None,"logical_cpus":None,
           "memory_bytes":None,"uptime_seconds":None,"boot_time":None,"timezone":None,
           "clock_synced":None,"primary_interface":None,"addresses":[],"gateway":None,
           "mac":None,"driver":None,"queues":None,"resolver_addresses":[],"cache_bindings":[],
           "backend_revision":None,"frontend_revision":None}
    def read(argv, timeout=2):
        remaining=deadline-time.monotonic()
        if remaining<=0:
            raise TimeoutError()
        result=runner(argv, timeout=min(timeout,remaining))
        if result.returncode or len(result.stdout)>1024*1024:
            raise ValueError()
        return result.stdout.strip()
    def clean(value, size=160):
        return value if isinstance(value,str) and 0<len(value)<=size and value.isprintable() else None
    def ip(value):
        try:return str(ipaddress.ip_address(value))
        except (ValueError,TypeError):return None
    try:
        for line in read(("/usr/bin/cat","/etc/os-release")).splitlines():
            key,sep,value=line.partition("=")
            if sep and key=="PRETTY_NAME":out["os"]=clean(value.strip('"').strip("'"))
            if sep and key=="VERSION_ID":out["version"]=clean(value.strip('"').strip("'"),32)
    except Exception:pass
    try:
        cpu=read(("/usr/bin/cat","/proc/cpuinfo"))
        rows=[line.split(":",1) for line in cpu.splitlines() if ":" in line]
        models=[value.strip() for key,value in rows if key.strip()=="model name"]
        out["cpu_model"]=clean(models[0]) if models else None
        count=sum(key.strip()=="processor" for key,_ in rows)
        out["logical_cpus"]=count if count>0 else None
    except Exception:pass
    try:
        memory=read(("/usr/bin/cat","/proc/meminfo"))
        m=re.search(r"^MemTotal:\s+(\d+)\s+kB$",memory,re.M)
        if m and int(m[1])<2**43:out["memory_bytes"]=int(m[1])*1024
    except Exception:pass
    try:
        uptime=float(read(("/usr/bin/cat","/proc/uptime")).split()[0])
        if 0<=uptime<2**40:
            out["uptime_seconds"]=int(uptime)
            out["boot_time"]=int(now()-uptime)
    except Exception:pass
    try:
        tz=read(("/usr/bin/timedatectl","show","-p","Timezone","-p","NTPSynchronized"))
        fields=dict(line.split("=",1) for line in tz.splitlines())
        out["timezone"]=clean(fields.get("Timezone"),96)
        if fields.get("NTPSynchronized") in ("yes","no"):
            out["clock_synced"]=fields["NTPSynchronized"]=="yes"
    except Exception:pass
    try:
        routes=json.loads(read(("/usr/sbin/ip","-j","route","show","default")))
        routes=[row for row in routes if row.get("dst")=="default" and isinstance(row.get("dev"),str)
                and isinstance(row.get("metric",0),int)]
        if routes:
            lowest=min(r.get("metric",0) for r in routes)
            selected=[r for r in routes if r.get("metric",0)==lowest]
            if len(selected)==1:
                route=selected[0]
                dev=route["dev"]
                if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,14}",dev):
                    out["primary_interface"]=dev
                    out["gateway"]=ip(route.get("gateway"))
                    addresses=json.loads(read(("/usr/sbin/ip","-j","address","show")))
                    row=next((x for x in addresses if x.get("ifname")==dev),{})
                    mac=row.get("address")
                    if isinstance(mac,str) and re.fullmatch(r"(?:[a-fA-F0-9]{2}:){5}[a-fA-F0-9]{2}",mac):
                        out["mac"]=mac
                    for a in row.get("addr_info",[])[:32]:
                        value=ip(a.get("local"));prefix=a.get("prefixlen")
                        if value and type(prefix) is int and 0<=prefix<=ipaddress.ip_address(value).max_prefixlen:
                            out["addresses"].append(value+"/"+str(prefix))
                    try:
                        driver=read(("/usr/sbin/ethtool","-i",dev),timeout=1)
                        for line in driver.splitlines():
                            key,sep,value=line.partition(":")
                            if sep and key=="driver":out["driver"]=clean(value.strip(),96)
                    except Exception:pass
                    try:
                        queues=Path("/sys/class/net")/dev/"queues"
                        if queues.is_dir():
                            counts={"rx":len(list(queues.glob("rx-*"))),"tx":len(list(queues.glob("tx-*")))}
                            if any(counts.values()):out["queues"]=counts
                    except OSError:pass
    except Exception:pass
    try:
        for line in read(("/usr/bin/cat","/etc/resolv.conf")).splitlines():
            parts=line.split()
            if len(parts)==2 and parts[0]=="nameserver":
                address=ip(parts[1])
                if address and address not in out["resolver_addresses"] and len(out["resolver_addresses"])<8:
                    out["resolver_addresses"].append(address)
    except Exception:pass
    try:
        bindings=json.loads(read(("/usr/bin/docker","container","inspect","--format",
                                  "{{json .NetworkSettings.Ports}}","lancache")))
        for port in ("80/tcp","443/tcp"):
            for row in (bindings.get(port) or [])[:8]:
                address=ip(row.get("HostIp"))
                published=row.get("HostPort")
                if address is not None and isinstance(published,str) and published.isdigit() and 0<int(published)<=65535:
                    out["cache_bindings"].append({"address":address,"port":int(published),"container_port":port})
    except Exception:pass
    for part in ("backend","frontend"):
        try:
            revision=json.loads(read(("/usr/bin/docker","container","inspect","--format",
                '{{json (index .Config.Labels "org.opencontainers.image.revision")}}',
                "lancache-analytics-"+part+"-1"),timeout=1))
            if isinstance(revision,str) and UPDATE_REVISION.fullmatch(revision):
                out[part+"_revision"]=revision
        except Exception:pass
    return out


class Agent:
    frontend_update_supported = False
    service_update_supported = False
    product_update_supported = False
    restore_paths = RESTORE_PATHS
    compose_restore_path = COMPOSE

    def __init__(self, state_dir, runner=command, boot=boot_id, now=time.time,
                 delay=time.sleep, backup_paths=BACKUP_PATHS, reader=safe_read, writer=trusted_restore_write,
                 password_runner=password_command, password_ready=password_helper_ready,
                 password_recovery=password_recovery_pending, admin_runner=admin_helper, admin_ready=admin_helper_ready):
        self.state = Path(state_dir)
        self.state.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.backups = self.state / "backups"
        self.backups.mkdir(mode=0o700, exist_ok=True)
        self.runner, self.boot, self.now, self.delay = runner, boot, now, delay
        self.backup_paths, self.reader, self.writer = backup_paths, reader, writer
        self.password_runner, self.password_ready, self.password_recovery = password_runner, password_ready, password_recovery
        self.restore_plans = {}
        self.grow_plans = {}
        self.network_plans = {}
        self.admin_runner,self.admin_ready=admin_runner,admin_ready
        self.rollbacks = self.state / "restore-rollbacks"
        self.rollbacks.mkdir(mode=0o700, exist_ok=True)
        for directory in (self.state, self.backups, self.rollbacks):
            st = directory.lstat()
            if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid() or st.st_mode & 0o077:
                raise OSError("Untrusted maintenance state directory")
        self.lock = threading.RLock()
        self.update_lock = threading.Lock()
        self.update_snapshot = None
        self.update_cached_at = None
        self.pending = {}
        self.jobs = []
        p = self.state / "jobs.json"
        if p.exists():
            self.jobs = json.loads(p.read_text())
            for job in self.jobs:
                if job["state"] not in TERMINAL:
                    if job["action"] == "shutdown" and job["state"] == "shutdown_requested":
                        job["power_state"] = ("boot_changed_after_request" if job["boot_id"] != self.boot() else "request_interrupted")
                    job["state"] = ("succeeded" if job["action"] == "reboot" and
                                    job["state"] == "reboot_requested" and
                                    job["boot_id"] != self.boot() else "interrupted")
                    job["finished_at"] = self.now()
                    if job["action"] == "restore" and job.get("rollback_id"):
                        job["rollback_state"] = "manual_recovery_required"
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
        self.restore_plans = {k: v for k, v in self.restore_plans.items() if v["expires"] > now}
        self.grow_plans = {k: v for k, v in self.grow_plans.items() if v["expires"] > now}
        self.network_plans = {k: v for k, v in self.network_plans.items() if v["expires"] > now}
        for job in self.jobs:
            if job["state"] in ("reboot_requested","shutdown_requested") and now - job["created_at"] > 180:
                job.update(state="failed", finished_at=now)
                self.persist()

    def challenge(self, actor, action, target):
        scope(action, target)
        if action == "password" and (not self.password_ready() or self.password_recovery()):
            raise Rejected(409, "Password helper unavailable or recovery pending")
        with self.lock:
            self.expire()
            if len(self.pending) >= 128:
                raise Rejected(429, "Too many pending confirmations")
            nonce = secrets.token_hex(32)
            self.pending[hashlib.sha256(nonce.encode()).hexdigest()] = (self.now() + 60, actor, action, target)
            return {"nonce": nonce, "expires_in": 60}

    def submit(self, actor, action, target, nonce, confirmation):
        scope(action, target)
        if action == "password":
            raise Rejected(400, "Use the dedicated password operation")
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

    def password_submit(self, actor, nonce, confirmation, current, new):
        # The same bounded ASCII contract as the console helper; only in
        # ephemeral request/worker memory, never pending tokens or job state.
        if (confirmation != "CHANGE" or not isinstance(nonce, str) or not HEX64.fullmatch(nonce)
                or not isinstance(current, str) or not isinstance(new, str)
                or not PASSWORD_FORMAT.fullmatch(current) or not PASSWORD_FORMAT.fullmatch(new)
                or hmac.compare_digest(current, new)):
            raise Rejected(400, "Invalid password request")
        with self.lock:
            self.expire()
            key = digest(nonce.encode())
            item = self.pending.get(key)
            if item is None or item[1:] != (actor, "password", "dashboard"):
                raise Rejected(409, "Expired, used or mismatched confirmation")
            if not self.password_ready() or self.password_recovery():
                raise Rejected(409, "Password helper unavailable or recovery pending")
            if any(j["state"] not in TERMINAL for j in self.jobs):
                raise Rejected(409, "Another host operation is active")
            # Limit authenticated current-password guessing even if a session is stolen.
            if sum(j["actor"] == actor and j["action"] == "password" and self.now()-j["created_at"] < 300
                   for j in self.jobs) >= 3:
                raise Rejected(429, "Password change attempt limit reached")
            del self.pending[key]
            job = {"id": secrets.token_hex(16), "actor": actor, "action": "password",
                   "target": "dashboard", "state": "queued", "created_at": self.now(),
                   "boot_id": self.boot()}
            self.jobs.append(job)
            self.jobs = self.jobs[-30:]
            self.persist()
            LOG.info("accepted password operation id=%s actor=%s", job["id"], actor)
            threading.Thread(target=self.worker, args=(job, None, (current, new)), daemon=True).start()
            return dict(job)

    def read_admin(self,kind,payload,decoder,timeout=16):
        if not self.admin_ready(kind):
            raise Rejected(409,"Reviewed administration helper unavailable")
        try:
            return decoder(self.admin_runner(kind,payload,timeout=timeout))
        except Rejected:
            raise
        except (ValueError,TypeError,KeyError,AttributeError,OSError):
            raise Rejected(409,"Administration helper response unavailable") from None

    def storage_status(self):
        return self.read_admin("storage",{"op":"status"},storage_status_data)

    def network_status(self):
        return self.read_admin("network",{"op":"status"},network_status_data)

    def network_preview(self,fields,actor=None):
        request=network_preview_request(fields)
        with self.lock:
            self.expire()
            result=self.read_admin("network",request,network_status_data)
            self.network_plans={k:v for k,v in self.network_plans.items() if v["actor"]!=actor}
            if result["web_apply"] and result["fingerprint"] and result["web_origin"] and actor is not None:
                if len(self.network_plans)>=16 or any(j["state"] not in TERMINAL for j in self.jobs):
                    raise Rejected(409,"Network trial unavailable or another operation active")
                nonce=secrets.token_hex(32)
                self.network_plans[digest(nonce.encode())]={"actor":actor,"expires":self.now()+90,
                    "fields":{k:v for k,v in request.items() if k!="op"},"fingerprint":result["fingerprint"]}
                result["nonce"]=nonce
            result.pop("fingerprint",None)
            return result

    def network_execute(self,actor,nonce,confirmation):
        if not isinstance(nonce,str) or not HEX64.fullmatch(nonce) or confirmation!="APPLY":
            raise Rejected(400,"Invalid network trial confirmation")
        with self.lock:
            self.expire()
            key=digest(nonce.encode())
            plan=self.network_plans.get(key)
            if (not plan or plan["actor"]!=actor or any(j["state"] not in TERMINAL for j in self.jobs)
                    or os.path.lexists(NETWORK_ROLLBACK_MARKER)):
                raise Rejected(409,"Expired or mismatched trial, or another operation active")
            del self.network_plans[key]
            self.network_plans.clear()
            result=self.read_admin("network",{"op":"web_begin","actor":actor,"fields":plan["fields"],
                "fingerprint":plan["fingerprint"],"confirmation":confirmation},network_trial_data)
            LOG.info("Network trial scheduled by actor=%s",actor)
            return result

    def network_trial(self,actor,origin):
        if not isinstance(origin,str) or len(origin)>300:
            raise Rejected(400,"Invalid management origin")
        return self.read_admin("network",{"op":"web_status","actor":actor,"origin":origin},network_trial_data)

    def network_confirm(self,actor,origin,token,confirmation):
        if not isinstance(origin,str) or len(origin)>300 or not isinstance(token,str) or not HEX64.fullmatch(token) or confirmation!="KEEP":
            raise Rejected(400,"Invalid network trial confirmation")
        result=self.read_admin("network",{"op":"web_confirm","actor":actor,"origin":origin,
             "token":token,"confirmation":confirmation},network_trial_data)
        LOG.info("Network trial retained by actor=%s",actor)
        return result

    def storage_preview(self,actor):
        with self.lock:
            self.expire()
            if any(j["state"] not in TERMINAL for j in self.jobs):
                raise Rejected(409,"Another host operation is active")
            self.grow_plans={k:v for k,v in self.grow_plans.items() if v["actor"]!=actor}
            if len(self.grow_plans)>=16:
                raise Rejected(429,"Too many pending confirmations")
            plan=self.read_admin("storage",{"op":"preview","action":"grow"},storage_preview_data)
            nonce=secrets.token_hex(32)
            self.grow_plans[digest(nonce.encode())]={"actor":actor,"expires":self.now()+plan["expires_in"],"plan":plan}
            # Never expose the helper's one-use token. The web nonce is actor-bound.
            return {k:v for k,v in plan.items() if k!="token"}|{"nonce":nonce}

    def storage_submit(self,actor,nonce,confirmation):
        if not isinstance(nonce,str) or not HEX64.fullmatch(nonce) or not isinstance(confirmation,str) or not GROW_CONFIRMATION.fullmatch(confirmation):
            raise Rejected(400,"Invalid storage confirmation")
        with self.lock:
            self.expire()
            key=digest(nonce.encode())
            item=self.grow_plans.get(key)
            if not item or item["actor"]!=actor or item["plan"].get("action")!="grow" or not hmac.compare_digest(item["plan"]["confirmation"],confirmation):
                raise Rejected(409,"Expired, used or mismatched storage confirmation")
            if not self.admin_ready("storage") or any(j["state"] not in TERMINAL for j in self.jobs):
                raise Rejected(409,"Storage helper unavailable or another operation active")
            del self.grow_plans[key]
            job={"id":secrets.token_hex(16),"actor":actor,"action":"grow","target":"storage",
                 "state":"queued","created_at":self.now(),"boot_id":self.boot()}
            self.jobs.append(job)
            self.jobs=self.jobs[-30:]
            self.persist()
            LOG.info("accepted storage growth id=%s actor=%s",job["id"],actor)
            threading.Thread(target=self.worker,args=(job,item["plan"]),daemon=True).start()
            return dict(job)

    def storage_prepare_status(self):
        if not self.admin_ready("prepare"):
            return {"available":False,"reason":"Reviewed disk preparation worker or exact root approval is unavailable."}
        try:
            return self.read_admin("prepare",{"op":"status"},prepare_disk_status_data)
        except Rejected:
            return {"available":False,"reason":"Reviewed disk preparation helper or approved disk is unavailable."}

    def storage_prepare_preview(self,actor):
        with self.lock:
            self.expire()
            if any(j["state"] not in TERMINAL for j in self.jobs):
                raise Rejected(409,"Another host operation is active")
            self.grow_plans={k:v for k,v in self.grow_plans.items() if v["actor"]!=actor}
            if len(self.grow_plans)>=16:
                raise Rejected(429,"Too many pending confirmations")
            plan=self.read_admin("prepare",{"op":"preview"},prepare_disk_preview_data)
            nonce=secrets.token_hex(32)
            self.grow_plans[digest(nonce.encode())]={"actor":actor,"expires":self.now()+plan["expires_in"],"plan":plan}
            return {k:v for k,v in plan.items() if k!="token"}|{"nonce":nonce}

    def storage_prepare_submit(self,actor,nonce,confirmation):
        if (not isinstance(nonce,str) or not HEX64.fullmatch(nonce)
                or not isinstance(confirmation,str) or not confirmation.startswith("PREPARE ")
                or not PREPARE_ID.fullmatch(confirmation[8:])):
            raise Rejected(400,"Invalid preparation confirmation")
        with self.lock:
            self.expire()
            key=digest(nonce.encode())
            item=self.grow_plans.get(key)
            if not item or item["actor"]!=actor or item["plan"].get("action")!="prepare-disk":
                raise Rejected(409,"Expired, used or mismatched preparation confirmation")
            del self.grow_plans[key]
            if not hmac.compare_digest(item["plan"]["confirmation"],confirmation):
                raise Rejected(409,"Preparation confirmation did not match")
            if not self.admin_ready("prepare") or any(j["state"] not in TERMINAL for j in self.jobs):
                raise Rejected(409,"Preparation helper unavailable or another operation active")
            job={"id":secrets.token_hex(16),"actor":actor,"action":"prepare-disk","target":"storage",
                 "state":"queued","created_at":self.now(),"boot_id":self.boot()}
            self.jobs.append(job)
            self.jobs=self.jobs[-30:]
            self.persist()
            LOG.info("accepted spare disk preparation id=%s actor=%s",job["id"],actor)
            threading.Thread(target=self.worker,args=(job,item["plan"]),daemon=True).start()
            return dict(job)

    def storage_prepare_apply(self,plan):
        reply=self.admin_runner("prepare",{"op":"apply","token":plan["token"],
                                          "confirmation":plan["confirmation"]},timeout=520)
        return prepare_disk_result_data(reply,plan)

    def storage_apply(self,plan):
        # The shared helper independently consumes its one-use token and
        # revalidates mount identity and geometry while holding the TUI lock.
        reply=self.admin_runner("storage",{"op":"apply","action":"grow","token":plan["token"],
                                          "confirmation":plan["confirmation"]},timeout=520)
        return storage_result_data(reply,plan)

    def worker(self, job, plan=None, password=None):
        self.delay(2)  # Return to the browser before potentially restarting it.
        with self.lock:
            job["state"] = {"reboot":"reboot_requested","shutdown":"shutdown_requested"}.get(job["action"],"running")
            self.persist()
        lockfd=None
        try:
            if job["action"] not in {"updates-frontend","updates-product","updates-os","updates-policy","updates-service"}:
                lockfd=maintenance_lock(self.state,create=True)
            if job["action"] == "backup":
                self.backup(job["id"])
            elif job["action"] == "restore":
                self.restore_apply(job, plan)
            elif job["action"] == "password":
                self.password_runner(*password)
            elif job["action"] == "grow":
                job["result"]=self.storage_apply(plan)
            elif job["action"] == "prepare-disk":
                job["result"]=self.storage_prepare_apply(plan)
            elif job["action"] == "updates-refresh":
                if not update_refresh_ready(self.runner):
                    raise RuntimeError("APT refresh worker unavailable")
                try:
                    result = self.runner(UPDATE_REFRESH, timeout=195)
                    if result.returncode:
                        raise RuntimeError("APT index refresh failed")
                finally:
                    with self.update_lock:
                        self.update_snapshot = None
            elif job["action"] == "timezone":
                before = timezone_inventory(self.runner)
                if (not before["supported"] or before["current"] != job["previous_timezone"]
                        or job["target"] not in before["zones"]):
                    raise RuntimeError("Timezone preview changed")
                result = self.runner((*TZ_SET, job["target"]), timeout=8)
                if result.returncode:
                    raise RuntimeError("Timezone update failed")
                observed = self.runner(TZ_CURRENT, timeout=3)
                if observed.returncode or observed.stdout.strip() != job["target"]:
                    raise RuntimeError("Timezone update not verified")
                job["result"] = {"verified":True,"timezone":job["target"]}
            elif job["action"] == "updates-frontend":
                approval=frontend_worker_status(self.runner)
                if (not self.frontend_update_supported or not self.power_profile_ready()
                        or not approval["supported"] or approval["plan_sha"] != plan):
                    raise RuntimeError("Reviewed Frontend update is unavailable")
                try:
                    result=self.runner(("/usr/bin/python3","-I",FRONTEND_UPDATE_HELPER,"--apply",plan,job["id"]),timeout=1200)
                    if result.returncode:
                        raise RuntimeError("Frontend update not completed")
                finally:
                    with self.update_lock:
                        self.update_snapshot=None

            elif job["action"] == "updates-product":
                approval=product_worker_status(self.runner)
                if (not self.product_update_supported or not self.power_profile_ready()
                        or not approval["supported"] or approval["plan_sha"]!=plan):
                    raise RuntimeError("Reviewed product release unavailable")
                try:
                    result=self.runner(("/usr/bin/python3","-I",PRODUCT_UPDATE_HELPER,"--apply",plan,job["id"]),timeout=1800)
                    verified=product_worker_status(self.runner).get("job")
                    if result.returncode or not verified or verified["id"]!=job["id"] or verified["phase"]!="completed":
                        raise RuntimeError("Product update not completed")
                finally:
                    with self.update_lock:self.update_snapshot=None

            elif job["action"] == "updates-policy":
                observed=policy_worker_status(self.runner)
                kind,action=plan["kind"],plan["action"]
                selected=observed["policy_sha"] if action=="prepare" else observed["plans"].get(kind,{}).get("pin")
                if (not self.power_profile_ready() or not observed["supported"] or observed["busy"] or
                        observed["recovery_required"] or selected!=plan["pin"] or
                        (kind=="kernel" and not observed["kernel_supported"])):
                    raise RuntimeError("Reviewed update policy changed")
                self.policy_activate(job,plan)
                result=self.runner(("/usr/bin/systemctl","start",POLICY_UPDATE_UNITS[(kind,action)][0]),timeout=1450)
                verified=policy_worker_status(self.runner).get("job")
                if result.returncode or not verified or verified["id"]!=job["id"] or verified["phase"]!="completed":
                    raise RuntimeError("Policy update operation not verified")
                job["result"]={"verified":True,"reboot_required":verified["reboot_required"]}
                with self.update_lock:
                    self.update_snapshot=None
            elif job["action"] == "updates-service":
                kind=job["target"];activation=self.state/"service-update-activation.json"
                try:
                    pending=json.loads(local_private_read(activation,4096))
                    status=service_worker_status(self.runner,self.state)
                    if (not self.service_update_supported or not self.power_profile_ready() or kind not in SERVICE_KINDS
                            or pending!={"job":job["id"],"kind":kind,"plan":plan}
                            or status["services"][kind]["plan_sha"]!=plan):
                        raise RuntimeError("Signed reviewed service update unavailable")
                    result=self.runner(service_worker_command(kind,plan,job["id"]),timeout=1210)
                    observed=service_worker_status(self.runner,self.state)["services"][kind]["job"]
                    if observed and observed["id"]==job["id"] and observed["phase"] in SERVICE_TERMINAL-{"recovery_required"}:
                        activation.unlink(missing_ok=True)
                        fd=os.open(self.state,os.O_DIRECTORY)
                        try:os.fsync(fd)
                        finally:os.close(fd)
                    if result.returncode or not observed or observed["id"]!=job["id"] or observed["phase"]!="completed":
                        raise RuntimeError("Service update not completed")
                finally:
                    with self.update_lock:self.update_snapshot=None
            elif job["action"] == "updates-os":
                approved=os_worker_status(self.runner)
                if (not self.power_profile_ready() or not approved["supported"] or approved["plan_sha"]!=plan
                        or self.now()>=approved["expires"]):
                    raise RuntimeError("Reviewed system update no longer available")
                self.os_upgrade_activate(job,plan)
                result=self.runner(OS_UPGRADE_START,timeout=1100)
                observed=os_worker_status(self.runner)
                verified=observed.get("job")
                if result.returncode or not verified or verified["id"]!=job["id"] or verified["phase"]!="completed":
                    raise RuntimeError("System update not verified")
                job["result"]={"verified":True}
                with self.update_lock:
                    self.update_snapshot=None
            elif job["action"] == "shutdown":
                if not self.shutdown_ready():
                    raise RuntimeError("Poweroff approval or guard changed")
                result = self.runner(POWEROFF,timeout=15)
                if result.returncode:
                    raise RuntimeError("Poweroff request failed")
                # Request accepted, not a proof of power loss. Reconcile only on next agent start.
                return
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
        finally:
            if lockfd is not None:os.close(lockfd)
        with self.lock:
            job.update(state=result_state, finished_at=self.now())
            self.persist()
            LOG.info("operation id=%s state=%s", job["id"], result_state)

    def signing_key(self):
        path = self.state / "backup.key"
        try:
            key = local_private_read(path, 32)
        except FileNotFoundError:
            key = secrets.token_bytes(32)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(key)
                f.flush()
                os.fsync(f.fileno())
        if len(key) != 32:
            raise OSError("Invalid local signing key")
        return key

    def current_file(self, path):
        try:
            return self.reader(Path(path))
        except FileNotFoundError:
            return None

    def mounted_uuid(self):
        result = self.runner(("/usr/bin/findmnt", "-rn", "-o", "FSTYPE,UUID",
                              "--mountpoint", "/mnt/lancache"), timeout=3)
        parts = result.stdout.split()
        if result.returncode or len(parts) != 2 or parts[0] != "xfs" or not UUID.fullmatch(parts[1]):
            raise Rejected(409, "Approved XFS mount unavailable")
        return parts[1]

    def retained_archive(self, actor, sha, size):
        if not isinstance(sha, str) or not HEX64.fullmatch(sha) or type(size) is not int or not 4 <= size <= BACKUP_LIMIT:
            raise Rejected(400, "Invalid backup digest or size")
        for job in reversed(self.jobs[-30:]):
            if not IDENT.fullmatch(job["id"]) or job["actor"] != actor or job["action"] != "backup" or job["state"] != "succeeded":
                continue
            try:
                raw = local_private_read(self.backups / (job["id"] + ".zip"))
            except OSError:
                continue
            if len(raw) == size and hmac.compare_digest(digest(raw), sha):
                try:
                    entries, signed = validate_archive(raw, job["id"], self.signing_key(), self.backup_paths)
                except (ValueError, KeyError, TypeError, OSError, zipfile.BadZipFile):
                    raise Rejected(400, "Retained archive failed validation") from None
                return job["id"], entries, signed
        raise Rejected(404, "File does not match a retained local backup")

    def bridge_guard_ready(self):
        try:
            dropin = self.current_file(GUARD_DROPIN)
            if dropin is None or digest(dropin) != GUARD_DROPIN_SHA:
                return False
            result = self.runner(("/usr/bin/systemctl", "is-active", "xcache-sni-guard.service"), timeout=3)
            return result.returncode == 0 and result.stdout.strip() == "active"
        except (OSError, ValueError, subprocess.SubprocessError):
            return False

    def build_plan(self, actor, sha, size):
        backup_id, entries, signed = self.retained_archive(actor, sha, size)
        data = entries
        uuid = self.mounted_uuid()
        if STORAGE not in data:
            raise Rejected(409, "Storage manifest missing; restore needs manual recovery")
        try:
            storage = json.loads(data[STORAGE])
        except (ValueError, UnicodeError):
            raise Rejected(400, "Invalid storage manifest") from None
        if storage != {"mount": "/mnt/lancache", "uuid": uuid}:
            raise Rejected(409, "Backup does not match the currently mounted XFS volume")
        template = digest(data[COMPOSE]) if COMPOSE in data else None
        if template not in (COMPOSE_SHA, LEGACY_HOST_COMPOSE_SHA):
            raise Rejected(409, "Backup contains an unreviewed Compose template")
        blocked = ("Legacy host-network backup is preview-only; restoring it would bypass the bridge guard."
                   if template == LEGACY_HOST_COMPOSE_SHA else
                   "" if self.bridge_guard_ready() else
                   "Reviewed active bridge protection is required before configuration restore.")
        baseline = {p: self.current_file(p) for p in RESTORE_PATHS}
        # Preview exact file replacement; the backup Compose bytes must be known and reviewed.
        files = [{"path": ARCHIVE_NAMES[p], "change": "unchanged" if baseline[p] == data[p] else
                  "missing" if baseline[p] is None else "replace",
                  "current_sha256": digest(baseline[p]) if baseline[p] is not None else None,
                  "backup_sha256": digest(data[p])} for p in RESTORE_PATHS]
        return {"actor": actor, "sha": sha, "size": size, "backup_id": backup_id, "signed": signed,
                "uuid": uuid, "baseline": baseline, "data": {p: data[p] for p in RESTORE_PATHS},
                "files": files, "blocked_reason": blocked,
                "skipped": sorted(ARCHIVE_NAMES[p] for p in set(data)-set(RESTORE_PATHS))}

    def restore_preview(self, actor, sha, size):
        with self.lock:
            self.expire()
            if any(j["state"] not in TERMINAL for j in self.jobs):
                raise Rejected(409, "Another host operation is active")
            if len(self.restore_plans) >= 16:
                raise Rejected(429, "Too many restore previews")
            plan = self.build_plan(actor, sha, size)
            changes = any(f["change"] != "unchanged" for f in plan["files"])
            nonce = secrets.token_hex(32) if changes and not plan["blocked_reason"] else None
            if nonce:
                plan["expires"] = self.now()+120
                self.restore_plans[digest(nonce.encode())] = plan
            return {k: plan[k] for k in ("backup_id", "signed", "files", "skipped", "blocked_reason")} | {
                "nonce": nonce, "expires_in": 120, "mount_compatible": True, "has_changes": changes}

    def restore_submit(self, actor, nonce, confirmation):
        if confirmation != "RESTORE" or not isinstance(nonce, str) or not HEX64.fullmatch(nonce):
            raise Rejected(400, "Type RESTORE to confirm")
        with self.lock:
            self.expire()
            key = digest(nonce.encode())
            plan = self.restore_plans.get(key)
            if not plan or plan["actor"] != actor:
                raise Rejected(409, "Expired, used or mismatched restore")
            if any(j["state"] not in TERMINAL for j in self.jobs):
                raise Rejected(409, "Another host operation is active")
            del self.restore_plans[key]
            fresh = self.build_plan(actor, plan["sha"], plan["size"])
            if fresh["blocked_reason"] or plan["blocked_reason"]:
                raise Rejected(409, "Restore is no longer allowed")
            if fresh["baseline"] != plan["baseline"] or fresh["data"] != plan["data"] or fresh["uuid"] != plan["uuid"]:
                raise Rejected(409, "Configuration changed since preview")
            job = {"id": secrets.token_hex(16), "actor": actor, "action": "restore",
                   "target": "configuration", "state": "queued", "created_at": self.now(),
                   "boot_id": self.boot(), "backup_id": plan["backup_id"]}
            self.jobs.append(job)
            self.jobs = self.jobs[-30:]
            self.persist()
            LOG.info("accepted restore id=%s actor=%s backup=%s", job["id"], actor, plan["backup_id"])
            threading.Thread(target=self.worker, args=(job, plan), daemon=True).start()
            return dict(job)

    def restore_apply(self, job, plan):
        fresh = self.build_plan(job["actor"], plan["sha"], plan["size"])
        if fresh["blocked_reason"] or plan["blocked_reason"]:
            raise RuntimeError("Restore is no longer allowed")
        if fresh["baseline"] != plan["baseline"] or fresh["data"] != plan["data"] or fresh["uuid"] != plan["uuid"]:
            raise RuntimeError("Configuration changed since preview")
        changed = [p for p in self.restore_paths if plan["baseline"][p] != plan["data"][p]]
        # Persist an independent root-only rollback record before the first write.
        rollback = {p: None if plan["baseline"][p] is None else
                    base64.b64encode(plan["baseline"][p]).decode("ascii") for p in changed}
        record = {"schema": 1, "id": job["id"], "files": rollback}
        # Only prune verified successful or reverted records; unknown records
        # may be required for manual recovery and must never be discarded.
        safe_to_prune = {j.get("rollback_id") for j in self.jobs if
                         j["state"] == "succeeded" or j.get("rollback_state") == "restored"}
        existing = sorted(self.rollbacks.glob("*.json"), key=lambda f: f.stat().st_mtime)
        while len(existing) >= 5:
            expendable = next((p for p in existing if p.stem in safe_to_prune), None)
            if expendable is None:
                raise RuntimeError("Rollback retention full; manual recovery required")
            expendable.unlink()
            existing.remove(expendable)
        record["signature"] = manifest_signature(record, self.signing_key())
        atomic_file(self.rollbacks / (job["id"]+".json"), json.dumps(record).encode())
        with self.lock:
            job["rollback_id"] = job["id"]
            self.persist()
        attempted = []
        try:
            for path in changed:
                attempted.append(path)
                self.writer(path, plan["data"][path])
            if self.mounted_uuid() != plan["uuid"] or any(self.current_file(p) != plan["data"][p] for p in self.restore_paths):
                raise RuntimeError("Restore verification failed")
            check = self.runner(("/usr/bin/docker", "compose", "--project-directory", "/opt/lancache",
                                 "-f", self.compose_restore_path, "config", "--quiet"), timeout=30)
            if check.returncode:
                raise RuntimeError("Restored configuration invalid")
        except Exception:
            failed = False
            for path in reversed(attempted):
                try:
                    self.writer(path, plan["baseline"][path])
                    if self.current_file(path) != plan["baseline"][path]:
                        failed = True
                except Exception:
                    failed = True
            with self.lock:
                job["rollback_state"] = "manual_recovery_required" if failed else "restored"
                self.persist()
            raise

    def backup(self, job_id, *, reader=None):
        reader = reader or self.reader
        files, missing, total = {}, [], 0
        for path in self.backup_paths:
            try:
                content = reader(Path(path))
            except FileNotFoundError:
                missing.append(ARCHIVE_NAMES[path])
                continue
            total += len(content)
            if total > BACKUP_LIMIT:
                raise OSError("Backup is too large")
            files[ARCHIVE_NAMES[path]] = content
        if not files:
            raise OSError("No approved configuration files found")
        manifest = {"schema": 2, "id": job_id, "created_at": self.now(),
                    "files": {p: hashlib.sha256(v).hexdigest() for p, v in files.items()},
                    "missing": missing, "scope": "configuration only; not a data or secrets backup"}
        manifest["signature"] = manifest_signature(manifest, self.signing_key())
        manifest_data = json.dumps(manifest, indent=2)
        if total + len(manifest_data.encode()) > BACKUP_LIMIT:
            raise OSError("Backup expanded entries too large")
        p = self.backups / (job_id + ".tmp")
        with zipfile.ZipFile(p, "w", compression=zipfile.ZIP_DEFLATED) as z:
            for name, data in files.items():
                z.writestr(name, data)
            z.writestr("manifest.json", manifest_data)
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
            return {"archive": base64.b64encode(local_private_read(path)).decode("ascii")}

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
        return {"available": True, "restore_supported": True,
                "password_supported": self.password_ready(), "password_recovery_required": self.password_recovery(),
                "storage_supported": self.admin_ready("storage"), "network_supported": self.admin_ready("network"), "units": units, "containers": containers, "jobs": jobs,
                "restart_targets": list(RESTART), "backup_ids": [
                    j["id"] for j in jobs if j["action"] == "backup" and j["state"] == "succeeded" and
                    (self.backups / (j["id"] + ".zip")).is_file()]}

    def updates_status(self, actor):
        # Avoid concurrent or repeated expensive inventory checks.
        if not self.update_lock.acquire(blocking=False):
            raise Rejected(409, "Update inventory busy")
        try:
            if self.update_snapshot is None or time.monotonic() - self.update_cached_at >= 30:
                self.update_snapshot = update_inventory(self.runner, self.now)
                self.update_cached_at = time.monotonic()
            snapshot = dict(self.update_snapshot)
        finally:
            self.update_lock.release()
        with self.lock:
            latest = next((dict(j) for j in reversed(self.jobs) if j["action"] == "updates-refresh" and j["actor"] == actor), None)
            active = any(j["state"] not in TERMINAL for j in self.jobs)
            success = next((j.get("finished_at") for j in reversed(self.jobs) if j["action"] == "updates-refresh" and j["actor"] == actor and j["state"] == "succeeded"), None)
        approved=frontend_worker_status(self.runner) if self.frontend_update_supported else {"supported":False,"job":None}
        with self.lock:
            front=next((dict(j) for j in reversed(self.jobs) if j["action"]=="updates-frontend" and j["actor"]==actor),None)
        if front and approved.get("job") and approved["job"]["id"]==front["id"]:
            front["phase"]=approved["job"]["phase"]
        os_state=os_worker_status(self.runner)
        policy_state=policy_worker_status(self.runner)
        product_state=product_worker_status(self.runner)
        return {**snapshot, "refresh_supported": update_refresh_ready(self.runner), "refresh_job":latest, "last_refresh":success,
                "frontend_update_supported":bool(approved["supported"]), "frontend_update_job":front,
                "operation_busy":active or os_state["busy"] or os_state["recovery_required"] or policy_state["busy"] or policy_state["recovery_required"] or durable_web_busy(self.state,product_state,"product-update-state.json") or durable_web_busy(self.state,approved,"frontend-update-state.json") or maintenance_lock_busy(self.state) or service_recovery_pending(self.state)}

    def product_bundle(self,candidate,manifest,signature):
        if manifest is None and signature is None:return None
        try:
            if (not isinstance(candidate,str) or not HEX64.fullmatch(candidate) or
                    not isinstance(manifest,str) or not 1<=len(manifest)<=5500 or
                    not isinstance(signature,str) or len(signature)!=88):
                raise ValueError()
            raw=base64.b64decode(manifest,validate=True)
            sig=base64.b64decode(signature,validate=True)
            if not 1<=len(raw)<=4096 or len(sig)!=64 or digest(raw)!=candidate:
                raise ValueError()
            return (manifest,signature)
        except Exception:
            raise Rejected(400,"Invalid signed release bundle")

    def product_update_status(self,actor,candidate,manifest=None,signature=None):
        bundle=self.product_bundle(candidate,manifest,signature)
        approval=product_worker_status(self.runner)
        if self.product_update_supported and bundle and (not approval["supported"] or approval["candidate_sha"]!=candidate):
            channel=product_worker_status(self.runner,bundle)
            if channel["supported"]:approval=channel
        with self.lock:
            self.expire()
            owned=next((dict(j) for j in reversed(self.jobs) if j["actor"]==actor and j["action"]=="updates-product"),None)
            record=approval.get("job")
            if owned and record and record["id"]==owned["id"]:
                owned["phase"]=record["phase"]
            supported=bool(self.product_update_supported and candidate and approval["supported"]
                and approval["candidate_sha"]==candidate and not any(j["state"] not in TERMINAL for j in self.jobs))
            return {"supported":supported,"job":owned}

    def product_update_challenge(self,actor,candidate,manifest=None,signature=None):
        if not isinstance(candidate,str) or not HEX64.fullmatch(candidate):
            raise Rejected(400,"Invalid signed release identity")
        bundle=self.product_bundle(candidate,manifest,signature)
        with self.lock:
            self.expire()
            if (not self.product_update_supported or not self.power_profile_ready() or any(j["state"] not in TERMINAL for j in self.jobs)):
                raise Rejected(409,"Root-reviewed stable profile or safe maintenance required")
            approval=product_worker_status(self.runner)
            if bundle and (not approval["supported"] or approval["candidate_sha"]!=candidate):
                approval=product_worker_status(self.runner,bundle,prepare=True)
            if (not self.product_update_supported
                    or not approval["supported"] or approval["candidate_sha"]!=candidate
                    or any(j["state"] not in TERMINAL for j in self.jobs)):
                raise Rejected(409,"Root-reviewed signed product release required")
            if len(self.pending)>=128:raise Rejected(429,"Too many pending confirmations")
            nonce=secrets.token_hex(32)
            self.pending[digest(nonce.encode())]=(self.now()+60,actor,"updates-product",candidate,approval["plan_sha"])
            return {"nonce":nonce,"expires_in":60}

    def product_update_submit(self,actor,candidate,nonce,confirmation,out_of_band):
        if (not isinstance(candidate,str) or not HEX64.fullmatch(candidate) or
                not isinstance(nonce,str) or not HEX64.fullmatch(nonce) or
                confirmation!="UPDATE" or out_of_band is not True):
            raise Rejected(400,"Type UPDATE and confirm independent recovery access")
        with self.lock:
            self.expire()
            key=digest(nonce.encode())
            approval=product_worker_status(self.runner)
            if (not self.product_update_supported or not self.power_profile_ready()
                    or not approval["supported"] or approval["candidate_sha"]!=candidate
                    or any(j["state"] not in TERMINAL for j in self.jobs)
                    or self.pending.get(key,(0,))[1:]!=(actor,"updates-product",candidate,approval["plan_sha"])):
                raise Rejected(409,"Confirmation expired, used or reviewed release changed")
            del self.pending[key]
            job={"id":secrets.token_hex(16),"actor":actor,"action":"updates-product","target":"product",
                 "state":"queued","created_at":self.now(),"boot_id":self.boot()}
            self.jobs.append(job);self.jobs=self.jobs[-30:];self.persist()
            threading.Thread(target=self.worker,args=(job,approval["plan_sha"]),daemon=True).start()
            return dict(job)

    def frontend_update_challenge(self,actor):
        with self.lock:
            self.expire()
            if (not self.frontend_update_supported or not self.power_profile_ready()
                    or any(j["state"] not in TERMINAL for j in self.jobs)):
                raise Rejected(409,"Reviewed service update unavailable or other operation active")
            approved=frontend_worker_status(self.runner)
            if not approved["supported"]:
                raise Rejected(409,"Root-reviewed Frontend release required")
            if len(self.pending)>=128:
                raise Rejected(429,"Too many pending confirmations")
            nonce=secrets.token_hex(32)
            self.pending[digest(nonce.encode())]=(self.now()+60,actor,"updates-frontend","frontend",approved["plan_sha"])
            return {"nonce":nonce,"expires_in":60}

    def frontend_update_submit(self,actor,nonce,confirmation,out_of_band):
        if (not isinstance(nonce,str) or not HEX64.fullmatch(nonce)
                or confirmation!="UPDATE" or out_of_band is not True):
            raise Rejected(400,"Type UPDATE and confirm independent recovery access")
        with self.lock:
            self.expire()
            key=digest(nonce.encode())
            if (not self.frontend_update_supported or not self.power_profile_ready()
                    or any(j["state"] not in TERMINAL for j in self.jobs)):
                raise Rejected(409,"Reviewed service update unavailable or other operation active")
            approved=frontend_worker_status(self.runner)
            if (not approved["supported"] or
                    self.pending.get(key,(0,))[1:]!=(actor,"updates-frontend","frontend",approved["plan_sha"])):
                raise Rejected(409,"Confirmation expired, used or reviewed plan changed")
            del self.pending[key]
            job={"id":secrets.token_hex(16),"actor":actor,"action":"updates-frontend","target":"frontend",
                 "state":"queued","created_at":self.now(),"boot_id":self.boot()}
            self.jobs.append(job)
            self.jobs=self.jobs[-30:]
            self.persist()
            LOG.info("accepted reviewed Frontend update id=%s actor=%s",job["id"],actor)
            threading.Thread(target=self.worker,args=(job,approved["plan_sha"]),daemon=True).start()
            return dict(job)

    def service_update_status(self,actor):
        with self.lock:
            service_recovery_pending(self.state)
        observed=service_worker_status(self.runner,self.state)
        rows={}
        with self.lock:
            busy=any(j["state"] not in TERMINAL for j in self.jobs)
            for k,row in observed["services"].items():
                latest=next((dict(j) for j in reversed(self.jobs) if j["action"]=="updates-service" and j["target"]==k and j["actor"]==actor),None)
                if latest and row["job"] and row["job"]["id"]==latest["id"]:
                    latest["phase"]=row["job"]["phase"]
                rows[k]={"supported":bool(self.service_update_supported and row["supported"]),
                         "version":row["version"],"reason":row["reason"],"job":latest}
        return {"services":rows,"busy":busy or observed["busy"],"recovery_required":observed["recovery_required"]}

    def service_catalog(self,actor,kind,manifest,signature):
        if kind not in SERVICE_KINDS or not isinstance(manifest,str) or not isinstance(signature,str) or len(manifest)>5500 or len(signature)>128:
            raise Rejected(400,"Invalid signed service catalog")
        try:
            raw=base64.b64decode(manifest,validate=True)
            signed=base64.b64decode(signature,validate=True)
            if not 1<=len(raw)<=4096 or len(signed)!=64:raise ValueError()
        except (ValueError,TypeError):
            raise Rejected(400,"Invalid signed service catalog") from None
        with self.lock:
            self.expire()
            observed=service_worker_status(self.runner,self.state)
            if not self.service_update_supported or observed["busy"] or observed["recovery_required"] or any(j["state"] not in TERMINAL for j in self.jobs):
                raise Rejected(409,"Legacy service update unavailable or recovery pending")
            # Untrusted bytes remain data only; the fixed worker independently
            # verifies root-trusted Ed25519 signature, transition and digest.
            atomic_file(self.state/"service-update-catalog.json",json.dumps({"manifest":manifest,"signature":signature},separators=(",",":")).encode())
            return self.service_update_status(actor)

    def service_update_challenge(self,actor,kind):
        if kind not in SERVICE_KINDS:raise Rejected(400,"Unsupported service")
        with self.lock:
            self.expire()
            observed=service_worker_status(self.runner,self.state)
            row=observed["services"][kind]
            if (not self.service_update_supported or not self.power_profile_ready() or not row["supported"] or observed["busy"] or observed["recovery_required"] or any(j["state"] not in TERMINAL for j in self.jobs)):
                raise Rejected(409,"Signed reviewed service release unavailable")
            if len(self.pending)>=128:raise Rejected(429,"Too many pending confirmations")
            nonce=secrets.token_hex(32)
            self.pending[digest(nonce.encode())]=(self.now()+60,actor,"updates-service",kind,row["plan_sha"])
            return {"nonce":nonce,"expires_in":60}

    def service_update_submit(self,actor,kind,nonce,confirmation,out_of_band):
        if kind not in SERVICE_KINDS or not isinstance(nonce,str) or not HEX64.fullmatch(nonce) or confirmation!="UPDATE" or out_of_band is not True:
            raise Rejected(400,"Type UPDATE and confirm independent recovery access")
        with self.lock:
            self.expire()
            key=digest(nonce.encode())
            observed=service_worker_status(self.runner,self.state);row=observed["services"][kind]
            if (not self.service_update_supported or not self.power_profile_ready() or not row["supported"] or observed["busy"] or observed["recovery_required"]
                    or any(j["state"] not in TERMINAL for j in self.jobs) or
                    self.pending.get(key,(0,))[1:]!=(actor,"updates-service",kind,row["plan_sha"])):
                raise Rejected(409,"Confirmation expired, used or signed plan changed")
            del self.pending[key]
            job={"id":secrets.token_hex(16),"actor":actor,"action":"updates-service","target":kind,
                 "state":"queued","created_at":self.now(),"boot_id":self.boot()}
            atomic_file(self.state/"service-update-activation.json",json.dumps({"job":job["id"],"kind":kind,"plan":row["plan_sha"]},separators=(",",":")).encode())
            self.jobs.append(job);self.jobs=self.jobs[-30:];self.persist()
            LOG.info("accepted signed service update id=%s actor=%s target=%s",job["id"],actor,kind)
            threading.Thread(target=self.worker,args=(job,row["plan_sha"]),daemon=True).start()
            return dict(job)

    def power_profile_ready(self):
        # Adaptive profile: verify active reviewed bridge guard, exact Compose,
        # current XFS identity and enabled managed startup units.
        try:
            if not self.bridge_guard_ready():
                return False
            compose=self.current_file(COMPOSE)
            if compose is None or digest(compose)!=COMPOSE_SHA:
                return False
            raw=self.current_file(STORAGE)
            if raw is None or json.loads(raw)!={"mount":"/mnt/lancache","uuid":self.mounted_uuid()}:
                return False
            for unit in UNITS:
                result=self.runner(("/usr/bin/systemctl","is-enabled",unit),timeout=2)
                if result.returncode or result.stdout.strip()!="enabled":
                    return False
            return True
        except Exception:
            return False

    def timezone_status(self,actor):
        inventory=timezone_inventory(self.runner)
        with self.lock:
            self.expire()
            busy=any(j["state"] not in TERMINAL for j in self.jobs)
            latest=next((dict(j) for j in reversed(self.jobs) if j["action"]=="timezone" and j["actor"]==actor),None)
        return {**inventory,"busy":busy,"job":latest}

    def timezone_challenge(self,actor,zone):
        if not isinstance(zone,str) or len(zone)>96 or not TIMEZONE.fullmatch(zone):
            raise Rejected(400,"Invalid timezone")
        inventory=timezone_inventory(self.runner)
        if not inventory["supported"]:
            raise Rejected(409,"Host timezone configuration unavailable")
        if zone not in inventory["zones"] or zone==inventory["current"]:
            raise Rejected(400,"Unknown or unchanged timezone")
        with self.lock:
            self.expire()
            if any(j["state"] not in TERMINAL for j in self.jobs):
                raise Rejected(409,"Another host operation is active")
            if len(self.pending)>=128:
                raise Rejected(429,"Too many pending confirmations")
            nonce=secrets.token_hex(32)
            self.pending[digest(nonce.encode())]=(self.now()+60,actor,"timezone",zone,inventory["current"])
            return {"nonce":nonce,"expires_in":60,"current":inventory["current"],"timezone":zone}

    def timezone_submit(self,actor,zone,nonce,confirmation):
        if (not isinstance(zone,str) or len(zone)>96 or not TIMEZONE.fullmatch(zone)
                or not isinstance(nonce,str) or not HEX64.fullmatch(nonce) or confirmation!="CHANGE"):
            raise Rejected(400,"Invalid timezone confirmation")
        with self.lock:
            self.expire()
            key=digest(nonce.encode())
            preview=self.pending.get(key)
            if not preview or len(preview)!=5 or preview[1:4]!=(actor,"timezone",zone):
                raise Rejected(409,"Confirmation expired, used or mismatched")
            if any(j["state"] not in TERMINAL for j in self.jobs):
                raise Rejected(409,"Another host operation is active")
            del self.pending[key]
            job={"id":secrets.token_hex(16),"actor":actor,"action":"timezone","target":zone,
                 "previous_timezone":preview[4],"state":"queued","created_at":self.now(),"boot_id":self.boot()}
            self.jobs.append(job)
            self.jobs=self.jobs[-30:]
            self.persist()
            LOG.info("accepted timezone change id=%s actor=%s previous=%s target=%s",job["id"],actor,preview[4],zone)
            threading.Thread(target=self.worker,args=(job,),daemon=True).start()
            return dict(job)

    def shutdown_ready(self):
        try:
            # Root opt-in after verifying ESXi/iLO/physical console can power on
            # this exact host. No API writes this marker.
            return safe_read(Path(POWEROFF_APPROVAL))==POWEROFF_MARKER and self.power_profile_ready()
        except Exception:
            return False

    def shutdown_status(self,actor):
        with self.lock:
            self.expire()
            busy=any(j["state"] not in TERMINAL for j in self.jobs)
            latest=next((dict(j) for j in reversed(self.jobs) if j["action"]=="shutdown" and j["actor"]==actor),None)
        return {"supported":self.shutdown_ready(),"busy":busy,"job":latest}

    def shutdown_challenge(self,actor):
        with self.lock:
            self.expire()
            if not self.shutdown_ready() or any(j["state"] not in TERMINAL for j in self.jobs):
                raise Rejected(409,"Shutdown unavailable or another operation active")
            if len(self.pending)>=128:
                raise Rejected(429,"Too many pending confirmations")
            nonce=secrets.token_hex(32)
            self.pending[digest(nonce.encode())]=(self.now()+60,actor,"shutdown","host")
            return {"nonce":nonce,"expires_in":60}

    def shutdown_submit(self,actor,nonce,confirmation,out_of_band):
        if not isinstance(nonce,str) or not HEX64.fullmatch(nonce) or confirmation!="SHUTDOWN" or out_of_band is not True:
            raise Rejected(400,"Invalid shutdown confirmation")
        with self.lock:
            self.expire()
            key=digest(nonce.encode())
            if self.pending.get(key,(0,))[1:]!=(actor,"shutdown","host"):
                raise Rejected(409,"Confirmation expired, used or mismatched")
            if not self.shutdown_ready() or any(j["state"] not in TERMINAL for j in self.jobs):
                raise Rejected(409,"Shutdown unavailable or another operation active")
            del self.pending[key]
            job={"id":secrets.token_hex(16),"actor":actor,"action":"shutdown","target":"host",
                 "state":"queued","created_at":self.now(),"boot_id":self.boot()}
            self.jobs.append(job)
            self.jobs=self.jobs[-30:]
            self.persist()
            LOG.info("accepted shutdown id=%s actor=%s",job["id"],actor)
            threading.Thread(target=self.worker,args=(job,),daemon=True).start()
            return dict(job)

    def updates_challenge(self, actor):
        with self.lock:
            self.expire()
            if not update_refresh_ready(self.runner) or any(j["state"] not in TERMINAL for j in self.jobs):
                raise Rejected(409, "APT refresh unavailable or operation active")
            if len(self.pending) >= 128:
                raise Rejected(429, "Too many pending confirmations")
            nonce = secrets.token_hex(32)
            self.pending[digest(nonce.encode())] = (self.now()+60, actor, "updates-refresh", "os")
            return {"nonce":nonce,"expires_in":60}

    def updates_submit(self, actor, nonce, confirmation):
        if not isinstance(nonce,str) or not HEX64.fullmatch(nonce) or confirmation != "REFRESH":
            raise Rejected(400, "Invalid APT refresh confirmation")
        with self.lock:
            self.expire()
            key = digest(nonce.encode())
            if self.pending.get(key, (0,))[1:] != (actor, "updates-refresh", "os"):
                raise Rejected(409, "Confirmation expired, used or mismatched")
            if not update_refresh_ready(self.runner) or any(j["state"] not in TERMINAL for j in self.jobs):
                raise Rejected(409, "APT refresh unavailable or operation active")
            if any(j["action"] == "updates-refresh" and self.now()-j["created_at"] < 60 for j in self.jobs):
                raise Rejected(429, "APT refresh rate limited")
            del self.pending[key]
            job = {"id": secrets.token_hex(16), "actor":actor, "action":"updates-refresh", "target":"os",
                   "state":"queued", "created_at":self.now(), "boot_id":self.boot()}
            self.jobs.append(job)
            self.jobs = self.jobs[-30:]
            self.persist()
            LOG.info("accepted package index refresh id=%s actor=%s", job["id"], actor)
            threading.Thread(target=self.worker,args=(job,),daemon=True).start()
            return dict(job)



    def policy_activate(self,job,plan):
        path=self.state/"os-policy-activation.json"
        fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,"w") as f:
            json.dump({"id":job["id"],"kind":plan["kind"],"action":plan["action"],
                       "pin":plan["pin"],"expires":int(self.now())+90},f)
            f.flush();os.fsync(f.fileno())
        fd=os.open(self.state,os.O_DIRECTORY)
        try:os.fsync(fd)
        finally:os.close(fd)

    def policy_status(self,actor):
        observed=policy_worker_status(self.runner)
        with self.lock:
            saved=next((j for j in reversed(self.jobs) if j["action"]=="updates-policy" and j["actor"]==actor),None)
            latest=dict(saved) if saved else None
            actual=observed.get("job")
            if latest and actual and latest["id"]==actual["id"]:
                latest.update(phase=actual["phase"],percent=actual["percent"],kind=actual["kind"],operation=actual["action"],
                              reboot_required=actual["reboot_required"],package_count=actual.get("package_count"),deferred=actual.get("deferred"))
                if actual["phase"]=="completed":latest.update(state="succeeded",result={"verified":True,"reboot_required":actual["reboot_required"]})
                elif actual["phase"] in {"refused","recovery-required"}:latest["state"]="failed"
                elif observed["busy"]:latest["state"]="running"
                if latest["state"] in TERMINAL and (saved["state"]!=latest["state"] or saved.get("phase")!=latest["phase"]):
                    saved.update({k:v for k,v in latest.items() if k not in {"finished_at"}})
                    saved["finished_at"]=actual["updated_at"];self.persist()
            ready=bool(observed["supported"] and self.power_profile_ready())
            history=[{k:j[k] for k in ("id","kind","operation","state","created_at","finished_at","phase","result") if k in j}
                     for j in reversed(self.jobs) if j["action"]=="updates-policy" and j["actor"]==actor][:10]
            return {"supported":ready,"kernel_supported":ready and observed["kernel_supported"],"history":history,
                    "plans":{k:{n:v for n,v in p.items() if n!="pin"} for k,p in observed["plans"].items()} if ready else {},
                    "job":latest,"operation_busy":observed["busy"] or any(j["state"] not in TERMINAL for j in self.jobs),
                    "recovery_required":observed["recovery_required"]}

    def policy_select(self,kind,action):
        if not isinstance(kind,str) or not isinstance(action,str) or kind not in {"routine","kernel"} or action not in {"prepare","apply"}:
            raise Rejected(400,"Invalid update scope or operation")
        observed=policy_worker_status(self.runner)
        if (not observed["supported"] or observed["busy"] or observed["recovery_required"] or
                not self.power_profile_ready() or (kind=="kernel" and not observed["kernel_supported"]) or
                any(j["state"] not in TERMINAL for j in self.jobs)):
            raise Rejected(409,"Reviewed update policy unavailable or another operation active")
        plan=observed["plans"].get(kind)
        if action=="apply" and (not plan or self.now()>=plan["expires"]):
            raise Rejected(409,"Prepare a fresh signed update plan")
        return {"kind":kind,"action":action,"pin":observed["policy_sha"] if action=="prepare" else plan["pin"],
                "plan":plan}

    def policy_challenge(self,actor,kind,action):
        with self.lock:
            self.expire();selected=self.policy_select(kind,action)
            if len(self.pending)>=128:raise Rejected(429,"Too many pending confirmations")
            nonce=secrets.token_hex(32)
            expires=min(self.now()+60,selected["plan"]["expires"]) if action=="apply" else self.now()+60
            self.pending[digest(nonce.encode())]=(expires,actor,"updates-policy",kind,action,selected["pin"])
            return {"nonce":nonce,"expires_in":max(0,int(expires-self.now())),
                    "plan":{k:v for k,v in selected["plan"].items() if k!="pin"} if action=="apply" else None}

    def policy_submit(self,actor,kind,action,nonce,confirmation,out_of_band):
        if (not isinstance(nonce,str) or not HEX64.fullmatch(nonce) or
                (action=="prepare" and (confirmation!="REVIEW" or out_of_band is not False)) or
                (action=="apply" and (confirmation!="UPDATE" or out_of_band is not True))):
            raise Rejected(400,"Invalid approved update confirmation")
        with self.lock:
            self.expire();key=digest(nonce.encode());selected=self.policy_select(kind,action)
            if self.pending.get(key,(0,))[1:]!=(actor,"updates-policy",kind,action,selected["pin"]):
                raise Rejected(409,"Expired or changed update policy confirmation")
            del self.pending[key]
            self.pending={k:v for k,v in self.pending.items() if v[2]!="updates-policy"}
            job={"id":secrets.token_hex(16),"actor":actor,"action":"updates-policy","target":kind+"-"+action,
                 "kind":kind,"operation":action,"state":"queued","created_at":self.now(),"boot_id":self.boot()}
            self.jobs.append(job);self.jobs=self.jobs[-30:];self.persist()
            LOG.info("accepted policy update id=%s actor=%s scope=%s operation=%s",job["id"],actor,kind,action)
            threading.Thread(target=self.worker,args=(job,selected),daemon=True).start()
            return dict(job)

    def os_upgrade_activate(self,job,plan):
        # The separate unit consumes the exact digest + matching persisted job
        # ID. This is inside the existing root-only agent StateDirectory, not
        # a write to APT configuration, devices, or systemd unit files.
        path=self.state/"os-upgrade-activation.json"
        fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        try:
            with os.fdopen(fd,"w") as f:
                json.dump({"id":job["id"],"plan_sha":plan,"expires":int(self.now())+90},f)
                f.flush()
                os.fsync(f.fileno())
            fd=os.open(self.state,os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        except Exception:
            # A partial activation is an explicit refusal. Do not retry or
            # replace an uncertain file; root recovery reviews it.
            raise

    def os_upgrade_status(self,actor):
        observed=os_worker_status(self.runner)
        with self.lock:
            saved=next((j for j in reversed(self.jobs) if j["action"]=="updates-os" and j["actor"]==actor),None)
            latest=dict(saved) if saved else None
            actual=observed.get("job")
            if latest and actual and latest["id"]==actual["id"]:
                latest.update(phase=actual["phase"],percent=actual["percent"])
                if actual["phase"]=="completed":
                    latest.update(state="succeeded",result={"verified":True})
                elif actual["phase"] in {"refused","recovery-required"}:
                    latest["state"]="failed"
                elif observed["busy"]:
                    latest["state"]="running"
                if latest["state"] in TERMINAL and (saved["state"]!=latest["state"] or saved.get("phase")!=latest["phase"]):
                    # If the web agent restarted while the separate systemd
                    # worker ran, reconcile the audit record from the matching
                    # durable verified result rather than its old interruption.
                    saved.update(state=latest["state"],phase=latest["phase"],percent=latest["percent"],
                                 finished_at=actual.get("updated_at", self.now()))
                    if latest["state"]=="succeeded":
                        saved["result"]={"verified":True}
                    self.persist()
            # After an interrupted browser/agent connection, durable worker
            # state remains authoritative; never invent completion.
            ready=bool(observed["supported"] and self.power_profile_ready())
            return {"supported":ready,"packages":observed["packages"] if ready else [],
                    "expires":observed["expires"] if ready else None,"job":latest,
                    "operation_busy":observed["busy"] or any(j["state"] not in TERMINAL for j in self.jobs),
                    "recovery_required":observed["recovery_required"]}

    def os_upgrade_challenge(self,actor):
        with self.lock:
            self.expire()
            observed=os_worker_status(self.runner)
            if (not observed["supported"] or not self.power_profile_ready() or
                    self.now()>=observed["expires"] or any(j["state"] not in TERMINAL for j in self.jobs)):
                raise Rejected(409,"Reviewed system update unavailable or other operation active")
            if len(self.pending)>=128:
                raise Rejected(429,"Too many pending confirmations")
            nonce=secrets.token_hex(32)
            expires=min(self.now()+60,observed["expires"])
            self.pending[digest(nonce.encode())]=(expires,actor,"updates-os",observed["plan_sha"])
            return {"nonce":nonce,"expires_in":max(0,int(expires-self.now())),"packages":observed["packages"]}

    def os_upgrade_submit(self,actor,nonce,confirmation,out_of_band):
        if not isinstance(nonce,str) or not HEX64.fullmatch(nonce) or confirmation!="UPDATE" or out_of_band is not True:
            raise Rejected(400,"Invalid reviewed system update confirmation")
        with self.lock:
            self.expire()
            key=digest(nonce.encode())
            preview=self.pending.get(key)
            observed=os_worker_status(self.runner)
            if (not preview or preview[1:3]!=(actor,"updates-os") or not observed["supported"]
                    or preview[3]!=observed["plan_sha"] or not self.power_profile_ready()
                    or self.now()>=observed["expires"] or any(j["state"] not in TERMINAL for j in self.jobs)):
                raise Rejected(409,"Expired or changed update approval")
            del self.pending[key]
            self.pending={k:v for k,v in self.pending.items() if v[2]!="updates-os"}
            job={"id":secrets.token_hex(16),"actor":actor,"action":"updates-os","target":"os",
                 "state":"queued","created_at":self.now(),"boot_id":self.boot()}
            self.jobs.append(job)
            self.jobs=self.jobs[-30:]
            self.persist()
            LOG.info("accepted reviewed system update id=%s actor=%s",job["id"],actor)
            threading.Thread(target=self.worker,args=(job,observed["plan_sha"]),daemon=True).start()
            return dict(job)

    def dispatch(self,data):
        # Serialize mutations against network trial enrollment to avoid racing
        # service restart, password, restore, update or power actions with it.
        safe={"status","download","storage_status","network_status","network_trial","network_confirm",
              "updates_status","information","shutdown_status","os_upgrade_status","policy_update_status","timezone_status","storage_prepare_status","product_release_identity","product_update_status","service_update_status"}
        if isinstance(data,dict) and isinstance(data.get("op"),str) and data["op"] in safe:
            return self._dispatch(data)
        with self.lock:
            if os.path.lexists(NETWORK_ROLLBACK_MARKER):
                raise Rejected(409,"Network trial or recovery is pending")
            return self._dispatch(data)

    def _dispatch(self, data):
        if not isinstance(data, dict):
            raise Rejected(400, "Invalid request")
        actor = data.get("actor")
        if not isinstance(actor, str) or not ACTOR.fullmatch(actor):
            raise Rejected(403, "Invalid operator")
        op = data.get("op")
        valid = {"status": {"op", "actor"}, "challenge": {"op", "actor", "action", "target"},
                 "submit": {"op", "actor", "action", "target", "nonce", "confirmation"},
                 "download": {"op", "actor", "id"},
                 "restore_preview": {"op", "actor", "sha256", "size"},
                 "restore_execute": {"op", "actor", "nonce", "confirmation"},
                 "password_challenge": {"op", "actor"},
                 "password_execute": {"op", "actor", "nonce", "confirmation", "current_password", "new_password"},
                 "storage_status":{"op","actor"}, "storage_preview":{"op","actor"},
                 "storage_execute":{"op","actor","nonce","confirmation"},
                 "storage_prepare_status":{"op","actor"}, "storage_prepare_preview":{"op","actor"},
                 "storage_prepare_execute":{"op","actor","nonce","confirmation"},
                 "network_status":{"op","actor"}, "network_preview":{"op","actor","fields"},
                 "network_execute":{"op","actor","nonce","confirmation"}, "network_trial":{"op","actor","origin"},
                 "network_confirm":{"op","actor","origin","token","confirmation"},
                 "updates_status":{"op","actor"}, "updates_preview":{"op","actor"},
                 "product_release_identity":{"op","actor"},
                 "updates_challenge":{"op","actor"}, "updates_refresh":{"op","actor","nonce","confirmation"},
                 "timezone_status":{"op","actor"}, "timezone_challenge":{"op","actor","timezone"},
                 "timezone_execute":{"op","actor","timezone","nonce","confirmation"},
                 "product_update_status":{"op","actor","candidate","manifest","signature"},
                 "product_update_challenge":{"op","actor","candidate","manifest","signature"},
                 "product_update_execute":{"op","actor","candidate","nonce","confirmation","out_of_band"},
                 "frontend_update_challenge":{"op","actor"},
                 "service_update_status":{"op","actor"}, "service_catalog":{"op","actor","kind","manifest","signature"},
                 "service_update_challenge":{"op","actor","kind"}, "service_update_execute":{"op","actor","kind","nonce","confirmation","out_of_band"},
                 "frontend_update_execute":{"op","actor","nonce","confirmation","out_of_band"},

                 "os_upgrade_status":{"op","actor"}, "os_upgrade_challenge":{"op","actor"},
                 "os_upgrade_execute":{"op","actor","nonce","confirmation","out_of_band"},
                 "policy_update_status":{"op","actor"}, "policy_update_challenge":{"op","actor","kind","action"},
                 "policy_update_execute":{"op","actor","kind","action","nonce","confirmation","out_of_band"},
                 "information":{"op","actor"}, "shutdown_status":{"op","actor"},
                 "shutdown_challenge":{"op","actor"}, "shutdown_execute":{"op","actor","nonce","confirmation","out_of_band"}}
        if not isinstance(op, str) or op not in valid or set(data) != valid[op]:
            raise Rejected(400, "Invalid operation")
        # Durable separate worker may outlive this agent. Never permit another
        # mutating host operation during its transaction or unresolved recovery.
        if op not in {"status","download","storage_status","network_status","information","updates_status",
                      "shutdown_status","os_upgrade_status","policy_update_status","timezone_status","network_trial","storage_prepare_status","product_release_identity","product_update_status","service_update_status"}:
            product_state=product_worker_status(self.runner)
            front_state=frontend_worker_status(self.runner)
            if (maintenance_lock_busy(self.state) or durable_web_busy(self.state,product_state,"product-update-state.json")
                    or durable_web_busy(self.state,front_state,"frontend-update-state.json")):
                raise Rejected(409,"Web update active or local recovery required")
            os_state=os_worker_status(self.runner)
            policy_state=policy_worker_status(self.runner)
            if os_state["busy"] or os_state["recovery_required"] or policy_state["busy"] or policy_state["recovery_required"]:
                raise Rejected(409,"System update active or local recovery required")
            if service_recovery_pending(self.state):
                raise Rejected(409,"Service update active or independent recovery required")
        if op == "service_update_status":
            return self.service_update_status(actor)
        if op == "service_catalog":
            return self.service_catalog(actor,data["kind"],data["manifest"],data["signature"])
        if op == "service_update_challenge":
            return self.service_update_challenge(actor,data["kind"])
        if op == "service_update_execute":
            return self.service_update_submit(actor,data["kind"],data["nonce"],data["confirmation"],data["out_of_band"])
        if op == "policy_update_status":
            return self.policy_status(actor)
        if op == "policy_update_challenge":
            return self.policy_challenge(actor,data["kind"],data["action"])
        if op == "policy_update_execute":
            return self.policy_submit(actor,data["kind"],data["action"],data["nonce"],data["confirmation"],data["out_of_band"])
        if op == "os_upgrade_status":
            return self.os_upgrade_status(actor)
        if op == "os_upgrade_challenge":
            return self.os_upgrade_challenge(actor)
        if op == "os_upgrade_execute":
            return self.os_upgrade_submit(actor,data["nonce"],data["confirmation"],data["out_of_band"])
        if op == "status":
            return self.status(actor)
        if op == "download":
            return self.download(actor, data["id"])
        if op == "restore_preview":
            return self.restore_preview(actor, data["sha256"], data["size"])
        if op == "restore_execute":
            return self.restore_submit(actor, data["nonce"], data["confirmation"])
        if op == "password_challenge":
            return self.challenge(actor, "password", "dashboard")
        if op == "password_execute":
            return self.password_submit(actor, data["nonce"], data["confirmation"],
                                        data["current_password"], data["new_password"])
        if op == "shutdown_status":
            return self.shutdown_status(actor)
        if op == "shutdown_challenge":
            return self.shutdown_challenge(actor)
        if op == "shutdown_execute":
            return self.shutdown_submit(actor,data["nonce"],data["confirmation"],data["out_of_band"])
        if op == "timezone_status":
            return self.timezone_status(actor)
        if op == "timezone_challenge":
            return self.timezone_challenge(actor,data["timezone"])
        if op == "timezone_execute":
            return self.timezone_submit(actor,data["timezone"],data["nonce"],data["confirmation"])
        if op == "information":
            if not self.update_lock.acquire(blocking=False):
                raise Rejected(409,"Host inventory busy")
            try:
                return host_information(self.runner,self.now)
            finally:
                self.update_lock.release()
        if op == "product_update_status":
            candidate=data["candidate"]
            if candidate is not None and (not isinstance(candidate,str) or not HEX64.fullmatch(candidate)):
                raise Rejected(400,"Invalid signed release identity")
            return self.product_update_status(actor,candidate,data["manifest"],data["signature"])
        if op == "product_update_challenge":
            return self.product_update_challenge(actor,data["candidate"],data["manifest"],data["signature"])
        if op == "product_update_execute":
            return self.product_update_submit(actor,data["candidate"],data["nonce"],data["confirmation"],data["out_of_band"])
        if op == "frontend_update_challenge":
            return self.frontend_update_challenge(actor)
        if op == "frontend_update_execute":
            return self.frontend_update_submit(actor,data["nonce"],data["confirmation"],data["out_of_band"])
        if op == "product_release_identity":
            return product_release_identity(self.runner)
        if op == "updates_status":
            return self.updates_status(actor)
        if op == "updates_preview":
            with self.lock:
                if any(j["state"] not in TERMINAL for j in self.jobs):
                    raise Rejected(409,"Another host operation is active")
                return update_upgrade_preview(self.runner)
        if op == "updates_challenge":
            return self.updates_challenge(actor)
        if op == "updates_refresh":
            return self.updates_submit(actor,data["nonce"],data["confirmation"])
        if op == "storage_prepare_status":
            return self.storage_prepare_status()
        if op == "storage_prepare_preview":
            return self.storage_prepare_preview(actor)
        if op == "storage_prepare_execute":
            return self.storage_prepare_submit(actor,data["nonce"],data["confirmation"])
        if op == "storage_status":
            return self.storage_status()
        if op == "storage_preview":
            return self.storage_preview(actor)
        if op == "storage_execute":
            return self.storage_submit(actor,data["nonce"],data["confirmation"])
        if op == "network_status":
            return self.network_status()
        if op == "network_preview":
            if not isinstance(data["fields"],dict):
                raise Rejected(400,"Invalid network preview")
            return self.network_preview(data["fields"],actor)
        if op == "network_execute":
            return self.network_execute(actor,data["nonce"],data["confirmation"])
        if op == "network_trial":
            return self.network_trial(actor,data["origin"])
        if op == "network_confirm":
            return self.network_confirm(actor,data["origin"],data["token"],data["confirmation"])
        action, target = data["action"], data["target"]
        if not isinstance(action, str) or not isinstance(target, str):
            raise Rejected(400, "Invalid action or target")
        if op == "challenge":
            return self.challenge(actor, action, target)
        return self.submit(actor, action, target, data["nonce"], data["confirmation"])



def validate_legacy_profile(data):
    if (not isinstance(data, dict) or set(data) != {"schema", "mount_uuid", "approved"}
            or type(data["schema"]) is not int or data["schema"] != 1
            or not isinstance(data["mount_uuid"], str) or not UUID.fullmatch(data["mount_uuid"])
            or not isinstance(data["approved"], dict)):
        raise ValueError("Invalid legacy profile")
    approved = data["approved"]
    if not {LEGACY_COMPOSE, LEGACY_GUARD} <= set(approved) <= set(LEGACY_FILES):
        raise ValueError("Unreviewed legacy file")
    if any(not isinstance(sha, str) or not HEX64.fullmatch(sha) for sha in approved.values()):
        raise ValueError("Invalid approved file checksum")
    return {"schema": 1, "mount_uuid": data["mount_uuid"], "approved": dict(approved)}


def legacy_profile():
    return validate_legacy_profile(json.loads(local_private_read(Path(LEGACY_PROFILE), 16384)))


def legacy_restore_write(path, data):
    if path != LEGACY_COMPOSE:
        raise OSError("Unapproved legacy restore target")
    p = Path(path)
    for parent in p.parents:
        st = parent.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o022:
            raise OSError("Untrusted legacy configuration parent")
    try:
        safe_read(p)
    except FileNotFoundError:
        pass
    if data is None:
        p.unlink(missing_ok=True)
        fd = os.open(p.parent, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    else:
        atomic_file(p, data, 0o600)


class LegacyAgent(Agent):
    """Existing rootful Docker deployment, without pretending adaptive enrollment.

    Only explicitly reviewed root-local files can be backed up. Restore is
    limited to the exact approved cache Compose bytes and same XFS identity,
    without restarting any service. Existing dashboard authentication and
    actor-bound confirmations are still enforced by the parent agent/API.
    """
    frontend_update_supported = True
    service_update_supported = True
    product_update_supported = True
    restore_paths = (LEGACY_COMPOSE,)
    compose_restore_path = LEGACY_COMPOSE

    def __init__(self, state_dir, profile, *, runner=command, reader=safe_read,
                 writer=legacy_restore_write, **kwargs):
        self.profile = validate_legacy_profile(profile)
        self.legacy_runner = runner
        super().__init__(state_dir, runner=self._run_legacy, reader=reader, writer=writer,
                         backup_paths=tuple(sorted(self.profile["approved"])),
                         password_ready=password_helper_ready, password_recovery=password_recovery_pending,
                         admin_ready=lambda kind: kind in ("network","prepare") and admin_helper_ready(kind), **kwargs)

    def approved_bytes(self, path):
        data = self.reader(Path(path))
        if (digest(data) != self.profile["approved"].get(path) or SECRET_MARKER.search(data)):
            raise OSError("Legacy configuration changed or contains a secret marker")
        return data

    def backup(self, job_id, *, reader=None):
        # Use the verified immutable snapshot, not a second read after validation.
        snapshot = {p: self.approved_bytes(p) for p in self.backup_paths}
        return super().backup(job_id, reader=lambda p: snapshot[str(p)])

    def legacy_guard_ready(self, *, boot=False):
        try:
            self.approved_bytes(LEGACY_GUARD)
            if self.mounted_uuid() != self.profile["mount_uuid"]:
                return False
            for action, expected in (("is-active", "active"), ("is-enabled", "enabled")):
                out = self.legacy_runner(("/usr/bin/systemctl", action, "xcache-sni-loop-guard.service"), timeout=3)
                if out.returncode or out.stdout.strip() != expected:
                    return False
            before = self.legacy_runner(("/usr/bin/systemctl", "show", "xcache-sni-loop-guard.service", "-p", "Before", "--value"), timeout=3)
            if before.returncode or "docker.service" not in before.stdout.split():
                return False
            if boot:
                for container in CONTAINERS:
                    status = self.legacy_runner(("/usr/bin/docker", "inspect", "-f",
                        "{{.HostConfig.RestartPolicy.Name}} {{.State.Running}}", container), timeout=3)
                    if status.returncode or status.stdout.strip() not in ("always true", "unless-stopped true"):
                        return False
            return True
        except (OSError, ValueError, Rejected, subprocess.SubprocessError):
            return False

    def _run_legacy(self, argv, timeout=90):
        argv = tuple(argv)
        if argv == RESTART["lancache"]:
            if not self.legacy_guard_ready():
                raise RuntimeError("Legacy cache guard not verified")
            # No compose recreation or change to the already-running container's
            # mount/network/environment; restart this one existing container only.
            argv = ("/usr/bin/docker", "restart", "--time", "20", "lancache")
        elif argv == RESTART["analytics"]:
            raise RuntimeError("Legacy group restart unsupported")
        elif argv == ("/usr/bin/systemctl", "--no-block", "reboot"):
            if not self.legacy_guard_ready(boot=True):
                raise RuntimeError("Legacy boot guard/restart policies not verified")
        return self.legacy_runner(argv, timeout=timeout)

    def power_profile_ready(self):
        return self.legacy_guard_ready(boot=True)

    def legacy_scope(self, action, target):
        if action == "restart":
            if target not in LEGACY_RESTART_TARGETS:
                raise Rejected(409, "Legacy service restart target unavailable")
            if target == "lancache" and not self.legacy_guard_ready():
                raise Rejected(409, "Legacy cache guard not verified")
        elif action == "reboot":
            if target != "host" or not self.legacy_guard_ready(boot=True):
                raise Rejected(409, "Legacy boot protection not verified")
        elif (action, target) not in (("backup", "configuration"), ("password", "dashboard")):
            raise Rejected(409, "Legacy operation not supported")

    def challenge(self, actor, action, target):
        self.legacy_scope(action, target)
        return super().challenge(actor, action, target)

    def submit(self, actor, action, target, nonce, confirmation):
        self.legacy_scope(action, target)
        return super().submit(actor, action, target, nonce, confirmation)

    def build_plan(self, actor, sha, size):
        backup_id, data, signed = self.retained_archive(actor, sha, size)
        if not signed or LEGACY_COMPOSE not in data:
            raise Rejected(409, "Signed reviewed legacy Compose backup required")
        if digest(data[LEGACY_COMPOSE]) != self.profile["approved"][LEGACY_COMPOSE]:
            raise Rejected(409, "Unreviewed legacy Compose backup")
        uuid = self.mounted_uuid()
        if uuid != self.profile["mount_uuid"]:
            raise Rejected(409, "Legacy XFS mount identity changed")
        baseline = {LEGACY_COMPOSE: self.current_file(LEGACY_COMPOSE)}
        old = baseline[LEGACY_COMPOSE]
        archived = data[LEGACY_COMPOSE]
        return {"actor": actor, "sha": sha, "size": size, "backup_id": backup_id, "signed": signed,
                "uuid": uuid, "baseline": baseline, "data": {LEGACY_COMPOSE: archived},
                "files": [{"path": ARCHIVE_NAMES[LEGACY_COMPOSE],
                           "change": "unchanged" if old == archived else "missing" if old is None else "replace",
                           "current_sha256": digest(old) if old is not None else None,
                           "backup_sha256": digest(archived)}],
                "blocked_reason": "" if self.legacy_guard_ready() else "Legacy loop guard must be active and reviewed.",
                "skipped": sorted(ARCHIVE_NAMES[p] for p in data if p != LEGACY_COMPOSE)}

    def status(self, actor):
        result = super().status(actor)
        units = {}
        for unit in ("docker.service", "xcache-sni-loop-guard.service", "xcache-ops.service"):
            try:
                reply = self.legacy_runner(("/usr/bin/systemctl", "is-active", unit), timeout=3)
                value = reply.stdout.strip()
                units[unit] = value if value in ("active", "inactive", "failed", "activating", "deactivating", "reloading") else "unknown"
            except Exception:
                units[unit] = "unknown"
        guard = self.legacy_guard_ready()
        backup_ready = True
        try:
            for path in self.backup_paths: self.approved_bytes(path)
        except OSError:
            backup_ready = False
        return result | {"profile": "legacy", "units": units, "restore_supported": guard, "backup_supported": backup_ready,
                         "reboot_supported": self.legacy_guard_ready(boot=True),
                         "restart_targets": [t for t in LEGACY_RESTART_TARGETS if t != "lancache" or guard],
                         "password_supported": self.password_ready(), "storage_supported": guard, "network_supported": True,
                         "legacy_note": "Reviewed legacy backup/Compose restore only. Storage is read-only; network trials require direct HTTPS and independent recovery enrollment."}

    def runtime_network_status(self):
        # Unsupported Netplan layouts must not become guessed DHCP/static
        # configurations. Read only the kernel state; no configuration writes.
        unknown = {"mode":"unknown","address":None,"gateway":None,"dns":[]}
        result = {"interface":None,"current":dict(unknown),"configured":dict(unknown),
                  "desired":None,"supported_apply":False,"web_apply":False,
                  "preview_supported":False,"apply_reason":"Advanced or unverified legacy Netplan configuration; runtime status only. No preview or remote apply.",
                  "ipv6_preserved":True}
        try:
            routes = self.legacy_runner(("/usr/sbin/ip","-j","-4","route","show","default"),timeout=3)
            if routes.returncode or len(routes.stdout)>65536: return result
            rows = json.loads(routes.stdout)
            valid = [r for r in rows if isinstance(r,dict) and r.get("dst")=="default"
                     and isinstance(r.get("dev"),str) and re.fullmatch(r"[A-Za-z0-9._:-]{1,15}",r["dev"])]
            if not valid: return result
            metric=min(int(r.get("metric",0)) for r in valid)
            preferred=[r for r in valid if int(r.get("metric",0))==metric]
            if len(preferred)!=1:return result
            route=preferred[0]; iface=route["dev"]
            result["interface"]=iface
            result["current"]["mode"]="dhcp" if route.get("protocol")=="dhcp" else "static" if route.get("protocol")=="static" else "unknown"
            if route.get("gateway"):
                result["current"]["gateway"]=str(ipaddress.IPv4Address(route["gateway"]))
            addresses=self.legacy_runner(("/usr/sbin/ip","-j","-4","address","show","dev",iface),timeout=3)
            if not addresses.returncode and len(addresses.stdout)<=65536:
                items=[a for r in json.loads(addresses.stdout) if r.get("ifname")==iface
                       for a in r.get("addr_info",[]) if a.get("family")=="inet" and a.get("scope")=="global"]
                matches=[a for a in items if a.get("local")==route.get("prefsrc")]
                selected=matches[0] if len(matches)==1 else items[0] if len(items)==1 else None
                if selected:
                    result["current"]["address"]=str(ipaddress.IPv4Interface(f'{selected["local"]}/{selected["prefixlen"]}'))
            # Actual resolver view, potentially a local resolved stub. It is
            # never reported as a verified upstream or saved Netplan value.
            with open("/etc/resolv.conf","r",encoding="utf-8") as stream:
                raw=stream.read(16385)
            if len(raw)<=16384:
                for line in raw.splitlines():
                    fields=line.split()
                    if len(fields)>=2 and fields[0]=="nameserver":
                        try: addr=str(ipaddress.ip_address(fields[1]))
                        except ValueError: continue
                        if addr not in result["current"]["dns"]:result["current"]["dns"].append(addr)
                        if len(result["current"]["dns"])>=8: break
        except (OSError,ValueError,TypeError,KeyError,AttributeError,subprocess.SubprocessError):
            pass
        return result

    def network_status(self):
        try:
            return super().network_status() | {"preview_supported": True}
        except Rejected:
            return self.runtime_network_status()

    def network_preview(self, fields, actor=None):
        if self.network_status().get("preview_supported") is False:
            raise Rejected(409, "Advanced legacy network configuration is runtime-only")
        return super().network_preview(fields,actor)

    def storage_status(self):
        if self.mounted_uuid() != self.profile["mount_uuid"]:
            raise Rejected(409, "Legacy XFS mount identity changed")
        try:
            mount = self.legacy_runner(("/usr/bin/findmnt", "-rn", "-o", "SOURCE",
                                        "--mountpoint", "/mnt/lancache"), timeout=3)
            if mount.returncode or not re.fullmatch(r"/dev/[A-Za-z0-9_./-]{1,120}", mount.stdout.strip()):
                raise ValueError("Cache mount unavailable")
            device = mount.stdout.strip()
            stats = os.statvfs("/mnt/lancache")
            block = stats.f_frsize or stats.f_bsize
            total = stats.f_blocks * block
            used = (stats.f_blocks - stats.f_bfree) * block
            free = stats.f_bavail * block
            if not 0 <= used <= total <= MAX_BYTES or not 0 <= free <= total:
                raise ValueError("Invalid cache capacity")
            result = self.legacy_runner(("/usr/bin/lsblk", "-J", "--tree", "-b", "-o",
                                         "PATH,SIZE,TYPE,MOUNTPOINTS,FSTYPE,UUID,RO,RM,MAJ:MIN"), timeout=3)
            if result.returncode or len(result.stdout) > 65536:
                raise ValueError("Block inventory unavailable")
            nodes = json.loads(result.stdout)["blockdevices"]
            def descendants(row):
                return [row] + [n for c in row.get("children", []) for n in descendants(c)]
            disks, matches, preparation = [], [], []
            if not isinstance(nodes,list) or len(nodes)>128:
                raise ValueError("Block inventory exceeds safety limit")
            # Verify physical ancestry before offering even a local preparation
            # candidate. A boot/EFI disk is protected even if root is elsewhere.
            root_seen=cache_seen=False
            for root in nodes:
                if root.get("type") != "disk":
                    continue
                rows = descendants(root)
                paths = [r.get("path") for r in rows]
                mountpoints = [mp for r in rows for mp in (r.get("mountpoints") or [])]
                root_seen |= "/" in mountpoints
                cache_seen |= device in paths or "/mnt/lancache" in mountpoints
                matches.extend(r for r in rows if r.get("path") == device)
                system = any(p in ("/","/boot","/boot/efi") for p in mountpoints)
                cache = device in paths or "/mnt/lancache" in mountpoints
                role = "system" if system else "cache" if cache else "additional"
                label = "System / boot disk - PROTECTED" if system else "Current cache disk - PROTECTED" if cache else "Additional disk - NOT enrolled"
                if not system and not cache:
                    candidate = storage_preparation_candidate(root)
                    if candidate:
                        preparation.append(candidate)
                        label = "Standalone disk detected - local inspection required"
                    elif len(rows)>1 or any(mountpoints) or root.get("fstype") or root.get("uuid"):
                        label = "Existing partition, filesystem or mount - do not prepare"
                disks.append({"device": admin_text(root["path"],128), "size_bytes":admin_bytes(root.get("size"),True),
                              "role": role, "label": label})
            if not (root_seen and cache_seen):
                preparation=[]
            dev_size = admin_bytes(matches[0].get("size"),True) if len(matches)==1 else None
            reason = "Legacy XFS growth requires separately validated adaptive enrollment."
            candidate_error = None if root_seen and cache_seen else "System/cache ancestry not verified; independent disk preparation unavailable."
            return {"volume":{"device":device,"filesystem_bytes":total,"device_bytes":dev_size,"used_bytes":used,
                              "available_bytes":free,"can_grow":False,"error":None},
                    "disks":disks,"candidates":[],"preparation_candidates":preparation,"candidate_error":candidate_error,
                    "operations":{
                        "grow":{"supported":False,"available":False,"reason":reason},
                        "add":{"supported":False,"available":False,"reason":"Independent disks do not extend the mounted standalone XFS. Prepare a spare locally; migrate to an approved expandable layout before cache enrollment."},
                        "remove":{"supported":False,"available":False,"reason":"Evacuate and verify data on replacement storage before detaching a disk. No direct removal."},
                        "shrink":{"supported":False,"available":False,"reason":"XFS cannot shrink in place. A supervised migration to a smaller filesystem is required."}}}
        except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError):
            raise Rejected(409, "Legacy storage status unavailable") from None

    def storage_prepare_status(self):
        if not self.legacy_guard_ready():
            return {"available":False,"reason":"Reviewed legacy cache guard is not active."}
        return super().storage_prepare_status()

    def storage_prepare_preview(self,actor):
        if not self.legacy_guard_ready():
            raise Rejected(409,"Reviewed legacy guard is not active")
        return super().storage_prepare_preview(actor)

    def storage_prepare_submit(self,actor,nonce,confirmation):
        if not self.legacy_guard_ready():
            raise Rejected(409,"Reviewed legacy guard is not active")
        return super().storage_prepare_submit(actor,nonce,confirmation)

    def storage_prepare_apply(self,plan):
        if not self.legacy_guard_ready():
            raise Rejected(409,"Reviewed legacy guard is not active")
        return super().storage_prepare_apply(plan)

    def dispatch(self, data):
        if isinstance(data, dict) and data.get("op") in {"storage_preview", "storage_execute"}:
            if not isinstance(data.get("actor"), str) or not ACTOR.fullmatch(data["actor"]):
                raise Rejected(403, "Invalid operator")
            raise Rejected(409, "Legacy storage mutations unavailable")
        return super().dispatch(data)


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
        profile = os.environ.get("XCACHE_OPS_PROFILE", "adaptive")
        if profile == "legacy":
            server.agent = LegacyAgent("/var/lib/xcache-ops", legacy_profile())
        elif profile == "adaptive":
            server.agent = Agent("/var/lib/xcache-ops")
        else:
            raise SystemExit("Unknown host operation profile")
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
