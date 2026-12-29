#!/usr/bin/env python3
"""Root-only exact management origin setup; never print local credentials."""
import fcntl
import os
import re
import secrets
import stat
import sys
import tempfile
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
from backend.ops_origins import management_origins  # noqa: E402

ENV_LIMIT = 256 * 1024
OPS_KEYS = ("XCACHE_OPS_RELAY", "XCACHE_OPS_OPERATOR", "XCACHE_OPS_ORIGIN", "XCACHE_OPS_ORIGINS")


def literal(text, key, required=True):
    matches = [line for line in text.splitlines()
               if re.match(r"\s*(?:export\s+)?" + re.escape(key) + r"\s*=", line)]
    if not matches and not required:
        return None
    if len(matches) != 1 or not matches[0].startswith(key + "="):
        raise ValueError("Expected one literal " + key)
    return matches[0].split("=", 1)[1]


def configure_text(text, args):
    user = literal(text, "DASHBOARD_USER")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,72}", user):
        raise ValueError("A single literal DASHBOARD_USER is required")
    if len(args) == 1 and not args[0].startswith("--"):
        origin = management_origins(args[0])[0].value
        if any(re.match(r"\s*(?:export\s+)?XCACHE_OPS_", l) for l in text.splitlines()):
            raise ValueError("Relay configuration already exists; use --add-origins or --set-additional-origins")
        return (text.rstrip("\n") + "\nXCACHE_OPS_RELAY=" + secrets.token_hex(32) +
                "\nXCACHE_OPS_OPERATOR=" + user + "\nXCACHE_OPS_ORIGIN=" + origin + "\n")
    if not args or args[0] not in ("--add-origins", "--set-additional-origins"):
        raise ValueError("Use one primary origin, --add-origins origins..., or --set-additional-origins origins...")
    if args[0] == "--add-origins" and len(args) == 1:
        raise ValueError("At least one additional exact origin is required")
    token = literal(text, OPS_KEYS[0])
    operator = literal(text, OPS_KEYS[1])
    primary = literal(text, OPS_KEYS[2])
    old = literal(text, OPS_KEYS[3], required=False)
    if not re.fullmatch(r"[a-f0-9]{64}", token) or operator != user:
        raise ValueError("Existing relay/operator configuration invalid")
    existing = management_origins(primary, old or "")
    proposed = [o.value for o in existing[1:]] if args[0] == "--add-origins" else []
    # Exact repeated origins are idempotent; different schemes on the same
    # authority still fail closed in management_origins.
    proposed.extend(args[1:])
    additional = ",".join(dict.fromkeys(v for v in proposed if v != primary))
    management_origins(primary, additional)
    line = OPS_KEYS[3] + "=" + additional
    if old is not None:
        return "\n".join(line if l.startswith(OPS_KEYS[3] + "=") else l for l in text.split("\n"))
    return text.rstrip("\n") + "\n" + line + "\n"


def safe_read(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if (not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or st.st_nlink != 1
                or stat.S_IMODE(st.st_mode) != 0o600 or st.st_size > ENV_LIMIT):
            raise OSError("Expected root-owned, regular .env mode 0600")
        data = f.read(ENV_LIMIT + 1)
        if len(data) > ENV_LIMIT:
            raise OSError("Local configuration too large")
        return data


def update_file(path, args):
    # Shared lock with the password helper; never edit a pending rollback.
    directory = path.parent
    lock_path = directory / ".env.password-lock"
    rollback_path = directory / ".env.password-rollback"
    lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        st = os.fstat(lock_fd)
        if (not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or st.st_nlink != 1
                or stat.S_IMODE(st.st_mode) != 0o600):
            raise OSError("Untrusted management configuration lock")
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if rollback_path.exists() or rollback_path.is_symlink():
            raise OSError("Password recovery pending; resolve it first")
        original = safe_read(path)
        updated = configure_text(original.decode(), args).encode()
        if updated == original:
            return False
        fd, temp = tempfile.mkstemp(prefix=".env.ops-new-", dir=directory)
        try:
            with os.fdopen(fd, "wb") as f:
                os.fchmod(f.fileno(), 0o600)
                f.write(updated)
                f.flush()
                os.fsync(f.fileno())
            if safe_read(path) != original:
                raise OSError("Local configuration changed; retry after review")
            os.replace(temp, path)
            dfd = os.open(directory, os.O_DIRECTORY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
        return True
    finally:
        os.close(lock_fd)


def main():
    if os.geteuid() != 0:
        raise SystemExit("Run as root")
    try:
        changed = update_file(BASE / ".env", sys.argv[1:])
    except (OSError, ValueError, UnicodeError) as exc:
        # Never echo .env, paths with credentials, origin input, or OS errors.
        if isinstance(exc, ValueError) and not isinstance(exc, UnicodeError):
            raise SystemExit(str(exc)) from None
        raise SystemExit("Local management configuration unavailable or busy; review before retrying") from None
    print("Management origins updated locally; no credentials printed." if changed else "Management origins unchanged.")
    print("Recreate the backend under the existing approved Compose project to apply the origin list.")


if __name__ == "__main__":
    main()
