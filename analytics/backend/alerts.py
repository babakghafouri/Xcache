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
DEFAULT_RESOURCE_SUSTAINED_SECONDS = 10
MAX_RESOURCE_SUSTAINED_SECONDS = 119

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


def load_resource_sustained_seconds(environ=None):
    """Load the minimum continuous host-resource alert duration (1..120 seconds)."""
    environ = os.environ if environ is None else environ
    try:
        value = int(environ.get(
            "ALERT_RESOURCE_SUSTAINED_SECONDS",
            DEFAULT_RESOURCE_SUSTAINED_SECONDS,
        ))
    except (TypeError, ValueError, OverflowError):
        return DEFAULT_RESOURCE_SUSTAINED_SECONDS
    return value if 1 <= value <= MAX_RESOURCE_SUSTAINED_SECONDS else DEFAULT_RESOURCE_SUSTAINED_SECONDS


def _finite_number(value):
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _parse_timestamp(value):
    if isinstance(value, datetime):
        stamp = value
    elif isinstance(value, str):
        try:
            stamp = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except (TypeError, ValueError, OverflowError):
            return None
    else:
        return None
    if stamp.tzinfo is None:
        return None
    return stamp.astimezone(timezone.utc)


def _clock(now):
    if isinstance(now, datetime):
        return now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc)
    return datetime.now(timezone.utc)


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


def _resource_samples_fresh(resources, now):
    points = resources.get("points")
    current = resources.get("current") or {}
    if not isinstance(points, list) or not points:
        return False, None, 1.0
    sample_seconds = _finite_number(resources.get("sample_seconds")) or 1.0
    if sample_seconds <= 0 or sample_seconds > 60:
        sample_seconds = 1.0
    latest = _parse_timestamp(points[-1].get("ts") if isinstance(points[-1], dict) else None)
    current_ts = _parse_timestamp(current.get("ts"))
    if latest is None or current_ts is None:
        return False, None, sample_seconds
    max_gap = max(1.5 * sample_seconds, 1.0)
    if abs((latest - current_ts).total_seconds()) > max_gap:
        return False, None, sample_seconds
    age = (now - latest).total_seconds()
    if age < -max_gap or age > max(5.0, 3.0 * sample_seconds):
        return False, age, sample_seconds
    return True, age, sample_seconds


def _sustained_seconds(points, metric, threshold, required_seconds, sample_seconds, now):
    """Return observed continuous duration above threshold, or None if insufficient."""
    if not isinstance(points, list) or not points:
        return None
    max_gap = max(1.5 * sample_seconds, 1.0)
    newest = None
    previous = None
    oldest = None
    for point in reversed(points):
        if not isinstance(point, dict):
            break
        stamp = _parse_timestamp(point.get("ts"))
        value = _finite_number(point.get(metric))
        if stamp is None or value is None or value < threshold:
            break
        if newest is None:
            newest = stamp
            if (now - newest).total_seconds() > max(5.0, 3.0 * sample_seconds):
                return None
            if (now - newest).total_seconds() < -max_gap:
                return None
        else:
            gap = (previous - stamp).total_seconds()
            if gap <= 0 or gap > max_gap:
                break
        previous = stamp
        oldest = stamp
        span = (newest - oldest).total_seconds()
        if span >= required_seconds:
            return span
    return None


def _resource_percentage_alert(
    alerts, alert_id, title, source, metric, current_value, points,
    warning, critical, required_seconds, sample_seconds, now,
):
    value = _finite_number(current_value)
    if value is None or not isinstance(points, list) or not points or not isinstance(points[-1], dict):
        return
    latest_value = _finite_number(points[-1].get(metric))
    if latest_value is None or abs(latest_value - value) > 0.01:
        return
    for severity, threshold in (("critical", critical), ("warning", warning)):
        if value < threshold:
            continue
        observed = _sustained_seconds(
            points, metric, threshold, required_seconds, sample_seconds, now,
        )
        if observed is None:
            continue
        alerts.append({
            "id": alert_id,
            "severity": severity,
            "title": title,
            "message": (
                f"{source} is {value:.1f}% and remained at or above "
                f"{threshold:.0f}% for at least {required_seconds}s."
            ),
            "metric": "percent",
            "value": round(value, 1),
            "threshold": threshold,
            "observed_for_seconds": round(observed, 1),
            "required_seconds": required_seconds,
        })
        return


