import json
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
    client = XccCatalogClient("https://xcc.invalid/catalog", "runtime-only")
    for payload in ({}, {"version": "1", "domains": "example.com"}, {"version": "", "domains": []},
                    {"version": "1", "domains": ["*.example.com"]}):
        with pytest.raises(CatalogError):
            client._validate_payload(payload)  # schema contract is shared with transport parser


def test_status_never_claims_listener_health(tmp_path):
    assert synchronizer(tmp_path).status()["host_listener_state"] == "unknown"
