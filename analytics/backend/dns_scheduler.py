"""Periodic, read-only DNS catalog reconciliation preview.

The poller refreshes the authenticated XCC catalog every interval and computes
an immutable preview. It never applies configuration; apply remains an
explicit, separately authorized operator action. Missing XCC provenance is
represented as unavailable and never replaced with guessed domains.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Callable

from backend.dns_sync import CatalogError, DnsSynchronizer, XccCatalogClient


class DnsCatalogPoller:
    def __init__(
        self,
        *,
        client: XccCatalogClient,
        synchronizer: DnsSynchronizer,
        default_catalog: dict,
        custom_domains: Callable[[], list[str]] = lambda: [],
        xcc_profile_available: bool = False,
        xcc_domains: Callable[[], list[str]] = lambda: [],
        interval_seconds: int = 60,
    ):
        if isinstance(interval_seconds, bool) or not isinstance(interval_seconds, int) or interval_seconds != 60:
            raise ValueError("DNS catalog polling interval must be exactly 60 seconds")
        self.client = client
        self.synchronizer = synchronizer
        self.default_catalog = default_catalog
        self.custom_domains = custom_domains
        self.xcc_profile_available = xcc_profile_available
        self.xcc_domains = xcc_domains
        self.interval_seconds = interval_seconds
        self._lock = asyncio.Lock()
        self.preview: dict | None = None
        self.last_sync: str | None = None
        self.last_success: str | None = None
        self.last_error: str | None = None
        self.last_version: str | None = None
        self.last_counts: dict = {}

    async def run_once(self) -> dict:
        async with self._lock:
            self.last_sync = datetime.now(timezone.utc).isoformat()
            try:
                remote = await asyncio.to_thread(self.client.fetch)
                # The authenticated catalog is the live XCC enabled-domain
                # source. Merge it with the independently verified profile
                # export when available; never substitute a historical list.
                profile_domains = set(self.xcc_domains()) if self.xcc_profile_available else set()
                xcc = sorted(set(remote.domains) | profile_domains)
                custom = self.custom_domains()
                preview = self.synchronizer.preview(
                    self.default_catalog,
                    xcc,
                    custom,
                    catalog_version=remote.version,
                )
                preview["xcc_profile_state"] = "available" if self.xcc_profile_available else "unavailable"
                # This metric is specifically the verified profile export; live
                # API domains remain separately visible as remote_domain_count.
                preview["xcc_domain_count"] = len(profile_domains) if self.xcc_profile_available else None
                preview["custom_domain_count"] = len(set(custom))
                preview["remote_domain_count"] = len(remote.domains)
                self.preview = preview
                self.last_version = remote.version
                self.last_success = self.last_sync
                self.last_error = None
                self.last_counts = {
                    "zones": preview.get("zone_count", 0),
                    "records": preview.get("record_count", 0),
                    "remote_domains": len(remote.domains),
                    "xcc_domains": preview["xcc_domain_count"],
                    "custom_domains": preview["custom_domain_count"],
                    "duplicates": preview.get("duplicate_count", 0),
                }
                return self.status()
            except Exception as exc:
                # Do not expose URLs, response bodies, or credentials in state/logs.
                self.last_error = type(exc).__name__ if isinstance(exc, (CatalogError, OSError, ValueError)) else "CatalogRefreshFailed"
                raise CatalogError("DNS catalog refresh failed; previous preview retained") from None

    async def run_forever(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                await self.run_once()
            except CatalogError:
                pass
            try:
                await asyncio.wait_for(stop.wait(), timeout=self.interval_seconds)
            except asyncio.TimeoutError:
                continue

    def status(self) -> dict:
        return {
            "mode": self.synchronizer.mode,
            "enabled": True,
            "interval_seconds": self.interval_seconds,
            "last_sync": self.last_sync,
            "last_success": self.last_success,
            "stale": self.last_sync is not None and self.last_success != self.last_sync,
            "last_error": self.last_error,
            "catalog_version": self.last_version,
            "counts": dict(self.last_counts),
            "xcc_profile_state": "available" if self.xcc_profile_available else "unavailable",
            "preview_available": self.preview is not None,
            "apply_is_automatic": False,
        }
