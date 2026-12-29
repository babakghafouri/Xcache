#!/usr/bin/python3
"""Root-enrolled, offline, same-release APT upgrade of exact existing packages.

Never modifies APT sources, enables a service, reboots, or installs on import.
All inputs are root-owned fixed paths. No web request provides commands, files,
repository URLs, package names, or flags.
"""
import contextlib
import datetime as dt
import email.utils
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import time

ROOT = Path("/var/lib/xcache-os-upgrade")
PLAN = ROOT / "approved.json"
BUNDLE = ROOT / "bundle"
STATE = ROOT / "status.json"
ACTIVE = ROOT / "active.json"
ACTIVATION = Path("/var/lib/xcache-ops/os-upgrade-activation.json")
CONFIG = ROOT / "apt.conf"
STATUS = Path("/var/lib/dpkg/status")
MACHINE = Path("/etc/machine-id")
HELPER = "/usr/local/lib/xcache-ops/os-upgrade.py"
ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C", "DEBIAN_FRONTEND": "noninteractive"}
HEX = re.compile(r"[a-f0-9]{64}\Z")
NAME = re.compile(r"[a-z0-9][a-z0-9+.-]{1,127}\Z")
VER = re.compile(r"[0-9][A-Za-z0-9.+:~\-]{0,127}\Z")
CODENAME = re.compile(r"[a-z0-9][a-z0-9.-]{0,63}\Z")
ARCH = re.compile(r"[a-z0-9][a-z0-9-]{0,31}\Z")
PARENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,255}\Z")
# Default deny critical infrastructure even if someone includes it in a plan.
PROTECTED = re.compile(
    r"^(?:linux(?:-|$)|initramfs|grub|shim|boot|firmware|microcode|systemd|udev|libudev|"
    r"libsystemd|docker|containerd|runc|podman|iptables|nftables|netplan|network|"
    r"ifupdown|iproute|iputils|openssh|ssh|sudo|pam|libpam|libc6|libc-bin|libgcc|"
    r"libssl|openssl|dpkg|apt|python3|bash|dash|coreutils|util-linux|mount|"
    r"lvm|mdadm|xfsprogs|e2fsprogs|cryptsetup|clickhouse|nginx|unbound|xcache|"
    r"cloud-init|dbus|systemd-resolved|resolvconf|isc-dhcp|dhcpcd|net-tools|"
    r"libnss|passwd|login|libseccomp|open-vm-tools|rsyslog|cron|needrestart)"
)

class Refuse(Exception):
    """The operation refused; never exposes raw command output."""

def require(flag, message):
    if not flag:
        raise Refuse(message)

def secure_dir(path):
    s = path.lstat()
    require(stat.S_ISDIR(s.st_mode) and s.st_uid == 0 and not s.st_mode & 0o077,
            "unsafe transaction directory")
    return path

def checked(path, maximum=None):
    f = os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb")
    try:
        s = os.fstat(f.fileno())
        require(stat.S_ISREG(s.st_mode) and s.st_uid == 0 and not s.st_mode & 0o022 and s.st_nlink == 1,
                "unsafe transaction input")
        require(maximum is None or s.st_size <= maximum, "transaction input too large")
        return f
    except Exception:
        f.close()
        raise

def read(path, maximum=1024*1024):
    with checked(path, maximum) as f:
        return f.read(maximum+1)

def sha(path, maximum=None):
    with checked(path, maximum) as f:
        h = hashlib.sha256()
        for block in iter(lambda: f.read(1024*1024), b""):
            h.update(block)
        return h.hexdigest()

def write_atomic(path, data):
    tmp = path.with_name("." + path.name + "." + secrets.token_hex(12))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        tmp.unlink(missing_ok=True)

def json_write(path, data):
    write_atomic(path, (json.dumps(data, sort_keys=True) + "\n").encode())

def json_read(path):
    def pairs(xs):
        result = {}
        for k, v in xs:
            require(k not in result, "duplicate JSON key")
            result[k] = v
        return result
    return json.loads(read(path).decode("utf-8"), object_pairs_hook=pairs)

def run(argv, timeout=30, apt=False):
    env = dict(ENV)
    if apt:
        env["APT_CONFIG"] = str(CONFIG)
    p = subprocess.run(argv, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                       text=True, timeout=timeout, check=False)
    if p.returncode != 0:
        # Root-only troubleshooting detail; never exposed through --status.
        text = f"{Path(argv[0]).name} exit={p.returncode}\n{p.stderr[-8192:]}\n{p.stdout[-8192:]}"
        write_atomic(ROOT / "diagnostic.log", text.encode("utf-8", errors="replace"))
        raise Refuse(f"fixed {Path(argv[0]).name} command failed")
    return p.stdout

