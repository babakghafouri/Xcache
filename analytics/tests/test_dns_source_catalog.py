import json
from pathlib import Path


def test_customer_dns_snapshot_preserves_domain_counts_and_orphan_record():
    source = Path(__file__).parents[1] / "dns" / "default_catalog.json"
    catalog = json.loads(source.read_text(encoding="utf-8"))

    assert catalog["schema_version"] == 1
    assert catalog["source_file"] == "Pasted text(20261217-101802).txt"
    assert len(catalog["zones"]) == 346
    assert len({item["name"] for item in catalog["zones"]}) == 346
    assert len(catalog["records"]) == 347
    assert len({item["name"] for item in catalog["records"]}) == 347
    assert catalog["counts"] == {
        "unique_local_zones": 346,
        "unique_local_data": 347,
        "orphan_local_data": 1,
    }
    assert catalog["orphan_local_data"] == ["pdn.sharezilla.ir"]
    assert all(item["targetRole"] == "configurable-cache-target" for item in catalog["records"])
    assert "185.255.208.35" not in source.read_text(encoding="utf-8")
