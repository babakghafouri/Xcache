from datetime import datetime, timedelta, timezone
import json
from collections import OrderedDict
import pytest
from fastapi import HTTPException
from backend.main import window, conditions, timeseries
def test_window():
    assert window('15m')[2]==900
    with pytest.raises(HTTPException): window('bad')
    with pytest.raises(HTTPException): window('custom',datetime.now(),datetime.now())
def test_filters():
    w,p,*_=conditions('1h',None,None,'192.168.1.9/24',"' OR 1=1",'HIT',"' UNION SELECT")
    assert p['ip']=='192.168.1.0/24' and 'OR 1=1' not in w and 'UNION SELECT' not in w
def test_timeseries(monkeypatch):
    import backend.main as api
    monkeypatch.setattr(api,'query',lambda *a,**k:[])
    assert all(p['hit_bps']==0 for p in timeseries('15m')['points'])

def test_buckets():
    from backend.main import bucket
    assert bucket(900,True)==1 and bucket(3600,True)==1 and bucket(2592000)>=3600
def test_kpi_response(monkeypatch):
    import backend.main as api
    def fake(sql,params):
        if 'max(rate)' in sql:return [{'peak_bps':8000}]
        return [{'total_bytes':1500,'hit_bytes':1000,'miss_bytes':500,'requests':2,'unique_ips':1,'last_request_at':'2026-12-19T00:00:00Z'}]
    monkeypatch.setattr(api,'query',fake)
    result=api.kpi('15m');assert result['peak_bps']==8000 and result['peak_bucket_seconds']==1 and result['total_bytes']==1500 and result['last_request_at']=='2026-12-19T00:00:00Z'


def test_storage_capacity_reports_only_default_clickhouse_filesystem(monkeypatch):
    import backend.main as api

    def fake(sql):
        assert "FROM system.disks WHERE name = 'default'" in sql
        return [{'total_space': 1024, 'free_space': 256}]

    monkeypatch.setattr(api, 'query', fake)
    assert api.storage_capacity() == {
        'available': True, 'scope': 'clickhouse_data_filesystem', 'total_bytes': 1024,
        'free_bytes': 256, 'used_bytes': 768, 'used_pct': 75,
    }


@pytest.mark.parametrize('rows', [[], [{'total_space': 0, 'free_space': 0}],
                                 [{'total_space': 10, 'free_space': 11}],
                                 [{'total_space': 2**64-1, 'free_space': 2**64-1}]])
def test_storage_capacity_rejects_unknown_or_invalid_values(monkeypatch, rows):
    import backend.main as api
    monkeypatch.setattr(api, 'query', lambda _: rows)
    assert api.storage_capacity() == {'available': False, 'scope': 'clickhouse_data_filesystem'}


def test_storage_capacity_degrades_if_clickhouse_unavailable(monkeypatch):
    import backend.main as api

    def unavailable(_):
        raise HTTPException(503)

    monkeypatch.setattr(api, 'query', unavailable)
    assert not api.storage_capacity()['available']


def test_telemetry_payload_sends_history_then_one_point(monkeypatch):
    import backend.main as api

    sample = {'ts': '2026-01-01T00:00:01+00:00', 'rx_bps': 12}
    monkeypatch.setattr(api.network, 'snapshot', lambda interface: {
        'available': True, 'interface': interface or 'eth0', 'interfaces': ['eth0'], 'points': [sample],
    })
    monkeypatch.setattr(api.resources, 'snapshot', lambda: {
        'available': True, 'current': {'cpu_pct': 10}, 'points': [sample],
    })
    monkeypatch.setattr(api.storage_io, 'snapshot', lambda device: {
        'available': True, 'device': device or 'sda', 'current': {'read_bps': 512}, 'points': [sample],
    })

    initial = api.telemetry_payload('', '', True)
    assert initial['network']['points'] == [sample]
    assert initial['resources']['current']['cpu_pct'] == 10
    assert initial['storage']['current']['read_bps'] == 512

    delta = api.telemetry_payload('eth0', 'sda', False)
    assert delta['network']['point'] == sample
    assert delta['resources']['point'] == sample
    assert delta['storage']['point'] == sample
    assert 'points' not in delta['network']


