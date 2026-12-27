"""Isolated, reversible XCache DNS synchronization primitives.

No host listener discovery, Unbound reload, or file mutation occurs unless an
operator explicitly constructs a synchronizer with the required callbacks.
"""
from __future__ import annotations

import hashlib
import fcntl
import ipaddress
import json
import os
import shutil
import ssl
import tempfile
import threading
from datetime import datetime, timezone
import urllib.error
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from backend.dns_catalog import canonical_domain, merge_catalog, render_unbound


@dataclass(frozen=True)
class RemoteCatalog:
    version: str
    domains: tuple[str, ...]
    etag: str | None


class CatalogError(RuntimeError):
    pass


class XccCatalogClient:
    """Authenticated HTTPS catalog client; TLS verification is never disabled."""

    def __init__(self, url: str, token: str, timeout: float = 10.0):
        # Parse the endpoint rather than trusting a string prefix. User-info and
        # fragments are rejected so credentials cannot be smuggled in the URL.
        try:
            parsed = urlsplit(url)
            valid_port = parsed.port is None or 1 <= parsed.port <= 65535
        except (TypeError, ValueError):
            valid_port = False
            parsed = None
        if (
            parsed is None or parsed.scheme != "https" or not parsed.hostname
            or parsed.username is not None or parsed.password is not None
            or parsed.fragment or not valid_port
            or any(ord(char) < 33 or ord(char) == 127 for char in url)
            or not isinstance(token, str) or not token or token != token.strip()
            or any(ord(char) < 33 or ord(char) == 127 for char in token)
            or not isinstance(timeout, (int, float)) or isinstance(timeout, bool)
            or not 0 < timeout <= 60
        ):
            raise ValueError("A valid HTTPS URL and runtime token are required")
        self.url, self._token, self.timeout = url, token, float(timeout)
        self._etag: str | None = None
        self._cached: RemoteCatalog | None = None

    @staticmethod
    def _validate_payload(payload: object) -> tuple[str, tuple[str, ...]]:
        if not isinstance(payload, dict) or set(payload) != {"version", "domains"}:
            raise CatalogError("Catalog schema mismatch")
        version, raw_domains = payload["version"], payload["domains"]
        if not isinstance(version, str) or not version.strip() or len(version) > 128:
            raise CatalogError("Catalog version is invalid")
        if not isinstance(raw_domains, list) or len(raw_domains) > 100_000:
            raise CatalogError("Catalog domains are invalid")
        try:
            domains = tuple(sorted({canonical_domain(item) for item in raw_domains}))
        except (TypeError, ValueError):
            raise CatalogError("Catalog contains an invalid domain") from None
        return version, domains

    def fetch(self) -> RemoteCatalog:
        headers = {"Accept": "application/json", "Authorization": f"Bearer {self._token}"}
        if self._etag:
            headers["If-None-Match"] = self._etag
        request = urllib.request.Request(self.url, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout, context=ssl.create_default_context()) as response:
                if response.status != 200:
                    raise CatalogError("Unexpected catalog response")
                payload = json.loads(response.read(2_000_001))
                etag = response.headers.get("ETag")
        except urllib.error.HTTPError as exc:
            if exc.code == 304 and self._cached:
                return self._cached
            if exc.code in (401, 403):
                raise CatalogError("Catalog authentication rejected") from None
            raise CatalogError(f"Catalog request failed ({exc.code})") from None
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, UnicodeDecodeError):
            raise CatalogError("Catalog unavailable or invalid JSON") from None

        version, domains = self._validate_payload(payload)
        result = RemoteCatalog(version, domains, etag)
        self._etag, self._cached = etag, result
        return result


