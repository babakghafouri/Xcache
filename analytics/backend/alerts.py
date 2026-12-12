"""Deterministic in-app alerts derived from current read-only telemetry."""
import math
import os
from datetime import datetime, timezone


DEFAULT_THRESHOLDS = {
    "disk_warning_pct": 85.0,
    "disk_critical_pct": 95.0,
    "queue_warning_pct": 80.0,
    "queue_critical_pct": 95.0,
    "cpu_warning_pct": 85.0,
    "cpu_critical_pct": 95.0,
    "ram_warning_pct": 85.0,
    "ram_critical_pct": 95.0,
    "swap_warning_pct": 85.0,
    "swap_critical_pct": 95.0,
}

ENV_KEYS = {
    "disk_warning_pct": "ALERT_DISK_WARN_PCT",
    "disk_critical_pct": "ALERT_DISK_CRITICAL_PCT",
    "queue_warning_pct": "ALERT_QUEUE_WARN_PCT",
    "queue_critical_pct": "ALERT_QUEUE_CRITICAL_PCT",
    "cpu_warning_pct": "ALERT_CPU_WARN_PCT",
    "cpu_critical_pct": "ALERT_CPU_CRITICAL_PCT",
    "ram_warning_pct": "ALERT_RAM_WARN_PCT",
    "ram_critical_pct": "ALERT_RAM_CRITICAL_PCT",
    "swap_warning_pct": "ALERT_SWAP_WARN_PCT",
    "swap_critical_pct": "ALERT_SWAP_CRITICAL_PCT",
}

PAIRS = (
    ("disk_warning_pct", "disk_critical_pct"),
    ("queue_warning_pct", "queue_critical_pct"),
    ("cpu_warning_pct", "cpu_critical_pct"),
    ("ram_warning_pct", "ram_critical_pct"),
    ("swap_warning_pct", "swap_critical_pct"),
)


def load_thresholds(environ=None):
    """Load bounded percentage thresholds; invalid pairs revert to safe defaults."""
    environ = os.environ if environ is None else environ
    values = {}
    for key, env_key in ENV_KEYS.items():
        try:
            value = float(environ.get(env_key, DEFAULT_THRESHOLDS[key]))
        except (TypeError, ValueError, OverflowError):
            value = DEFAULT_THRESHOLDS[key]
        values[key] = value if math.isfinite(value) and 0 <= value <= 100 else DEFAULT_THRESHOLDS[key]
    for warning_key, critical_key in PAIRS:
        if values[warning_key] >= values[critical_key]:
            values[warning_key] = DEFAULT_THRESHOLDS[warning_key]
            values[critical_key] = DEFAULT_THRESHOLDS[critical_key]
    return values


def _finite_number(value):
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _percentage_alert(alerts, alert_id, title, source, value, warning, critical):
    value = _finite_number(value)
    if value is None:
        return
    if value >= critical:
        severity, threshold = "critical", critical
    elif value >= warning:
        severity, threshold = "warning", warning
    else:
        return
    alerts.append({
        "id": alert_id,
        "severity": severity,
        "title": title,
        "message": f"{source} is {value:.1f}% (warning {warning:.0f}%, critical {critical:.0f}%).",
        "metric": "percent",
        "value": round(value, 1),
        "threshold": threshold,
    })


