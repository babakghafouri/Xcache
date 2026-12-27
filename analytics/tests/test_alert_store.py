from datetime import datetime, timezone

from backend.alert_store import AlertStore


class Result:
    def __init__(self, names, rows):
        self.column_names = names
        self.result_rows = rows


class FakeClient:
    def __init__(self):
        self.commands = []
        self.queries = []
        self.inserts = []
        self.closed = False

    def command(self, sql):
        self.commands.append(sql)

    def query(self, sql, parameters=None, settings=None):
        self.queries.append((sql, parameters, settings))
        if "alert_settings" in sql:
            return Result(["setting_key", "setting_value"], [("disk_warning_pct", 70.0)])
        if "alert_state" in sql:
            return Result(
                ["alert_id", "severity", "title", "message", "metric", "value", "threshold"],
                [("disk", "warning", "Disk high", "Disk is high", "percent", 88.0, 85.0)],
            )
        return Result(
            ["observed_at", "alert_id", "transition", "state", "severity", "title", "message",
             "metric", "value", "threshold"],
            [(datetime.now(timezone.utc), "disk", "opened", "active", "warning",
              "Disk high", "Disk is high", "percent", 88.0, 85.0)],
        )

    def insert(self, table, rows, column_names):
        self.inserts.append((table, rows, column_names))

    def close(self):
        self.closed = True


def test_schema_is_created_idempotently(monkeypatch):
    client = FakeClient()
    monkeypatch.setattr("backend.alert_store.connect", lambda: client)
    AlertStore().ensure_schema()
    assert len(client.commands) == 3
    assert "alert_settings" in client.commands[0]
    assert "alert_state" in client.commands[1]
    assert "alert_history" in client.commands[2]
    assert client.closed


def test_settings_are_loaded_and_written(monkeypatch):
    client = FakeClient()
    monkeypatch.setattr("backend.alert_store.connect", lambda: client)
    store = AlertStore()
    assert store.load_settings() == {"disk_warning_pct": 70.0}
    store.save_settings({"disk_warning_pct": 70, "resource_sustained_seconds": 15})
    assert client.inserts[0][0] == "analytics.alert_settings"
    assert len(client.inserts[0][1]) == 2
    assert client.closed


def test_active_alert_state_is_loaded(monkeypatch):
    client = FakeClient()
    monkeypatch.setattr("backend.alert_store.connect", lambda: client)
    active = AlertStore().load_active()
    assert active["disk"]["severity"] == "warning"
    assert active["disk"]["value"] == 88.0


def test_transitions_write_current_state_and_append_only_history(monkeypatch):
    client = FakeClient()
    monkeypatch.setattr("backend.alert_store.connect", lambda: client)
    AlertStore().write_transitions([{
        "id": "disk", "transition": "opened", "state": "active",
        "severity": "warning", "title": "Disk high", "message": "Disk is high",
        "metric": "percent", "value": 88.0, "threshold": 85.0,
    }])
    assert [item[0] for item in client.inserts] == [
        "analytics.alert_state", "analytics.alert_history",
    ]
    assert client.inserts[0][1][0][0] == "disk"
    assert client.inserts[1][1][0][2] == "opened"


def test_history_read_is_bounded_and_read_only(monkeypatch):
    client = FakeClient()
    monkeypatch.setattr("backend.alert_store.connect", lambda: client)
    rows = AlertStore().read_history(500)
    assert len(rows) == 1 and rows[0]["transition"] == "opened"
    sql, params, settings = client.queries[0]
    assert params == {"limit": 200}
    assert settings["readonly"] == 1
    assert "ORDER BY observed_at DESC" in sql