def test_alerts_endpoint_uses_backend_environment_configuration(monkeypatch):
    import backend.main as api

    monkeypatch.setenv("ALERT_CPU_WARN_PCT", "70")
    monkeypatch.setenv("ALERT_CPU_CRITICAL_PCT", "90")
    monkeypatch.setenv("ALERT_RESOURCE_SUSTAINED_SECONDS", "25")
    monkeypatch.setattr(api, "collector_status", lambda: {
        "status": "healthy", "queue_utilization_pct": 0, "replay": {"state": "disabled"},
    })
    monkeypatch.setattr(api, "cache_capacity", lambda **kwargs: {
        "available": False, "error": "Cache capacity path not configured",
    })
    monkeypatch.setattr(api, "storage_capacity", lambda: {"available": True, "used_pct": 0})
    monkeypatch.setattr(api.resources, "snapshot", lambda: {"available": False})

    result = api.alerts_stats()
    assert result["thresholds"]["cpu_warning_pct"] == 70
    assert result["thresholds"]["cpu_critical_pct"] == 90
    assert result["resource_sustained_seconds"] == 25


def test_live_query_is_bounded_to_recent_primary_key_window():
    import backend.main as api

    cursor_sql = api.live_cursor_query_sql()
    event_sql = api.live_event_query_sql()
    assert "FINAL" in cursor_sql and "ts >=" in cursor_sql and "ts <" in cursor_sql
    assert "FINAL" in event_sql and "ingest_seq>" in event_sql
    assert "ts >=" in event_sql and "ts <" in event_sql
    assert "ORDER BY ingest_seq LIMIT 500" in event_sql


def test_live_filter_discards_old_replay_rows_and_deduplicates_event_ids():
    import backend.main as api

    now = datetime.now(timezone.utc)
    params = {"ip": "192.168.1.0/24", "service": "Steam", "status": "HIT"}
    rows = [
        {"ts": now - timedelta(minutes=20), "event_id": "old", "client_ip": "192.168.1.10",
         "subnet": "192.168.1.0/24", "service": "Steam", "cache_status": "HIT"},
        {"ts": now - timedelta(minutes=1), "event_id": "recent", "client_ip": "192.168.1.10",
         "subnet": "192.168.1.0/24", "service": "Steam", "cache_status": "HIT"},
        {"ts": now - timedelta(minutes=1), "event_id": "wrong-service", "client_ip": "192.168.1.10",
         "subnet": "192.168.1.0/24", "service": "Origin", "cache_status": "HIT"},
        {"ts": now - timedelta(minutes=1), "event_id": "wrong-ip", "client_ip": "192.168.2.10",
         "subnet": "192.168.2.0/24", "service": "Steam", "cache_status": "HIT"},
        {"ts": now - timedelta(minutes=1), "event_id": "wrong-status", "client_ip": "192.168.1.10",
         "subnet": "192.168.1.0/24", "service": "Steam", "cache_status": "MISS"},
    ]
    seen = OrderedDict()
    matched = api._live_matches(rows, params, now - timedelta(minutes=15), now, seen)
    assert [row["event_id"] for row in matched] == ["recent"]

    duplicate = dict(rows[1], ingest_seq=999)
    assert api._live_matches(
        [duplicate], params, now - timedelta(minutes=15), now, seen,
    ) == []


def test_gaming_cdn_endpoint_groups_only_known_gaming_services_by_host(monkeypatch):
    import backend.main as api

    def fake(sql, params):
        assert "GROUP BY service,host" in sql
        assert "'Steam'" in sql and "'Epic Games'" in sql and "'Nintendo'" in sql
        assert "LIMIT 200" in sql
        assert params["start"] and params["end"]
        return [{"service": "Steam", "host": "cache.steamcontent.com", "requests": 3,
                 "total_bytes": 1000, "hit_bytes": 800, "miss_bytes": 200,
                 "byte_hit_ratio": 80, "unique_ips": 2}]

    monkeypatch.setattr(api, "query", fake)
    result = api.cdns("1h")
    assert result[0]["service"] == "Steam"
    assert result[0]["host"] == "cache.steamcontent.com"
    assert result[0]["byte_hit_ratio"] == 80