def release_os():
    vals = {}
    for line in Path("/etc/os-release").read_text().splitlines():
        if "=" in line:
            k, val = line.split("=", 1)
            vals[k] = val.strip('"')
    return vals["ID"], vals["VERSION_CODENAME"]

def approved(now=None):
    now = time.time() if now is None else now
    p = json_read(PLAN)
    fields = {"machine_id", "os_id", "codename", "arch", "expires", "reviewed", "recovery",
              "status_sha256", "release_sha256", "keyring_sha256", "packages_path", "packages"}
    require(isinstance(p, dict) and set(p) == fields, "invalid approval fields")
    for field in ("status_sha256", "release_sha256", "keyring_sha256"):
        require(isinstance(p[field], str) and HEX.fullmatch(p[field]), "invalid digest")
    require(type(p["expires"]) is int and type(p["reviewed"]) is int and
            p["reviewed"] <= now < p["expires"] <= p["reviewed"] + 3600, "approval expired or too long")
    require(isinstance(p["machine_id"], str) and re.fullmatch(r"[a-f0-9]{32}", p["machine_id"]) and
            p["machine_id"] == MACHINE.read_text().strip() and
            (p["os_id"], p["codename"]) == release_os() and
            isinstance(p["codename"], str) and CODENAME.fullmatch(p["codename"]) and
            isinstance(p["arch"], str) and ARCH.fullmatch(p["arch"]) and
            p["arch"] == run(("/usr/bin/dpkg", "--print-architecture")).strip(),
            "approval does not match this host/release")
    r = p["recovery"]
    require(isinstance(r, dict) and set(r) == {"snapshot_id", "console_verified", "disks_verified",
                                                 "isolated_rehearsal_verified"} and
            all(r[x] is True for x in ("console_verified", "disks_verified", "isolated_rehearsal_verified"))
            and isinstance(r["snapshot_id"], str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,100}", r["snapshot_id"]),
            "independent recovery attestation required")
    require(isinstance(p["packages_path"], str) and PARENT.fullmatch(p["packages_path"])
            and all(x not in {"", ".", ".."} for x in p["packages_path"].split("/"))
            and p["packages_path"].endswith("/Packages"), "invalid signed index path")
    records = p["packages"]
    require(isinstance(records, list) and 1 <= len(records) <= 25, "review 1–25 packages")
    names = set()
    for x in records:
        require(isinstance(x, dict) and set(x) == {"name", "from", "to", "arch", "sha256", "size"},
                "invalid package approval")
        require(isinstance(x["name"], str) and NAME.fullmatch(x["name"]) and not PROTECTED.match(x["name"])
                and x["name"] not in names, "protected/duplicate package")
        require(all(isinstance(x[k], str) and VER.fullmatch(x[k]) for k in ("from", "to")) and
                x["from"] != x["to"], "invalid package version")
        require(x["arch"] in (p["arch"], "all") and isinstance(x["sha256"], str)
                and HEX.fullmatch(x["sha256"]) and type(x["size"]) is int and 0 < x["size"] <= 512*1024*1024,
                "invalid package identity")
        require(subprocess.run(("/usr/bin/dpkg", "--compare-versions", x["to"], "gt", x["from"]),
                               env=ENV, check=False).returncode == 0, "not an upgrade")
        names.add(x["name"])
    return p

def control_records(raw):
    """Strict Debian control parser. Continuations preserve Release checksum lists."""
    fields = {}
    last = None
    for line in raw.decode("utf-8").splitlines() + [""]:
        if not line:
            if fields:
                yield fields
                fields, last = {}, None
        elif line[0].isspace():
            require(last is not None, "malformed metadata continuation")
            fields[last] += "\n" + line.strip()
        else:
            require(":" in line, "malformed signed metadata")
            key, value = line.split(":", 1)
            require(re.fullmatch(r"[A-Za-z0-9-]+", key) and key not in fields, "duplicate metadata field")
            fields[key], last = value.strip(), key

