import pytest

from backend.alerts import DEFAULT_THRESHOLDS, evaluate_alerts, load_thresholds


def healthy_inputs():
    return (
        {"status": "healthy", "queue_utilization_pct": 10, "replay": {"state": "disabled"}},
        {"available": False, "error": "Cache capacity path not configured"},
        {"available": True, "used_pct": 25},
        {"available": True, "current": {"cpu_pct": 20, "ram_pct": 40, "swap_pct": 0}},
    )


def test_no_alerts_for_healthy_or_unconfigured_optional_metrics():
    result = evaluate_alerts(*healthy_inputs(), now="test-time")
    assert result["status"] == "ok"
    assert result["active_count"] == 0
    assert result["critical_count"] == 0
    assert result["warning_count"] == 0
    assert result["alerts"] == []
    assert result["generated_at"] == "test-time"


@pytest.mark.parametrize(
    "usage,expected",
    [(85, "warning"), (94.9, "warning"), (95, "critical"), (100, "critical")],
)
def test_disk_thresholds_have_warning_and_critical_levels(usage, expected):
    collector, cache, storage, resources = healthy_inputs()
    storage["used_pct"] = usage
    result = evaluate_alerts(collector, cache, storage, resources)
    alert = next(item for item in result["alerts"] if item["id"] == "clickhouse_disk_usage")
    assert alert["severity"] == expected
    assert result["status"] == expected


@pytest.mark.parametrize("usage,expected", [(80, "warning"), (94.9, "warning"), (95, "critical")])
def test_queue_thresholds_are_explicit(usage, expected):
    collector, cache, storage, resources = healthy_inputs()
    collector["queue_utilization_pct"] = usage
    result = evaluate_alerts(collector, cache, storage, resources)
    alert = next(item for item in result["alerts"] if item["id"] == "collector_queue")
    assert alert["severity"] == expected


@pytest.mark.parametrize(
    "state,expected",
    [("stale", "critical"), ("unknown", "warning"), ("degraded", "warning")],
)
def test_collector_health_states_are_not_collapsed(state, expected):
    collector, cache, storage, resources = healthy_inputs()
    collector["status"] = state
    collector["heartbeat_age_seconds"] = 120
    result = evaluate_alerts(collector, cache, storage, resources)
    assert result["alerts"][0]["severity"] == expected
    assert result["status"] == expected


def test_replay_checkpoint_invalid_is_critical():
    collector, cache, storage, resources = healthy_inputs()
    collector["replay"] = {"state": "invalid"}
    result = evaluate_alerts(collector, cache, storage, resources)
    assert result["status"] == "critical"
    assert result["alerts"][0]["id"] == "history_replay_checkpoint"


@pytest.mark.parametrize(
    "metric,value,expected",
    [
        ("cpu_pct", 85, "warning"),
        ("cpu_pct", 95, "critical"),
        ("ram_pct", 96, "critical"),
        ("swap_pct", 86, "warning"),
    ],
)
def test_host_resource_alerts(metric, value, expected):
    collector, cache, storage, resources = healthy_inputs()
    resources["current"][metric] = value
    result = evaluate_alerts(collector, cache, storage, resources)
    assert any(item["severity"] == expected and item["metric"] == "percent" for item in result["alerts"])


def test_missing_and_non_finite_metrics_do_not_create_false_zero_or_spike_alerts():
    collector, cache, storage, resources = healthy_inputs()
    resources["current"]["cpu_pct"] = None
    resources["current"]["ram_pct"] = float("nan")
    storage["used_pct"] = float("inf")
    result = evaluate_alerts(collector, cache, storage, resources)
    assert result["status"] == "ok"


def test_configurable_thresholds_are_bounded_and_ordered():
    thresholds = load_thresholds({
        "ALERT_DISK_WARN_PCT": "70",
        "ALERT_DISK_CRITICAL_PCT": "90",
        "ALERT_QUEUE_WARN_PCT": "101",
        "ALERT_QUEUE_CRITICAL_PCT": "50",
        "ALERT_CPU_WARN_PCT": "bad",
        "ALERT_CPU_CRITICAL_PCT": "99",
    })
    assert thresholds["disk_warning_pct"] == 70
    assert thresholds["disk_critical_pct"] == 90
    assert thresholds["queue_warning_pct"] == DEFAULT_THRESHOLDS["queue_warning_pct"]
    assert thresholds["queue_critical_pct"] == DEFAULT_THRESHOLDS["queue_critical_pct"]
    assert thresholds["cpu_warning_pct"] == DEFAULT_THRESHOLDS["cpu_warning_pct"]
    assert thresholds["cpu_critical_pct"] == 99


def test_alerts_are_sorted_by_severity_then_identifier():
    collector, cache, storage, resources = healthy_inputs()
    collector["status"] = "stale"
    storage["used_pct"] = 99
    result = evaluate_alerts(collector, cache, storage, resources)
    assert [item["id"] for item in result["alerts"]] == ["clickhouse_disk_usage", "collector_heartbeat"]