def test_alert_settings_api_persists_validated_values(monkeypatch):
    import backend.main as api

    saved = []
    monkeypatch.setattr(api, "_alert_store_ready", True)
    monkeypatch.setattr(api, "_saved_alert_settings", None)
    monkeypatch.setattr(api.alert_store, "save_settings", lambda values: saved.append(dict(values)))
    result = api.put_alert_settings({
        "thresholds": {"disk_warning_pct": 70, "disk_critical_pct": 90},
        "resource_sustained_seconds": 25,
    })
    assert result["source"] == "database"
    assert result["thresholds"]["disk_warning_pct"] == 70
    assert result["thresholds"]["disk_critical_pct"] == 90
    assert result["resource_sustained_seconds"] == 25
    assert saved[0]["disk_warning_pct"] == 70
    assert saved[0]["resource_sustained_seconds"] == 25


def test_alert_settings_api_rejects_invalid_threshold_order(monkeypatch):
    import backend.main as api
    from fastapi import HTTPException

    monkeypatch.setattr(api, "_saved_alert_settings", None)
    with pytest.raises(HTTPException) as error:
        api.put_alert_settings({"thresholds": {"disk_warning_pct": 95, "disk_critical_pct": 90}})
    assert error.value.status_code == 422


def test_alert_settings_api_requires_persistent_store(monkeypatch):
    import backend.main as api
    from fastapi import HTTPException

    monkeypatch.setattr(api, "_alert_store_ready", False)
    with pytest.raises(HTTPException) as error:
        api.put_alert_settings({})
    assert error.value.status_code == 503


def test_alert_history_endpoint_bounds_and_returns_recent_transitions(monkeypatch):
    import backend.main as api

    monkeypatch.setattr(api, "_alert_store_ready", True)
    monkeypatch.setattr(api.alert_store, "read_history", lambda limit: [{"alert_id": "disk", "transition": "opened"}])
    result = api.alert_history(100)
    assert result["items"][0]["transition"] == "opened"


def test_alert_settings_api_rejects_fractional_sustained_duration():
    import backend.main as api
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as error:
        api.validate_alert_settings({"resource_sustained_seconds": 1.5})
    assert error.value.status_code == 422


def test_dns_catalog_endpoint_reports_verified_snapshot_and_unavailable_xcc_profile():
    import backend.main as api

    result = api.dns_catalog_stats()
    assert result["available"] is True
    assert result["state"] == "not_configured"
    assert result["enabled"] is False
    assert result["domain_catalog"]["unique_local_zones"] == 346
    assert result["domain_catalog"]["unique_local_data"] == 347
    assert result["domain_catalog"]["orphan_local_data"] == ["pdn.sharezilla.ir"]
    assert result["xcc_profile"] == {
        "state": "unavailable", "expected_domains": 131, "verified_domains": None,
    }
    assert result["upstream"] is None and result["cache_target"] is None
    assert result["last_sync"] is None and result["last_success"] is None
    assert result["apply_allowed"] is False and result["revert_available"] is False


def test_dns_catalog_endpoint_fails_closed_for_invalid_snapshot(monkeypatch, tmp_path):
    import backend.main as api

    path = tmp_path / "default-domains.json"
    path.write_text(json.dumps({"schema_version": 1, "zones": [], "records": []}))
    monkeypatch.setattr(api, "DNS_CATALOG_PATH", path)
    result = api.dns_catalog_stats()
    assert result["available"] is False
    assert result["state"] == "unavailable"
    assert result["domain_catalog"] is None
    assert result["xcc_profile"]["verified_domains"] is None
    assert result["apply_allowed"] is False