def evaluate_alerts(
    collector=None,
    cache_capacity=None,
    storage_capacity=None,
    resources=None,
    thresholds=None,
    now=None,
    resource_sustained_seconds=DEFAULT_RESOURCE_SUSTAINED_SECONDS,
):
    """Evaluate observed telemetry; host CPU/RAM/swap require a sustained sample window."""
    collector = collector or {}
    cache_capacity = cache_capacity or {}
    storage_capacity = storage_capacity or {}
    resources = resources or {}
    thresholds = thresholds or DEFAULT_THRESHOLDS
    required_seconds = _finite_number(resource_sustained_seconds)
    if required_seconds is None or not 1 <= required_seconds <= MAX_RESOURCE_SUSTAINED_SECONDS:
        required_seconds = DEFAULT_RESOURCE_SUSTAINED_SECONDS
    required_seconds = int(required_seconds)
    clock = _clock(now)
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

    if not resources.get("available"):
        resource_error = resources.get("error")
        if resource_error and resource_error != "Waiting for host resource samples":
            alerts.append({
                "id": "host_resources_unavailable",
                "severity": "warning",
                "title": "Host resource telemetry is unavailable",
                "message": "Host CPU, RAM and swap counters could not be read; utilization thresholds cannot be evaluated.",
                "metric": "available",
                "value": False,
                "threshold": True,
            })
    else:
        current = resources.get("current") or {}
        points = resources.get("points") or []
        fresh, age, sample_seconds = _resource_samples_fresh(resources, clock)
        if not fresh:
            alerts.append({
                "id": "host_resources_stale",
                "severity": "warning",
                "title": "Host resource telemetry is stale",
                "message": "Recent CPU, RAM and swap samples are missing or out of date; utilization alerts are paused.",
                "metric": "sample_age_seconds",
                "value": None if age is None else round(age, 1),
                "threshold": max(5.0, 3.0 * sample_seconds),
            })
        else:
            for key, title, warning_key, critical_key in (
                ("cpu_pct", "Host CPU utilization is high", "cpu_warning_pct", "cpu_critical_pct"),
                ("ram_pct", "Host memory utilization is high", "ram_warning_pct", "ram_critical_pct"),
                ("swap_pct", "Host swap utilization is high", "swap_warning_pct", "swap_critical_pct"),
            ):
                _resource_percentage_alert(
                    alerts,
                    key.replace("_pct", "_utilization"),
                    title,
                    title.removesuffix(" is high"),
                    key,
                    current.get(key),
                    points,
                    thresholds[warning_key],
                    thresholds[critical_key],
                    required_seconds,
                    sample_seconds,
                    clock,
                )

    severity_rank = {"critical": 2, "warning": 1}
    alerts.sort(key=lambda item: (-severity_rank[item["severity"]], item["id"]))
    critical_count = sum(item["severity"] == "critical" for item in alerts)
    warning_count = len(alerts) - critical_count
    status = "critical" if critical_count else "warning" if warning_count else "ok"
    timestamp = now or datetime.now(timezone.utc)
    if isinstance(timestamp, datetime):
        timestamp = timestamp.replace(tzinfo=timezone.utc) if timestamp.tzinfo is None else timestamp.astimezone(timezone.utc)
        timestamp = timestamp.isoformat()
    return {
        "generated_at": timestamp,
        "status": status,
        "active_count": len(alerts),
        "critical_count": critical_count,
        "warning_count": warning_count,
        "thresholds": dict(thresholds),
        "resource_sustained_seconds": required_seconds,
        "alerts": alerts,
    }