def package_files(p, now=None):
    now = time.time() if now is None else now
    secure_dir(BUNDLE)
    secure_dir(BUNDLE / "debs")
    release, signature, keyring, index = (BUNDLE / q for q in ("Release", "Release.gpg", "keyring.gpg", "Packages"))
    require(sha(release, 1024*1024) == p["release_sha256"] and
            sha(keyring, 4*1024*1024) == p["keyring_sha256"], "signed-release or key pin changed")
    read(signature, 128*1024)
    run(("/usr/bin/gpgv", "--keyring", str(keyring), str(signature), str(release)), timeout=20)
    releases = list(control_records(read(release)))
    require(len(releases) == 1, "invalid Release")
    r = releases[0]
    # Ubuntu security/updates pockets may suffix the suite, but the codename
    # remains the currently installed release. Require a still-valid Release.
    require(r.get("Codename") == p["codename"] and
            p["arch"] in r.get("Architectures", "").split() and
            "Date" in r and "Valid-Until" in r, "wrong or undated signed release")
    date = email.utils.parsedate_to_datetime(r["Date"]).timestamp()
    until = email.utils.parsedate_to_datetime(r["Valid-Until"]).timestamp()
    require(date <= now + 300 and now < until and date < until, "signed release expired or not yet valid")
    matches = [line.split() for line in r.get("SHA256", "").splitlines()
               if len(line.split()) == 3 and line.split()[2] == p["packages_path"]]
    require(len(matches) == 1 and HEX.fullmatch(matches[0][0]) and
            matches[0][1].isdigit(), "signed index digest missing")
    index_data = read(index, 128*1024*1024)
    require(len(index_data) == int(matches[0][1]) and hashlib.sha256(index_data).hexdigest() == matches[0][0],
            "signed index changed")
    wanted = {(x["name"], x["to"], x["arch"]): x for x in p["packages"]}
    found = {}
    for entry in control_records(index_data):
        k = (entry.get("Package"), entry.get("Version"), entry.get("Architecture"))
        if k not in wanted:
            continue
        x = wanted[k]
        require(k not in found and entry.get("SHA256") == x["sha256"] and entry.get("Size") == str(x["size"]),
                "signed package pin mismatch")
        found[k] = x
    require(set(found) == set(wanted), "approved package absent from signed index")
    result = []
    for x in p["packages"]:
        file = BUNDLE / "debs" / (x["sha256"] + ".deb")
        with checked(file, x["size"]) as f:
            require(os.fstat(f.fileno()).st_size == x["size"], "package size mismatch")
        require(sha(file, x["size"]) == x["sha256"], "package digest mismatch")
        for field, expected in (("Package", x["name"]), ("Version", x["to"]), ("Architecture", x["arch"])):
            require(run(("/usr/bin/dpkg-deb", "--field", str(file), field)).strip() == expected,
                    "package identity mismatch")
        result.append(str(file))
    return result

def installed(name):
    value = run(("/usr/bin/dpkg-query", "-W", "-f=${db:Status-Abbrev}\\t${Version}\\t${Architecture}",
                 name))
    cols = value.split("\t")
    require(len(cols) == 3 and cols[0] == "ii ", "package not fully installed")
    return cols[1], cols[2]

def inventory():
    out = run(("/usr/bin/dpkg-query", "-W", "-f=${binary:Package}\\t${db:Status-Abbrev}\\t${Version}\\t${Architecture}\\n"), timeout=30)
    result = {}
    for line in out.splitlines():
        cols = line.split("\t")
        require(len(cols) == 4 and cols[0] not in result, "invalid package inventory")
        result[cols[0]] = tuple(cols[1:])
    return result

def verify_inventory(p, after=False):
    for x in p["packages"]:
        require(installed(x["name"]) == (x["to"] if after else x["from"], x["arch"]),
                "installed package version/architecture changed")

