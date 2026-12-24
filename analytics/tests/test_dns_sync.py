import urllib.error
from pathlib import Path

import pytest

from backend.dns_sync import CatalogError, DnsSynchronizer, XccCatalogClient


def synchronizer(tmp_path, *, healthy=lambda: True, validate=lambda path: None, reload=lambda: None, mode="internal"):
    return DnsSynchronizer(mode=mode, target="192.0.2.44", config_path=tmp_path / "unbound.conf",
                           backup_dir=tmp_path / "backups", validate=validate, reload=reload, healthy=healthy)


def preview():
    return {"apply_allowed": True, "content": "server:\n", "sha256": __import__("hashlib").sha256(b"server:\n").hexdigest()}


def test_external_mode_is_read_only(tmp_path):
    engine = synchronizer(tmp_path, mode="external")
    with pytest.raises(CatalogError):
        engine.apply(preview(), expected_version="v1")
    assert not (tmp_path / "unbound.conf").exists()


def test_apply_is_atomic_backed_up_and_reversible(tmp_path):
    engine = synchronizer(tmp_path)
    path = tmp_path / "unbound.conf"
    path.write_text("server:\n  verbosity: 1\n")
    result = engine.apply(preview(), expected_version="v1")
    assert result["applied"] and Path(result["backup"]).read_text() == "server:\n  verbosity: 1\n"
    assert path.read_text() == "server:\n"
    assert engine.revert(result["backup"])["reverted"]
    assert path.read_text() == "server:\n  verbosity: 1\n"


def test_failed_validation_preserves_previous_file_and_reports_rollback(tmp_path):
    def fail(_):
        raise ValueError("invalid")
    engine = synchronizer(tmp_path, validate=fail)
    path = tmp_path / "unbound.conf"
    path.write_text("old")
    with pytest.raises(CatalogError, match="previous configuration restored"):
        engine.apply(preview(), expected_version="v1")
    assert path.read_text() == "old"
    assert engine.status()["error"] == "ValueError"


def test_failed_reload_or_health_restores_previous_file(tmp_path):
    calls = []
    def reload():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("reload")
    engine = synchronizer(tmp_path, reload=reload)
    path = tmp_path / "unbound.conf"
    path.write_text("old")
    with pytest.raises(CatalogError):
        engine.apply(preview(), expected_version="v1")
    assert path.read_text() == "old"


def test_health_failure_rolls_back(tmp_path):
    engine = synchronizer(tmp_path, healthy=lambda: False)
    path = tmp_path / "unbound.conf"
    path.write_text("old")
    with pytest.raises(CatalogError):
        engine.apply(preview(), expected_version="v1")
    assert path.read_text() == "old"


def test_digest_and_version_are_required(tmp_path):
    engine = synchronizer(tmp_path)
    with pytest.raises(CatalogError):
        engine.apply({"content": "server:", "sha256": "wrong", "apply_allowed": True}, expected_version="v1")
    with pytest.raises(CatalogError):
        engine.apply(preview(), expected_version="")


def test_api_requires_https_and_runtime_token():
    with pytest.raises(ValueError):
        XccCatalogClient("http://xcc.invalid/catalog", "token")
    with pytest.raises(ValueError):
        XccCatalogClient("https://xcc.invalid/catalog", "")


def test_api_rejects_bad_schema_without_domain_guessing():
    for payload in (
        "",
        "XCC DNS list 2\\nname example.com\\nend\\n",
        "XCC DNS list 1\\nname *.example.com\\nip 192.0.2.1\\nend\\n",
        "XCC DNS list 1\\nname example.com\\nend\\n",
        "XCC DNS list 1\\nname example.com\\nip 999.1.1.1\\nend\\n",
        "XCC DNS list 1\\nip 192.0.2.1\\nname example.com\\nend\\ntrailing\\n",
    ):
        with pytest.raises(CatalogError):
            XccCatalogClient._validate_payload(payload)


def test_catalog_client_sends_bearer_etag_and_list_contract_and_reuses_304(monkeypatch):
    client = XccCatalogClient("https://xcc.invalid/catalog?tenant=test", "runtime-only")
    requests = []

    class Response:
        status = 200
        headers = {"ETag": '"catalog-v1"'}

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self, _limit):
            return b"XCC DNS list 1\\nip 192.0.2.44\\nname Example.COM.\\nend\\n"

    def respond(request, **_kwargs):
        requests.append(request)
        if len(requests) == 1:
            return Response()
        raise urllib.error.HTTPError(request.full_url, 304, "Not Modified", {}, None)

    monkeypatch.setattr("backend.dns_sync.urllib.request.urlopen", respond)

    first = client.fetch()
    second = client.fetch()

    assert first.version == second.version == "1"
    assert first.domains == second.domains == ("example.com",)
    assert first.addresses == second.addresses == ("192.0.2.44",)
    assert requests[0].get_header("Authorization") == "Bearer runtime-only"
    assert "format=list" in requests[0].full_url
    assert "addresses=members" in requests[0].full_url
    assert "tenant=test" in requests[0].full_url
    assert requests[1].get_header("If-none-match") == '"catalog-v1"'


def test_catalog_client_rejects_unauthorized_token_without_echoing_it(monkeypatch):
    client = XccCatalogClient("https://xcc.invalid/catalog", "runtime-only")

    def reject(request, **_kwargs):
        raise urllib.error.HTTPError(request.full_url, 401, "Unauthorized", {}, None)

    monkeypatch.setattr("backend.dns_sync.urllib.request.urlopen", reject)

    with pytest.raises(CatalogError, match="authentication rejected") as error:
        client.fetch()
    assert "runtime-only" not in str(error.value)


def test_status_never_claims_listener_health(tmp_path):
    assert synchronizer(tmp_path).status()["host_listener_state"] == "unknown"



def test_catalog_304_without_cache_is_rejected(monkeypatch):
    client = XccCatalogClient("https://xcc.invalid/catalog", "runtime-only")

    def not_modified(request, **_kwargs):
        raise urllib.error.HTTPError(request.full_url, 304, "Not Modified", {}, None)

    monkeypatch.setattr("backend.dns_sync.urllib.request.urlopen", not_modified)
    with pytest.raises(CatalogError, match="without a cached version"):
        client.fetch()


def test_catalog_rejects_missing_etag(monkeypatch):
    client = XccCatalogClient("https://xcc.invalid/catalog", "runtime-only")

    class Response:
        status = 200
        headers = {}
        def __enter__(self): return self
        def __exit__(self, *_): return False
        def read(self, _limit):
            return b"XCC DNS list 1\\nip 192.0.2.44\\nname example.com\\nend\\n"

    monkeypatch.setattr("backend.dns_sync.urllib.request.urlopen", lambda *_a, **_k: Response())
    with pytest.raises(CatalogError, match="ETag"):
        client.fetch()
