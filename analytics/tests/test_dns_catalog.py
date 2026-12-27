import json
from pathlib import Path

import pytest

from backend.dns_catalog import canonical_domain, merge_catalog, parse_unbound_config, render_unbound


def test_reference_catalog_counts_and_orphan_are_preserved():
    path = Path(__file__).parents[1] / "dns" / "default-domains.json"
    catalog = json.loads(path.read_text())
    assert catalog["zone_count"] == 346
    assert catalog["record_count"] == 347
    assert len(catalog["zones"]) == 346
    assert len(catalog["records"]) == 347
    assert catalog["orphan_records"] == ["pdn.sharezilla.ir"]


@pytest.mark.parametrize("value", ["", "*.example.com", "bad..example", "-bad.example", "example.com/path", "192.0.2.1"])
def test_canonical_domain_rejects_invalid_values(value):
    with pytest.raises(ValueError):
        canonical_domain(value)


def test_canonical_domain_normalizes_case_idna_and_root_dot():
    assert canonical_domain("EXAMPLE.COM.") == "example.com"
    assert canonical_domain("münich.example") == "xn--mnich-kva.example"


def test_parser_reports_duplicates_conflicts_and_orphan_records():
    parsed = parse_unbound_config('''
local-zone: "example.com." redirect
local-zone: "EXAMPLE.COM" redirect
local-zone: "conflict.example." redirect
local-zone: "conflict.example." transparent
local-data: "example.com. A 192.0.2.10"
local-data: "example.com. A 192.0.2.10"
local-data: "orphan.example. A 192.0.2.11"
''')
    assert parsed["duplicate_zones"] == [{"domain": "example.com", "line": 3, "kind": "zone", "existing": "redirect", "incoming": "redirect"}]
    assert len(parsed["duplicate_records"]) == 1
    assert len(parsed["conflicts"]) == 1
    assert parsed["orphan_records"] == ["orphan.example"]


def test_union_preserves_default_and_custom_domains_and_uses_configured_target():
    default = {
        "zones": [{"name": "default.example", "mode": "redirect"}],
        "records": ["default.example", "pdn.sharezilla.ir"],
        "orphan_records": ["pdn.sharezilla.ir"],
    }
    merged = merge_catalog(default, ["xcc.example"], ["custom.example"], "192.0.2.44")
    rendered = render_unbound(merged)
    assert 'local-zone: "default.example." redirect' in rendered
    assert 'local-zone: "xcc.example." redirect' in rendered
    assert 'local-zone: "custom.example." redirect' in rendered
    assert 'local-data: "pdn.sharezilla.ir. A 192.0.2.44"' in rendered
    assert 'local-zone: "pdn.sharezilla.ir." redirect' not in rendered
    assert "185.255.208.35" not in rendered


def test_duplicate_domains_are_reported_without_removing_sources():
    default = {"zones": [{"name": "same.example", "mode": "redirect"}], "records": ["same.example"], "orphan_records": []}
    merged = merge_catalog(default, ["same.example"], ["same.example"], "192.0.2.9")
    assert merged["sources"]["same.example"] == ["custom", "default", "xcc"]
    assert {item["source"] for item in merged["duplicates"]} == {"custom", "xcc"}

def test_checked_in_reference_snapshot_merges_without_losing_any_names_or_orphan():
    path = Path(__file__).parents[1] / "dns" / "default_catalog.json"
    snapshot = json.loads(path.read_text(encoding="utf-8"))
    merged = merge_catalog(snapshot, [], [], "192.0.2.44")

    assert len(merged["zones"]) == 346
    assert len(merged["records"]) == 347
    assert merged["orphan_records"] == ["pdn.sharezilla.ir"]
    rendered = render_unbound(merged)
    assert 'local-data: "pdn.sharezilla.ir. A 192.0.2.44"' in rendered
    assert 'local-zone: "pdn.sharezilla.ir." redirect' not in rendered
    assert "185.255.208.35" not in rendered