def test_dns_listener_endpoint_uses_read_only_procfs_inspector(monkeypatch):
    import backend.main as api

    observed = []
    expected = {"available": False, "state": "unknown", "listeners": [], "conflict": None}
    monkeypatch.setattr(api, "inspect_dns_listeners", lambda root: observed.append(root) or expected)
    monkeypatch.setenv("DNS_PROC_ROOT", "/isolated/proc")
    assert api.dns_listener_stats() == expected
    assert observed == ["/isolated/proc"]

def test_assistant_requires_consent_and_key(monkeypatch):
    import backend.main as api
    monkeypatch.delenv("XCACHE_OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(api, "query", lambda *a, **k: (_ for _ in ()).throw(AssertionError("query must not run")))
    with pytest.raises(HTTPException) as exc:
        api.assistant_ask({"question":"Why HIT?", "consent":True}, None)
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:
        api.assistant_ask({"question":"Why HIT?", "consent":True}, "1")
    assert exc.value.status_code == 503

def test_domains_bounded_and_parameterized(monkeypatch):
    import backend.main as api
    def fake(sql,params):
        assert "GROUP BY host" in sql and "LIMIT 100" in sql
        assert "service={service:String}" in sql
        assert "ts >= " in sql and "ts < " in sql
        assert "client_ip" not in sql and "path" not in sql
        assert params["service"]=="' OR 1=1" and "' OR 1=1" not in sql
        return [{"host":"updates.example","hit_bytes":12,"miss_bytes":5,"other_bytes":3,"total_bytes":20}]
    monkeypatch.setattr(api,"query",fake)
    assert api.domains("15m",service="' OR 1=1")[0]["hit_bytes"]==12


def test_appliance_scoped_telemetry_never_returns_generic_devices(monkeypatch):
    import backend.main as api
    net={'available':True,'interface':'ens192','interfaces':['ens192'],'scope':'appliance','points':[{'ts':'test','rx_bps':1}]}
    disk={'available':True,'device':'sdb','devices':[{'name':'sdb','major':8,'minor':16}],'scope':'appliance','points':[{'timestamp':'test','read_bps':2}]}
    monkeypatch.setattr(api.network,'appliance_snapshot',lambda:dict(net))
    monkeypatch.setattr(api.storage_io,'appliance_snapshot',lambda:dict(disk))
    monkeypatch.setattr(api.resources,'snapshot',lambda:{'available':True,'points':[]})
    assert api.network_stats('veth',scope='appliance')==net
    assert api.storage_stats('sda',scope='appliance')==disk
    snapshot=api.telemetry_payload('veth','sda',True,'appliance')
    assert snapshot['network']==net and snapshot['storage']==disk
    delta=api.telemetry_payload('veth','sda',False,'appliance')
    assert delta['network']['point']['rx_bps']==1 and delta['storage']['point']['read_bps']==2


def test_primary_network_scope_ignores_interface_hint_but_keeps_storage_selection(monkeypatch):
    import backend.main as api
    net={'available':True,'interface':'ens34','interfaces':['ens34'],'scope':'appliance','points':[{'ts':'test','rx_bps':8,'tx_bps':16}]}
    disk={'available':True,'device':'sdb','points':[{'timestamp':'test','read_bps':2}]}
    monkeypatch.setattr(api.network,'appliance_snapshot',lambda:dict(net))
    def unexpected_generic_network(*args):
        raise AssertionError('primary network scope must not read the generic interface selection')
    monkeypatch.setattr(api.network,'snapshot',unexpected_generic_network)
    def selected_storage(device):
        assert device=='sdb'
        return dict(disk)
    monkeypatch.setattr(api.storage_io,'snapshot',selected_storage)
    monkeypatch.setattr(api.resources,'snapshot',lambda:{'available':True,'points':[]})
    snapshot=api.telemetry_payload('veth','sdb',True,'primary-network')
    assert snapshot['network']==net and snapshot['storage']==disk
    delta=api.telemetry_payload('br0','sdb',False,'primary-network')
    assert delta['network']['point']==net['points'][0]
    assert delta['storage']['point']==disk['points'][0]
