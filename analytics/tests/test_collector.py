import sqlite3
import os

from backend.collector import collector_status


def make_state(path, *, queue_rows=2, replay=None, heartbeat=990):
    path.mkdir(parents=True, exist_ok=True)
    os.utime(path, (heartbeat, heartbeat))
    (path / "heartbeat").touch()
    os.utime(path / "heartbeat", (heartbeat, heartbeat))
    db = sqlite3.connect(path / "spool.sqlite")
    db.execute("CREATE TABLE queue (seq INTEGER PRIMARY KEY, payload TEXT NOT NULL)")
    db.executemany("INSERT INTO queue(payload) VALUES (?)", [("{}",)] * queue_rows)
    if replay is not None:
        db.execute(
            "CREATE TABLE history_replay (id INTEGER PRIMARY KEY, target INTEGER, offset INTEGER)"
        )
        if replay != "empty":
            db.execute("INSERT INTO history_replay VALUES (1, ?, ?)", replay)
    db.commit()
    db.close()


def test_reports_fresh_collector_heartbeat_and_queue_depth(tmp_path):
    make_state(tmp_path, queue_rows=3)
    result = collector_status(tmp_path, now=1000, max_queue_rows=10)
    assert result["available"]
    assert result["status"] == "healthy"
    assert result["heartbeat_age_seconds"] == 10
    assert result["state_db_available"]
    assert result["queue_rows"] == 3
    assert result["queue_limit_rows"] == 10
    assert result["queue_utilization_pct"] == 30
    assert result["replay"]["state"] == "disabled"
    assert result["warnings"] == []


def test_reports_stale_and_missing_heartbeat_without_claiming_health(tmp_path):
    make_state(tmp_path, heartbeat=800)
    stale = collector_status(tmp_path, now=1000)
    assert stale["status"] == "stale"
    assert stale["available"]
    assert "Collector heartbeat is stale" in stale["warnings"]

    (tmp_path / "heartbeat").unlink()
    missing = collector_status(tmp_path, now=1000)
    assert missing["status"] == "unknown"
    assert not missing["available"]
    assert missing["heartbeat_age_seconds"] is None


def test_warns_when_queue_is_near_capacity(tmp_path):
    make_state(tmp_path, queue_rows=9)
    result = collector_status(tmp_path, now=1000, max_queue_rows=10)
    assert result["status"] == "warning"
    assert result["queue_utilization_pct"] == 90
    assert result["warnings"] == [
        "Collector queue is above 90% of configured capacity"
    ]


def test_reports_history_replay_progress_and_shared_queue(tmp_path):
    make_state(tmp_path, queue_rows=2, replay=(1000, 250))
    result = collector_status(tmp_path, now=1000)
    replay = result["replay"]
    assert replay["enabled"]
    assert replay["state"] == "in_progress"
    assert replay["progress_pct"] == 25
    assert replay["remaining_bytes"] == 750
    assert replay["queue_drained"] is False
    assert result["queue_rows"] == 2


def test_distinguishes_byte_complete_replay_from_drained_shared_queue(tmp_path):
    make_state(tmp_path, queue_rows=0, replay=(1000, 1000))
    drained = collector_status(tmp_path, now=1000)
    assert drained["replay"]["state"] == "bytes_complete_queue_drained"
    assert drained["replay"]["queue_drained"] is True

    other = tmp_path / "other"
    make_state(other, queue_rows=1, replay=(1000, 1000))
    pending = collector_status(other, now=1000)
    assert pending["replay"]["state"] == "bytes_complete_queue_pending"
    assert pending["replay"]["queue_drained"] is False
    assert any("shared queue" in warning for warning in pending["warnings"])


def test_degrades_if_spool_is_missing_or_invalid(tmp_path):
    make_state(tmp_path, queue_rows=0)
    (tmp_path / "spool.sqlite").unlink()
    result = collector_status(tmp_path, now=1000)
    assert result["status"] == "degraded"
    assert result["available"]
    assert not result["state_db_available"]
    assert result["queue_rows"] is None

    invalid = tmp_path / "invalid"
    invalid.mkdir()
    (invalid / "heartbeat").touch()
    (invalid / "spool.sqlite").write_text("not a sqlite database")
    result = collector_status(invalid, now=1000)
    assert result["status"] == "degraded"
    assert not result["state_db_available"]


def test_rejects_invalid_replay_checkpoint(tmp_path):
    make_state(tmp_path, replay=(10, 11))
    result = collector_status(tmp_path, now=1000)
    assert result["replay"]["state"] == "invalid"
    assert "History replay checkpoint is invalid" in result["warnings"]


def test_spool_diagnostics_are_read_only(tmp_path):
    make_state(tmp_path, queue_rows=2, replay=(1000, 250))
    path = tmp_path / "spool.sqlite"
    before = sqlite3.connect(path).execute("SELECT count(*) FROM queue").fetchone()[0]
    collector_status(tmp_path, now=1000)
    after = sqlite3.connect(path).execute("SELECT count(*) FROM queue").fetchone()[0]
    assert after == before

    readonly = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    readonly.execute("PRAGMA query_only=ON")
    try:
        readonly.execute("INSERT INTO queue(payload) VALUES ('write-test')")
        assert False, "read-only spool must reject writes"
    except sqlite3.OperationalError:
        pass
    finally:
        readonly.close()


def test_queue_limit_matches_effective_collector_cap(tmp_path, monkeypatch):
    make_state(tmp_path, queue_rows=250)
    monkeypatch.setenv("BATCH_SIZE", "500")
    monkeypatch.setenv("SPOOL_MAX_ROWS", "100")
    result = collector_status(tmp_path, now=1000)
    assert result["queue_limit_rows"] == 500
    assert result["queue_utilization_pct"] == 50


def test_zero_batch_size_uses_collectors_minimum_one_row(tmp_path, monkeypatch):
    make_state(tmp_path, queue_rows=50)
    monkeypatch.setenv("BATCH_SIZE", "0")
    monkeypatch.setenv("SPOOL_MAX_ROWS", "100")
    result = collector_status(tmp_path, now=1000)
    assert result["queue_limit_rows"] == 100
    assert result["queue_utilization_pct"] == 50