def prepare_config(job):
    work = ROOT / ("apt-" + job)
    work.mkdir(mode=0o700)
    for path in (work / "archives", work / "archives" / "partial", work / "lists", work / "lists" / "partial",
                 work / "empty", work / "methods"):
        path.mkdir(mode=0o700)
    for filename in ("empty.conf", "empty.sources"):
        write_atomic(work / filename, b"")
    # apt needs its local file/copy acquisition path even for local .debs.
    # Only these fixed installed transport methods are exposed: HTTP/HTTPS,
    # FTP, mirrors, and other remote acquisition methods cannot be launched.
    for name in ("file", "copy", "store"):
        target = Path("/usr/lib/apt/methods") / name
        st = target.stat()
        require(stat.S_ISREG(st.st_mode) and st.st_uid == 0 and not st.st_mode & 0o022 and st.st_mode & 0o111,
                "untrusted APT local transport")
        (work / "methods" / name).symlink_to(target)
    # APT_CONFIG is read before apt.conf.d; these fixed paths prevent importing
    # global hooks, sources, caches, downloaded dependency candidates or network.
    config = f'''
Dir::Etc::parts "{work}/empty";
Dir::Etc::main "{work}/empty.conf";
Dir::Etc::sourcelist "{work}/empty.sources";
Dir::Etc::sourceparts "{work}/empty";
Dir::State::lists "{work}/lists/";
Dir::Cache::archives "{work}/archives/";
Dir::Bin::methods "{work}/methods/";
Dir::Cache::pkgcache "";
Dir::Cache::srcpkgcache "";
Acquire::AllowInsecureRepositories "false";
Acquire::AllowDowngradeToInsecureRepositories "false";
APT::Get::AllowUnauthenticated "false";
APT::Get::List-Cleanup "false";
APT::Get::AutomaticRemove "false";
APT::Install-Recommends "false";
APT::Install-Suggests "false";
APT::Get::Show-Upgraded "true";
DPkg::Lock::Timeout "0";
DPkg::Options {{ "--force-confold"; }};
#clear DPkg::Pre-Invoke;
#clear DPkg::Post-Invoke;
#clear DPkg::Pre-Install-Pkgs;
DPkg::Pre-Invoke {{ "/usr/bin/python3 -I {HELPER} --precheck"; }};
'''
    write_atomic(CONFIG, config.encode())

def apt_argv(files, simulation=False):
    return ["/usr/bin/apt-get", *(["-s"] if simulation else ["-y"]),
            "--no-install-recommends", "--no-remove", "install", *files]

def verify_simulation(output, p):
    expected = {x["name"]: (x["from"], x["to"]) for x in p["packages"]}
    installs = {}
    configs = set()
    for line in output.splitlines():
        require(not line.startswith(("Remv ", "Purg ")), "simulation contains removals")
        if line.startswith("Inst "):
            m = re.fullmatch(r"Inst ([a-z0-9][a-z0-9+.-]+)(?::[a-z0-9-]+)? \[([^\]]+)\] \(([^\s()]+)[^()\r\n]*\)(?: \[\])?", line)
            require(m is not None and m[1] not in installs, "unexpected/new simulation install")
            installs[m[1]] = (m[2], m[3])
        elif line.startswith("Conf "):
            m = re.fullmatch(r"Conf ([a-z0-9][a-z0-9+.-]+)(?::[a-z0-9-]+)? \(([^\s()]+)[^()\r\n]*\)", line)
            require(m is not None and m[1] in expected and m[2] == expected[m[1]][1],
                    "unexpected configuration")
            configs.add(m[1])
    require(installs == expected and configs == set(expected), "simulation differs from exact reviewed plan")

@contextlib.contextmanager
def lock():
    secure_dir(ACTIVATION.parent)
    fd = os.open(ACTIVATION.parent / "maintenance.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        s = os.fstat(fd)
        require(stat.S_ISREG(s.st_mode) and s.st_uid == 0 and s.st_nlink == 1 and not s.st_mode & 0o077, "unsafe worker lock")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)

def stage(job, phase, **extra):
    # Unknown byte/maintainer-script progress stays indeterminate. A verified
    # installed inventory is the only legitimate 100 percent.
    status = {"id": job, "phase": phase, "percent": 100 if phase == "completed" else None,
              "updated_at": int(time.time()), **extra}
    json_write(STATE, status)

def precheck():
    # APT calls this fixed hook under its own frontend/dpkg transaction locks,
    # after resolving and before invoking dpkg. It refuses a stale package DB
    # even if a separate apt process ran between our simulation and apt lock.
    active = json_read(ACTIVE)
    require(set(active) == {"id", "status_sha256"} and HEX.fullmatch(active["status_sha256"])
            and active["status_sha256"] == sha(STATUS, 64*1024*1024), "package database changed before commit")

