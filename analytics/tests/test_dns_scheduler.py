import asyncio

import pytest

from backend.dns_scheduler import DnsCatalogPoller
from backend.dns_sync import CatalogError, RemoteCatalog


class Client:
    def __init__(self, result=None, error=None):
        self.result = result or RemoteCatalog("v1", ("remote.example",), '"v1"')
        self.error = error

    def fetch(self):
        if self.error:
            raise self.error
        return self.result


class Sync:
    mode = "internal"

    def preview(self, default, xcc, custom, *, catalog_version):
        return {
            "catalog_version": catalog_version,
            "apply_allowed": True,
            "zone_count": len(default["zones"]) + len(xcc) + len(custom),
            "record_count": len(default["records"]) + len(xcc) + len(custom),
            "duplicate_count": 0,
        }


def poller(client=None, **kwargs):
    return DnsCatalogPoller(
        client=client or Client(), synchronizer=Sync(),
        default_catalog={"zones": [{"name": "default.example"}], "records": ["default.example"]},
        **kwargs,
    )


def test_refresh_is_preview_only_and_keeps_unknown_xcc_profile_unavailable():
    item = poller()
    state = asyncio.run(item.run_once())
    assert state["last_success"] is not None
    assert state["stale"] is False
    assert state["xcc_profile_state"] == "unavailable"
    assert state["counts"]["xcc_domains"] is None
    assert state["preview_available"] is True
    # The live authenticated XCC domains must participate in the preview,
    # not merely appear as a diagnostic count.
    assert state["counts"]["zones"] == 2
    assert state["apply_is_automatic"] is False


def test_exact_xcc_profile_is_included_only_when_explicitly_available():
    item = poller(xcc_profile_available=True, xcc_domains=lambda: ["one.example", "two.example"])
    state = asyncio.run(item.run_once())
    assert state["xcc_profile_state"] == "available"
    assert state["counts"]["xcc_domains"] == 2


def test_failed_refresh_retains_last_good_preview_and_marks_state_stale():
    client = Client()
    item = poller(client)
    asyncio.run(item.run_once())
    previous = item.preview
    client.error = OSError("private transport detail")
    with pytest.raises(CatalogError, match="previous preview retained"):
        asyncio.run(item.run_once())
    assert item.preview is previous
    assert item.status()["stale"] is True
    assert item.status()["last_error"] == "OSError"


def test_polling_interval_is_fixed_at_sixty_seconds():
    with pytest.raises(ValueError):
        poller(interval_seconds=30)


def test_periodic_loop_stops_without_applying():
    async def scenario():
        item = poller()
        stop = asyncio.Event()
        task = asyncio.create_task(item.run_forever(stop))
        for _ in range(100):
            if item.preview is not None:
                break
            await asyncio.sleep(0.001)
        stop.set()
        await task
        assert item.preview is not None
        assert item.status()["apply_is_automatic"] is False
    asyncio.run(scenario())
