"""Persistent alert settings and transition history backed by ClickHouse."""
from datetime import datetime, timezone
import time
import uuid

from common.db import connect


DDL = (
    """CREATE TABLE IF NOT EXISTS analytics.alert_settings (
        setting_key String,
        setting_value Float64,
        revision UInt64,
        updated_at DateTime64(3, 'UTC')
    ) ENGINE = ReplacingMergeTree(revision) ORDER BY setting_key""",
    """CREATE TABLE IF NOT EXISTS analytics.alert_state (
        alert_id String,
        state LowCardinality(String),
        severity LowCardinality(String),
        title String,
        message String,
        metric String,
        value Nullable(Float64),
        threshold Nullable(Float64),
        revision UInt64,
        updated_at DateTime64(3, 'UTC')
    ) ENGINE = ReplacingMergeTree(revision) ORDER BY alert_id""",
    """CREATE TABLE IF NOT EXISTS analytics.alert_history (
        event_id UUID,
        alert_id String,
        transition LowCardinality(String),
        state LowCardinality(String),
        severity LowCardinality(String),
        title String,
        message String,
        metric String,
        value Nullable(Float64),
        threshold Nullable(Float64),
        observed_at DateTime64(3, 'UTC')
    ) ENGINE = MergeTree ORDER BY (observed_at, alert_id, event_id)
      TTL observed_at + INTERVAL 180 DAY DELETE""",
)


class AlertStore:
    """Small persistence boundary; all ClickHouse clients are short-lived."""

    def ensure_schema(self):
        client = connect()
        try:
            for statement in DDL:
                client.command(statement)
        finally:
            client.close()

    def load_settings(self):
        client = connect()
        try:
            result = client.query(
                "SELECT setting_key, setting_value FROM analytics.alert_settings FINAL"
            )
            return {key: float(value) for key, value in result.result_rows}
        finally:
            client.close()

    def save_settings(self, values):
        now = datetime.now(timezone.utc)
        revision = time.time_ns()
        rows = [(key, float(value), revision, now) for key, value in sorted(values.items())]
        client = connect()
        try:
            client.insert(
                "analytics.alert_settings", rows,
                column_names=["setting_key", "setting_value", "revision", "updated_at"],
            )
        finally:
            client.close()

    def load_active(self):
        client = connect()
        try:
            result = client.query(
                """SELECT alert_id, severity, title, message, metric, value, threshold
                   FROM analytics.alert_state FINAL WHERE state = 'active'"""
            )
            columns = result.column_names
            return {row[0]: dict(zip(columns, row)) for row in result.result_rows}
        finally:
            client.close()

    def write_transitions(self, transitions):
        if not transitions:
            return
        now = datetime.now(timezone.utc)
        revision = time.time_ns()
        state_rows = []
        history_rows = []
        for item in transitions:
            state = item["state"]
            values = (
                item["id"], state, item.get("severity", "warning"),
                item.get("title", ""), item.get("message", ""),
                item.get("metric", ""), item.get("value"), item.get("threshold"),
                revision, now,
            )
            state_rows.append(values)
            history_rows.append((
                str(uuid.uuid4()), item["id"], item["transition"], state,
                item.get("severity", "warning"), item.get("title", ""),
                item.get("message", ""), item.get("metric", ""),
                item.get("value"), item.get("threshold"), now,
            ))
        client = connect()
        try:
            client.insert(
                "analytics.alert_state", state_rows,
                column_names=["alert_id", "state", "severity", "title", "message",
                              "metric", "value", "threshold", "revision", "updated_at"],
            )
            client.insert(
                "analytics.alert_history", history_rows,
                column_names=["event_id", "alert_id", "transition", "state", "severity",
                              "title", "message", "metric", "value", "threshold", "observed_at"],
            )
        finally:
            client.close()

    def read_history(self, limit=100):
        limit = max(1, min(int(limit), 200))
        client = connect()
        try:
            result = client.query(
                """SELECT observed_at, alert_id, transition, state, severity, title,
                          message, metric, value, threshold
                   FROM analytics.alert_history
                   ORDER BY observed_at DESC, alert_id LIMIT {limit:UInt32}""",
                parameters={"limit": limit},
                settings={"readonly": 1, "max_execution_time": 10, "max_result_rows": 200},
            )
            return [dict(zip(result.column_names, row)) for row in result.result_rows]
        finally:
            client.close()