def evaluate_alerts(
    collector=None,
    cache_capacity=None,
    storage_capacity=None,
    resources=None,
    thresholds=None,
    now=None,
):
    """Evaluate only observed values; missing telemetry never becomes zero."""
    collector = collector or {}
    cache_capacity = cache_capacity or {}
    storage_capacity = storage_capacity or {}
    resources = resources or {}
    thresholds = thresholds or DEFAULT_THRESHOLDS
    alerts = []

    collector_state = collector.get("status", "unknown")
    if collector_state == "stale":
        age = collector.get("heartbeat_age_seconds")
        suffix = f" ({age:.0f}s old)" if isinstance(age, (int, float)) and math.isfinite(age) else ""
        alerts.append({
            "id": "collector_heartbeat",
            "severity": "critical",
            "title": "Collector heartbeat is stale",
            "message": "No fresh Collector heartbeat was observed" + suffix + ".",
            "metric": "heartbeat_age_seconds",
            "value": age,
            "threshold": collector.get("heartbeat_max_age_seconds", 90),
        })
    elif collector_state == "unknown":
        alerts.append({
            "id": "collector_heartbeat",
            "severity": "warning",
            "title": "Collector heartbeat is unknown",
            "message": "No Collector heartbeat has been observed yet.",
            "metric": "heartbeat_age_seconds",
            "value": None,
            "threshold": collector.get("heartbeat_max_age_seconds", 90),
        })
    elif collector_state == "degraded":
        alerts.append({
            "id": "collector_spool",
            "severity": "warning",
            "title": "Collector spool diagnostics are unavailable",
            "message": "The heartbeat is present, but the read-only spool database could not be inspected.",
            "metric": "state_db_available",
            "value": False,
            "threshold": True,
        })

    replay = collector.get("replay") or {}
    if replay.get("state") == "invalid":
        alerts.append({
            "id": "history_replay_checkpoint",
            "severity": "critical",
            "title": "Historical replay checkpoint is invalid",
            "message": "Replay progress is not trustworthy; manual review is required before resuming.",
            "metric": "replay_state",
            "value": "invalid",
            "threshold": "valid",
        })

    _percentage_alert(
        alerts, "collector_queue", "Collector queue is near capacity", "Collector queue utilization",
        collector.get("queue_utilization_pct"), thresholds["queue_warning_pct"], thresholds["queue_critical_pct"],
    )

    for data, label, alert_id in (
        (cache_capacity, "LanCache filesystem", "cache_disk_usage"),
        (storage_capacity, "ClickHouse filesystem", "clickhouse_disk_usage"),
    ):
        if not data.get("available"):
            if alert_id == "cache_disk_usage" and data.get("error") == "Cache capacity path not configured":
                continue
            if data:
                alerts.append({
                    "id": alert_id + "_unavailable",
                    "severity": "warning",
                    "title": label + " capacity is unavailable",
                    "message": "Filesystem capacity could not be read; usage thresholds cannot be evaluated.",
                    "metric": "available",
                    "value": False,
                    "threshold": True,
                })
            continue
        _percentage_alert(
            alerts, alert_id, label + " is running low on free space", label + " usage",
            data.get("used_pct"), thresholds["disk_warning_pct"], thresholds["disk_critical_pct"],
        )

    current = resources.get("current") or {}
    if resources.get("available"):
        for key, title, warning_key, critical_key in (
            ("cpu_pct", "Host CPU utilization is high", "cpu_warning_pct", "cpu_critical_pct"),
            ("ram_pct", "Host memory utilization is high", "ram_warning_pct", "ram_critical_pct"),
            ("swap_pct", "Host swap utilization is high", "swap_warning_pct", "swap_critical_pct"),
        ):
            _percentage_alert(
                alerts, key.replace("_pct", "_utilization"), title, title.removesuffix(" is high"),
                current.get(key), thresholds[warning_key], thresholds[critical_key],
            )

    severity_rank = {"critical": 2, "warning": 1}
    alerts.sort(key=lambda item: (-severity_rank[item["severity"]], item["id"]))
    critical_count = sum(item["severity"] == "critical" for item in alerts)
    warning_count = len(alerts) - critical_count
    status = "critical" if critical_count else "warning" if warning_count else "ok"
    timestamp = now or datetime.now(timezone.utc)
    if isinstance(timestamp, datetime):
        timestamp = timestamp.astimezone(timezone.utc).isoformat()
    return {
        "generated_at": timestamp,
        "status": status,
        "active_count": len(alerts),
        "critical_count": critical_count,
        "warning_count": warning_count,
        "thresholds": dict(thresholds),
        "alerts": alerts,
    }