def take_activation():
    secure_dir(ACTIVATION.parent)
    a = json_read(ACTIVATION)
    require(isinstance(a, dict) and set(a) == {"id", "plan_sha", "expires"} and
            isinstance(a["id"], str) and re.fullmatch(r"[a-f0-9]{32}", a["id"]) and
            isinstance(a["plan_sha"], str) and HEX.fullmatch(a["plan_sha"]) and
            type(a["expires"]) is int and time.time() < a["expires"] <= time.time()+120,
            "missing or expired browser activation")
    # The privileged agent writes this in its existing root-only StateDirectory.
    # A different root plan cannot be swapped in after browser approval.
    require(sha(PLAN, 1024*1024) == a["plan_sha"], "approved plan changed after confirmation")
    ACTIVATION.unlink()
    fd = os.open(ACTIVATION.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    return a

def apply():
    secure_dir(ROOT)
    with lock():
        require(PLAN.exists() and not ACTIVE.exists(), "no fresh approval or recovery required")
        activation = take_activation()
        job = activation["id"]
        attempted = False
        consumed = False
        try:
            require(not ACTIVE.exists(), "an interrupted prior transaction requires local recovery")
            stage(job, "verifying")
            p = approved()
            require(sha(PLAN, 1024*1024) == activation["plan_sha"], "approved plan changed during review")
            require(sha(STATUS, 64*1024*1024) == p["status_sha256"], "reviewed package database changed")
            require(not run(("/usr/bin/dpkg", "--audit")).strip(), "package database requires repair")
            files = package_files(p)
            verify_inventory(p)
            before = inventory()
            expected = dict(before)
            for x in p["packages"]:
                keys = [k for k in expected if k in (x["name"], x["name"] + ":" + x["arch"])]
                require(len(keys) == 1, "ambiguous package inventory")
                expected[keys[0]] = ("ii ", x["to"], x["arch"])
            prepare_config(job)
            stage(job, "simulating")
            verify_simulation(run(apt_argv(files, True), timeout=120, apt=True), p)
            require(time.time() < p["expires"] and sha(PLAN, 1024*1024) == activation["plan_sha"]
                    and sha(STATUS, 64*1024*1024) == p["status_sha256"],
                    "review expired or changed during simulation")
            # Consume before any dpkg write. Keep approval as a root-only audit
            # record. No retry can reuse it, even after unsuccessful invocation.
            os.rename(PLAN, ROOT / ("consumed-" + job + ".json"))
            fd = os.open(ROOT, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
            consumed = True
            json_write(ACTIVE, {"id": job, "status_sha256": p["status_sha256"]})
            stage(job, "applying", package_count=len(files))
            attempted = True
            run(apt_argv(files), timeout=900, apt=True)
            stage(job, "verifying-result", package_count=len(files))
            verify_inventory(p, True)
            require(inventory() == expected, "package inventory changed outside reviewed transaction")
            require(not run(("/usr/bin/dpkg", "--audit")).strip(), "package database audit failed")
            ACTIVE.unlink()
            stage(job, "completed", package_count=len(files), verified=True)
        except Exception as exc:
            # Package maintainer scripts can mutate files/services; never claim
            # automatic rollback, and never retry a consumed transaction.
            message = str(exc) if isinstance(exc, Refuse) else type(exc).__name__
            stage(job, "recovery-required" if attempted else "refused",
                  error=message, approved_plan_consumed=consumed, recovery_required=attempted)
            raise

def status():
    secure_dir(ROOT)
    record = json_read(STATE) if STATE.exists() else None
    # An interrupted transaction must not look complete or be restartable.
    if ACTIVE.exists() and record and record.get("phase") not in {"applying", "verifying-result", "recovery-required"}:
        record = {"phase": "recovery-required", "percent": None, "recovery_required": True}
    ready, plan_sha, package_count, expires, packages = False, None, 0, None, []
    if PLAN.is_file() and not ACTIVE.exists() and not ACTIVATION.exists():
        try:
            first = sha(PLAN, 1024*1024)
            p = approved()
            require(first == sha(PLAN, 1024*1024) and sha(STATUS, 64*1024*1024) == p["status_sha256"],
                    "approval changed")
            verify_inventory(p)
            ready, plan_sha, package_count, expires = True, first, len(p["packages"]), p["expires"]
            packages = [{k: entry[k] for k in ("name","from","to","arch")} for entry in p["packages"]]
        except Exception:
            pass
    return {"supported": ready, "plan_sha": plan_sha, "package_count": package_count,
            "expires": expires, "packages": packages, "job": record,
            "requires_external_recovery": True}

def main():
    require(os.geteuid() == 0, "root only")
    secure_dir(ROOT)
    args = sys.argv[1:]
    if args == ["--apply"]:
        apply()
    elif args == ["--precheck"]:
        precheck()
    elif args == ["--status"]:
        print(json.dumps(status()))
    else:
        raise Refuse("unsupported fixed operation")

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(str(exc) if isinstance(exc, Refuse) else type(exc).__name__, file=sys.stderr)
        sys.exit(1)
