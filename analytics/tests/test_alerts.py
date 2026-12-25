from datetime import datetime, timedelta, timezone

import pytest

from backend.alerts import (
    DEFAULT_RESOURCE_SUSTAINED_SECONDS,
    DEFAULT_THRESHOLDS,
    evaluate_alerts,
    load_resource_sustained_seconds,
    load_thresholds,
)


def resource_history(*, now=None, cpu=20, ram=40, swap=0, duration=11):
    now = now or datetime.now(timezone.utc)
    points = []
    for offset in range(duration + 1):
        stamp = now - timedelta(seconds=duration - offset)
        points.append({
            "ts": stamp.isoformat(),
            "cpu_pct": cpu,
            "ram_pct": ram,
            "swap_pct": swap,
        })
    return {
        "available": True,
        "sample_seconds": 1,
        "current": {**points[-1]},
        "points": points,
    }


def healthy_inputs():
    return (
        {"status": "healthy", "queue_utilization_pct": 10, "replay": {"state": "disabled"}},
        {"available": False, "error": "Cache capacity path not configured"},
        {"available": True, "used_pct": 25},
        resource_history(),
    )


def test_no_alerts_for_healthy_or_unconfigured_optional_metrics():
    result = evaluate_alerts(*healthy_inputs(), now="test-time")
    assert result["status"] == "ok"
    assert result["active_count"] == 0
    assert result["critical_count"] == 0
    assert result["warning_count"] == 0
    assert result["alerts"] == []
    assert result["generated_at"] == "test-time"
    assert result["resource_sustained_seconds"] == DEFAULT_RESOURCE_SUSTAINED_SECONDS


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
def test_host_resource_alerts_require_sustained_samples(metric, value, expected):
    now = datetime.now(timezone.utc)
    resources = resource_history(now=now)
    for point in resources["points"]:
        point[metric] = value
    resources["current"] = dict(resources["points"][-1])
    collector, cache, storage, _ = healthy_inputs()
    result = evaluate_alerts(collector, cache, storage, resources, now=now)
    alert = next(item for item in result["alerts"] if item["metric"] == "percent")
    assert alert["severity"] == expected
    assert alert["required_seconds"] == DEFAULT_RESOURCE_SUSTAINED_SECONDS
    assert alert["observed_for_seconds"] >= DEFAULT_RESOURCE_SUSTAINED_SECONDS


def test_short_resource_spike_does_not_trigger_alert():
    now = datetime.now(timezone.utc)
    resources = resource_history(now=now, cpu=20)
    resources["points"][-1]["cpu_pct"] = 99
    resources["current"]["cpu_pct"] = 99
    collector, cache, storage, _ = healthy_inputs()
    result = evaluate_alerts(collector, cache, storage, resources, now=now)
    assert not any(item["id"] == "cpu_utilization" for item in result["alerts"])


def test_critical_spike_during_sustained_warning_is_only_warning():
    now = datetime.now(timezone.utc)
    resources = resource_history(now=now, cpu=90)
    resources["points"][-1]["cpu_pct"] = 99
    resources["current"]["cpu_pct"] = 99
    collector, cache, storage, _ = healthy_inputs()
    result = evaluate_alerts(collector, cache, storage, resources, now=now)
    alert = next(item for item in result["alerts"] if item["id"] == "cpu_utilization")
    assert alert["severity"] == "warning"
    assert alert["threshold"] == DEFAULT_THRESHOLDS["cpu_warning_pct"]


def test_resource_history_gap_breaks_sustained_window():
    now = datetime.now(timezone.utc)
    resources = resource_history(now=now, cpu=99)
    resources["points"] = [
        {"ts": (now - timedelta(seconds=30)).isoformat(), "cpu_pct": 99},
        {"ts": now.isoformat(), "cpu_pct": 99},
    ]
    resources["current"] = dict(resources["points"][-1])
    collector, cache, storage, _ = healthy_inputs()
    result = evaluate_alerts(collector, cache, storage, resources, now=now)
    assert not any(item["id"] == "cpu_utilization" for item in result["alerts"])


