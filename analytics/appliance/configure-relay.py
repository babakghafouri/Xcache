#!/usr/bin/env python3
"""Generate a local relay token without printing it or altering dashboard credentials."""
import os
import re
import secrets
import sys
from pathlib import Path
from urllib.parse import urlsplit


def main():
    if len(sys.argv) != 2 or os.geteuid() != 0:
        raise SystemExit("Usage (root): configure-relay.py https://dashboard.example")
    origin = sys.argv[1]
    try:
        parts = urlsplit(origin)
        port = parts.port
    except ValueError:
        raise SystemExit("Invalid origin") from None
    if (parts.scheme not in ("http", "https") or not parts.hostname or parts.path or
            parts.query or parts.fragment or parts.username or parts.password or origin != parts.geturl() or
            any(c.isspace() or c in '"\'#$' for c in origin)):
        raise SystemExit("Specify an exact origin, without a path, e.g. https://dashboard.example")
    if parts.scheme == "http" and parts.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise SystemExit("Use HTTPS for non-loopback dashboard origins")
    p = Path(__file__).resolve().parents[1] / ".env"
    if not p.is_file() or p.is_symlink() or p.stat().st_uid != 0 or p.stat().st_mode & 0o077:
        raise SystemExit("Existing root-owned .env with mode 0600 is required")
    text = p.read_text()
    if any(re.match(r"\s*(?:export\s+)?XCACHE_OPS_", l) for l in text.splitlines()):
        raise SystemExit("Relay configuration already exists. Review it locally; refusing overwrite.")
    matches = re.findall(r"^DASHBOARD_USER=([A-Za-z0-9_.-]{1,72})$", text, flags=re.MULTILINE)
    if len(matches) != 1:
        raise SystemExit("A single literal DASHBOARD_USER is required")
    temp = p.with_name(".env.ops-new")
    fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text.rstrip("\n") + "\nXCACHE_OPS_RELAY=" + secrets.token_hex(32) +
                    "\nXCACHE_OPS_OPERATOR=" + matches[0] + "\nXCACHE_OPS_ORIGIN=" + origin + "\n")
            f.flush()
            os.fsync(f.fileno())
        temp.replace(p)
    finally:
        if temp.exists():
            temp.unlink()
    print("Local relay configured; no credentials printed. Enable the operations Compose override explicitly.")


if __name__ == "__main__":
    main()
