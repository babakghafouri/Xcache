"""Isolated, reversible XCache DNS synchronization primitives.

No host listener discovery, Unbound reload, or file mutation occurs unless an
operator explicitly constructs a synchronizer with the required callbacks.
"""
from __future__ import annotations

import hashlib
import ipaddress
import os
import ssl
import tempfile
import threading
from datetime import datetime, timezone
import urllib.error
import urllib.request
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from backend.dns_catalog import canonical_domain, merge_catalog, render_unbound


@dataclass(frozen=True)
class RemoteCatalog:
    version: str
    domains: tuple[str, ...]
    etag: str
    addresses: tuple[str, ...] = ()


class CatalogError(RuntimeError):
    pass


class XccCatalogClient:
    """Authenticated HTTPS catalog client; TLS verification is never disabled."""

    def __init__(self, url: str, token: str, timeout: float = 10.0, addresses: str = "members"):
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
            raise ValueError("A valid HTTPS catalog URL is required")
        if not token or any(char in token for char in "\\r\\n"):
            raise ValueError("A runtime bearer token is required")
        if addresses != "members":
            raise ValueError("Unsupported XCC address selector")
        self.url, self._token, self.timeout = url, token, timeout
        self.addresses = addresses
        self._etag: str | None = None
        self._cached: RemoteCatalog | None = None

    @staticmethod
    def _validate_payload(payload: str) -> tuple[str, tuple[str, ...], tuple[str, ...]]:
        """Validate the versioned XCC list protocol; never interpret received text as commands."""
        lines = payload.splitlines()
        if not lines or lines[0] != "XCC DNS list 1":
            raise CatalogError("Catalog protocol version mismatch")
        domains, addresses = set(), set()
        ended = False
        for line in lines[1:]:
            if line == "end":
                ended = True
                continue
            if ended:
                raise CatalogError("Catalog contains trailing data")
            fields = line.split()
            if len(fields) != 2:
                raise CatalogError("Catalog record schema mismatch")
            kind, value = fields
            if kind == "ip":
                try:
                    addresses.add(str(ipaddress.IPv4Address(value)))
                except ipaddress.AddressValueError:
                    raise CatalogError("Catalog contains an invalid address") from None
            elif kind == "name":
                try:
                    domains.add(canonical_domain(value))
                except (TypeError, ValueError):
                    raise CatalogError("Catalog contains an invalid domain") from None
            else:
                raise CatalogError("Catalog record type is invalid")
        if not ended:
            raise CatalogError("Catalog response is incomplete")
        if domains and not addresses:
            raise CatalogError("Catalog has domains but no cache addresses")
        if len(domains) > 100_000 or len(addresses) > 64:
            raise CatalogError("Catalog exceeds supported limits")
        return "1", tuple(sorted(domains)), tuple(sorted(addresses))

    def fetch(self) -> RemoteCatalog:
        parts = urlsplit(self.url)
        query = dict(parse_qsl(parts.query, keep_blank_values=True))
        query.update({"format": "list", "addresses": self.addresses})
        url = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))
        headers = {"Accept": "text/plain", "Authorization": f"Bearer {self._token}"}
        if self._etag:
            headers["If-None-Match"] = self._etag
        request = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout, context=ssl.create_default_context()) as response:
                if response.status != 200:
                    raise CatalogError("Unexpected catalog response")
                body = response.read(2_000_001)
                if len(body) > 2_000_000:
                    raise CatalogError("Catalog response exceeds size limit")
                etag = response.headers.get("ETag")
        except urllib.error.HTTPError as exc:
            if exc.code == 304:
                if self._cached is None:
                    raise CatalogError("Catalog returned 304 without a cached version") from None
                return self._cached
            if exc.code in (401, 403):
                raise CatalogError("Catalog authentication rejected") from None
            raise CatalogError(f"Catalog request failed ({exc.code})") from None
        except (urllib.error.URLError, TimeoutError, OSError, UnicodeDecodeError):
            raise CatalogError("Catalog unavailable or invalid") from None

        if not isinstance(etag, str) or not etag.strip() or len(etag) > 256:
            raise CatalogError("Catalog response is missing a valid ETag")
        try:
            payload = body.decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            raise CatalogError("Catalog response is not UTF-8") from None
        version, domains, addresses = self._validate_payload(payload)
        result = RemoteCatalog(version, domains, etag, addresses)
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

    def preview(self, default_catalog: dict, xcc_domains=(), custom_domains=()) -> dict:
        if self.mode == "external":
            return {"mode": "external", "apply_allowed": False, "reason": "External DNS is read-only"}
        merged = merge_catalog(default_catalog, xcc_domains, custom_domains, self.target)
        rendered = render_unbound(merged)
        return {
            "mode": self.mode, "apply_allowed": True, "content": rendered,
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

    def apply(self, preview: dict, *, expected_version: str) -> dict:
        if self.mode != "internal" or not preview.get("apply_allowed"):
            raise CatalogError("Apply is disabled for this DNS mode")
        content = preview.get("content")
        digest = hashlib.sha256(content.encode()).hexdigest() if isinstance(content, str) else ""
        if not digest or digest != preview.get("sha256"):
            raise CatalogError("Preview digest mismatch")
        if not expected_version:
            raise CatalogError("A catalog version is required")
        with self._lock:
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
                if old is None:
                    self.path.unlink(missing_ok=True)
                else:
                    self._atomic_write(self.path, old, old_mode)
                try:
                    self.reload()
                except Exception:
                    pass
                self.last_error = type(exc).__name__
                self.audit.append({"action": "apply", "result": "rolled_back", "version": expected_version})
                raise CatalogError("DNS apply failed; previous configuration restored") from None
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
        if not source.is_file() or source.parent.resolve() != self.backup_dir.resolve():
            raise CatalogError("Unknown backup")
        with self._lock:
            previous = self.path.read_bytes() if self.path.exists() else None
            mode = self.path.stat().st_mode & 0o777 if self.path.exists() else 0o640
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
            except Exception:
                if previous is not None:
                    self._atomic_write(self.path, previous, mode)
                    try:
                        self.reload()
                    except Exception:
                        pass
                raise CatalogError("DNS revert failed; current configuration restored") from None
            self.audit.append({"action": "revert", "result": "success", "sha256": hashlib.sha256(data).hexdigest()})
            return {"reverted": True, "sha256": hashlib.sha256(data).hexdigest()}

    def status(self) -> dict:
        return {
            "mode": self.mode, "upstream": None, "cache_target": self.target,
            "last_sync": self.last_sync, "last_success": self.last_success,
            "stale": bool(self.last_sync and self.last_success != self.last_sync),
            "error": self.last_error, "last_digest": self.last_digest,
            "audit": list(self.audit[-100:]),
            "host_listener_state": "unknown",
        }