def test_stale_resource_history_is_reported_without_using_old_values():
    now = datetime.now(timezone.utc)
    resources = resource_history(now=now - timedelta(seconds=30), cpu=99, ram=99)
    collector, cache, storage, _ = healthy_inputs()
    result = evaluate_alerts(collector, cache, storage, resources, now=now)
    assert result["status"] == "warning"
    assert [item["id"] for item in result["alerts"]] == ["host_resources_stale"]


def test_missing_and_non_finite_metrics_do_not_create_false_zero_or_spike_alerts():
    collector, cache, storage, resources = healthy_inputs()
    resources["current"]["cpu_pct"] = None
    resources["current"]["ram_pct"] = float("nan")
    for point in resources["points"]:
        point["cpu_pct"] = None
        point["ram_pct"] = float("nan")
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


def test_resource_duration_configuration_is_bounded():
    assert load_resource_sustained_seconds({"ALERT_RESOURCE_SUSTAINED_SECONDS": "25"}) == 25
    assert load_resource_sustained_seconds({"ALERT_RESOURCE_SUSTAINED_SECONDS": "0"}) == DEFAULT_RESOURCE_SUSTAINED_SECONDS
    assert load_resource_sustained_seconds({"ALERT_RESOURCE_SUSTAINED_SECONDS": "999"}) == DEFAULT_RESOURCE_SUSTAINED_SECONDS
    assert load_resource_sustained_seconds({"ALERT_RESOURCE_SUSTAINED_SECONDS": "120"}) == DEFAULT_RESOURCE_SUSTAINED_SECONDS
    assert load_resource_sustained_seconds({"ALERT_RESOURCE_SUSTAINED_SECONDS": "bad"}) == DEFAULT_RESOURCE_SUSTAINED_SECONDS


def test_alerts_are_sorted_by_severity_then_identifier():
    collector, cache, storage, resources = healthy_inputs()
    collector["status"] = "stale"
    storage["used_pct"] = 99
    result = evaluate_alerts(collector, cache, storage, resources)
    assert [item["id"] for item in result["alerts"]] == ["clickhouse_disk_usage", "collector_heartbeat"]


def test_single_missing_sample_breaks_resource_sustained_window():
    now = datetime.now(timezone.utc)
    resources = resource_history(now=now, cpu=99)
    seconds = [11, 10, 9, 7, 6, 5, 4, 3, 2, 1, 0]
    resources["points"] = [
        {"ts": (now - timedelta(seconds=age)).isoformat(), "cpu_pct": 99}
        for age in seconds
    ]
    resources["current"] = dict(resources["points"][-1])
    collector, cache, storage, _ = healthy_inputs()
    result = evaluate_alerts(collector, cache, storage, resources, now=now)
    assert not any(item["id"] == "cpu_utilization" for item in result["alerts"])


def test_current_resource_value_must_match_latest_sample():
    now = datetime.now(timezone.utc)
    resources = resource_history(now=now, cpu=20)
    resources["current"]["cpu_pct"] = 99
    collector, cache, storage, _ = healthy_inputs()
    result = evaluate_alerts(collector, cache, storage, resources, now=now)
    assert not any(item["id"] == "cpu_utilization" for item in result["alerts"])


def test_host_resource_read_failure_is_reported_but_startup_wait_is_not():
    collector, cache, storage, _ = healthy_inputs()
    waiting = evaluate_alerts(
        collector, cache, storage,
        {"available": False, "error": "Waiting for host resource samples"},
    )
    assert waiting["status"] == "ok"

    unavailable = evaluate_alerts(
        collector, cache, storage,
        {"available": False, "error": "Host resource counters unavailable"},
    )
    assert unavailable["status"] == "warning"
    assert unavailable["alerts"][0]["id"] == "host_resources_unavailable"


def test_cache_alert_uses_xcache_brand():
    collector, cache, storage, resources = healthy_inputs()
    cache = {"available": True, "used_pct": 96}
    result = evaluate_alerts(collector, cache, storage, resources)
    alert = next(item for item in result["alerts"] if item["id"] == "cache_disk_usage")
    assert alert["title"] == "XCache filesystem is running low on free space"
    assert alert["message"].startswith("XCache filesystem usage is 96.0%")