class DnsSynchronizer:
    """Single-lock dry-run/apply/revert with atomic persistence and real rollback."""

    def __init__(
        self, *, mode: str, target: str, config_path: str | Path,
        validate: Callable[[Path], None], reload: Callable[[], None],
        healthy: Callable[[], bool], backup_dir: str | Path | None = None,
    ):
        if mode not in ("internal", "external"):
            raise ValueError("DNS mode must be internal or external")
        self.mode = mode
        self.target = str(ipaddress.IPv4Address(target))
        self.path = Path(config_path)
        self.backup_dir = Path(backup_dir) if backup_dir else self.path.parent / ".xcache-dns-backups"
        self.validate, self.reload, self.healthy = validate, reload, healthy
        self._lock = threading.Lock()
        self.last_error: str | None = None
        self.last_success: str | None = None
        self.last_sync: str | None = None
        self.last_digest: str | None = None
        self.audit: list[dict] = []

    def preview(self, default_catalog: dict, xcc_domains=(), custom_domains=(), *, catalog_version: str) -> dict:
        if self.mode == "external":
            return {"mode": "external", "apply_allowed": False, "reason": "External DNS is read-only"}
        merged = merge_catalog(default_catalog, xcc_domains, custom_domains, self.target)
        rendered = render_unbound(merged)
        return {
            "mode": self.mode, "apply_allowed": True, "catalog_version": catalog_version, "content": rendered,
            "sha256": hashlib.sha256(rendered.encode()).hexdigest(),
            "zone_count": len(merged["zones"]), "record_count": sum(map(len, merged["records"].values())),
            "duplicate_count": len(merged["duplicates"]), "conflicts": merged["conflicts"],
            "duplicates": merged["duplicates"], "orphan_records": merged["orphan_records"],
            "sources": merged["sources"],
        }

    @staticmethod
    def _atomic_write(path: Path, content: bytes, mode: int = 0o640) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
        temp = Path(temp_name)
        try:
            os.fchmod(fd, mode)
            with os.fdopen(fd, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, path)
            dir_fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        finally:
            temp.unlink(missing_ok=True)

    @contextmanager
    def _process_lock(self):
        """Serialize writers across threads, worker processes, and service instances."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = self.path.parent / f".{self.path.name}.xcache.lock"
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def _restore_and_verify(self, previous: bytes | None, mode: int) -> bool:
        """Restore prior bytes and verify that the daemon accepted the restored state."""
        try:
            if previous is None:
                self.path.unlink(missing_ok=True)
            else:
                self._atomic_write(self.path, previous, mode)
                self.validate(self.path)
            self.reload()
            return bool(self.healthy())
        except Exception:
            return False

    def apply(self, preview: dict, *, expected_version: str) -> dict:
        if self.mode != "internal" or not preview.get("apply_allowed"):
            raise CatalogError("Apply is disabled for this DNS mode")
        content = preview.get("content")
        digest = hashlib.sha256(content.encode()).hexdigest() if isinstance(content, str) else ""
        if not digest or digest != preview.get("sha256"):
            raise CatalogError("Preview digest mismatch")
        if not expected_version:
            raise CatalogError("A catalog version is required")
        if preview.get("catalog_version") != expected_version:
            raise CatalogError("Catalog preview is stale; fetch and preview the current version")
        with self._lock, self._process_lock():
            self.last_sync = datetime.now(timezone.utc).isoformat()
            old = self.path.read_bytes() if self.path.exists() else None
            old_mode = self.path.stat().st_mode & 0o777 if self.path.exists() else 0o640
            self.backup_dir.mkdir(parents=True, exist_ok=True)
            backup = self.backup_dir / f"{self.path.name}.{hashlib.sha256(old or b'').hexdigest()}.bak"
            if old is not None and not backup.exists():
                self._atomic_write(backup, old, old_mode)
            try:
                candidate_fd, candidate_name = tempfile.mkstemp(prefix=".xcache-dns-check-", dir=self.path.parent)
                os.close(candidate_fd)
                candidate = Path(candidate_name)
                try:
                    candidate.write_text(content, encoding="utf-8")
                    self.validate(candidate)
                finally:
                    candidate.unlink(missing_ok=True)
                self._atomic_write(self.path, content.encode(), old_mode)
                self.validate(self.path)
                self.reload()
                if not self.healthy():
                    raise CatalogError("DNS health verification failed")
            except Exception as exc:
                rollback_verified = self._restore_and_verify(old, old_mode)
                self.last_error = type(exc).__name__ if rollback_verified else "RollbackVerificationFailed"
                self.audit.append({
                    "action": "apply",
                    "result": "rolled_back" if rollback_verified else "rollback_unverified",
                    "version": expected_version,
                    "failure": type(exc).__name__,
                })
                if rollback_verified:
                    raise CatalogError("DNS apply failed; previous configuration restored and health verified") from None
                raise CatalogError("DNS apply failed; previous file was restored but daemon rollback could not be verified") from None
            self.last_error = None
            self.last_success = self.last_sync
            self.last_digest = digest
            result = {"applied": True, "version": expected_version, "sha256": digest, "backup": str(backup) if old is not None else None}
            self.audit.append({"action": "apply", "result": "success", "version": expected_version, "sha256": digest})
            return result

    def revert(self, backup: str | Path) -> dict:
        if self.mode != "internal":
            raise CatalogError("Revert is disabled for external DNS")
        source = Path(backup)
        if source.is_symlink() or not source.is_file() or source.parent.resolve() != self.backup_dir.resolve():
            raise CatalogError("Unknown backup")
        with self._lock, self._process_lock():
            previous = self.path.read_bytes() if self.path.exists() else None
            mode = self.path.stat().st_mode & 0o777 if self.path.exists() else 0o640
            self.last_sync = datetime.now(timezone.utc).isoformat()
            try:
                data = source.read_bytes()
                candidate_fd, candidate_name = tempfile.mkstemp(prefix=".xcache-dns-revert-", dir=self.path.parent)
                os.close(candidate_fd)
                candidate = Path(candidate_name)
                try:
                    candidate.write_bytes(data)
                    self.validate(candidate)
                finally:
                    candidate.unlink(missing_ok=True)
                self._atomic_write(self.path, data, mode)
                self.validate(self.path)
                self.reload()
                if not self.healthy():
                    raise CatalogError("DNS health verification failed")
            except Exception as exc:
                rollback_verified = self._restore_and_verify(previous, mode)
                self.last_error = type(exc).__name__ if rollback_verified else "RollbackVerificationFailed"
                self.audit.append({
                    "action": "revert",
                    "result": "rolled_back" if rollback_verified else "rollback_unverified",
                    "failure": type(exc).__name__,
                })
                if rollback_verified:
                    raise CatalogError("DNS revert failed; previous configuration restored and health verified") from None
                raise CatalogError("DNS revert failed; previous file was restored but daemon rollback could not be verified") from None
            self.last_error = None
            self.last_success = self.last_sync
            self.last_digest = hashlib.sha256(data).hexdigest()
            self.audit.append({"action": "revert", "result": "success", "sha256": self.last_digest})
            return {"reverted": True, "sha256": self.last_digest}

    def status(self) -> dict:
        return {
            "mode": self.mode, "upstream": None, "cache_target": self.target,
            "last_sync": self.last_sync, "last_success": self.last_success,
            "stale": bool(self.last_sync and self.last_success != self.last_sync),
            "error": self.last_error, "last_digest": self.last_digest,
            "audit": list(self.audit[-100:]),
            "host_listener_state": "unknown",
        }
