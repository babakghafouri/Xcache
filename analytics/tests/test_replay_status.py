import sqlite3

import pytest

from scripts.replay_status import read_status, render


def make_db(path, *, replay=(1000, 250), queue_rows=2):
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE queue (seq INTEGER PRIMARY KEY, payload TEXT NOT NULL)")
    db.executemany(
        "INSERT INTO queue(payload) VALUES (?)",
        [("{}",)] * queue_rows,
    )
    db.execute(
        "CREATE TABLE history_replay (id INTEGER PRIMARY KEY, target INTEGER, offset INTEGER)"
    )
    if replay is not None:
        db.execute("INSERT INTO history_replay VALUES (1, ?, ?)", replay)
    db.commit()
    db.close()


def test_reports_progress_and_shared_queue_without_exposing_file_identity(tmp_path):
    path = tmp_path / "spool.sqlite"
    make_db(path)
    status = read_status(path)
    assert status["replay_state"] == "in_progress"
    assert status["progress_pct"] == 25
    assert status["remaining_bytes"] == 750
    assert status["queue_rows"] == 2
    assert not status["replay_and_queue_drained"]
    output = render(status)
    assert "Collector queue (live + replay): 2 rows" in output
    assert "Database coverage/deduplication: not verified" in output
    assert str(path) not in output


def test_reports_drained_byte_replay_only_when_shared_queue_is_empty(tmp_path):
    path = tmp_path / "spool.sqlite"
    make_db(path, replay=(1000, 1000), queue_rows=0)
    status = read_status(path)
    assert status["byte_replay_complete"]
    assert status["shared_queue_drained"]
    assert status["replay_state"] == "bytes_complete_queue_drained"
    assert status["replay_and_queue_drained"]
    assert "database coverage/deduplication not verified" in render(status)


def test_does_not_call_byte_phase_complete_when_queue_still_has_rows(tmp_path):
    path = tmp_path / "spool.sqlite"
    make_db(path, replay=(1000, 1000), queue_rows=3)
    status = read_status(path)
    assert status["replay_state"] == "bytes_complete_queue_pending"
    assert status["byte_replay_complete"]
    assert not status["shared_queue_drained"]
    assert not status["replay_and_queue_drained"]
    assert "shared queue is not confirmed empty" in render(status)


def test_handles_uninitialized_or_legacy_spool_without_false_zero_progress(tmp_path):
    path = tmp_path / "spool.sqlite"
    make_db(path, replay=None, queue_rows=0)
    status = read_status(path)
    assert status == {"replay_state": "not_initialized", "queue_rows": 0}
    assert "Progress:" not in render(status)


def test_rejects_invalid_checkpoint(tmp_path):
    path = tmp_path / "spool.sqlite"
    make_db(path, replay=(10, 11), queue_rows=0)
    with pytest.raises(ValueError, match="invalid history-replay checkpoint"):
        read_status(path)


def test_database_reader_is_read_only(tmp_path):
    path = tmp_path / "spool.sqlite"
    make_db(path)
    before = sqlite3.connect(path).execute("SELECT count(*) FROM queue").fetchone()[0]
    read_status(path)
    after = sqlite3.connect(path).execute("SELECT count(*) FROM queue").fetchone()[0]
    assert after == before

    readonly = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    with pytest.raises(sqlite3.OperationalError):
        readonly.execute("INSERT INTO queue(payload) VALUES ('write-test')")
    readonly.close()
