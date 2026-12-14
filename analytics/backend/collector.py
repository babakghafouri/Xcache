"""Read-only health and queue diagnostics for the LANCache log collector."""
import os
import sqlite3
import time
from pathlib import Path


def _positive_int(value, default):
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return parsed if parsed > 0 else default


def _read_spool(state_dir, queue_limit):
    result = {
        "state_db_available": False,
        "queue_rows": None,
        "queue_limit_rows": queue_limit,
        "queue_utilization_pct": None,
        "replay": {
            "enabled": False,
            "state": "disabled",
            "target_bytes": None,
            "offset_bytes": None,
            "remaining_bytes": None,
            "progress_pct": None,
            "queue_drained": None,
        },
    }
    path = Path(state_dir) / "spool.sqlite"
    if not path.is_file():
        return result

    db = None
    try:
        # The collector-state volume is mounted read-only in the backend.
        db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
        db.execute("PRAGMA query_only=ON")
        tables = {
            row[0]
            for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name IN ('queue', 'history_replay')"
            )
        }
        if "queue" not in tables:
            return result

        queue_rows = int(db.execute("SELECT count(*) FROM queue").fetchone()[0])
        utilization = 100.0 * queue_rows / queue_limit
        replay = dict(result["replay"])
        if "history_replay" in tables:
            replay["enabled"] = True
            row = db.execute(
                "SELECT target, offset FROM history_replay WHERE id=1"
            ).fetchone()
            if row is None:
                replay["state"] = "not_initialized"
            else:
                target, offset = int(row[0]), int(row[1])
                if target < 0 or offset < 0 or offset > target:
                    replay["state"] = "invalid"
                else:
                    complete = offset >= target
                    replay.update(
                        state=(
                            "in_progress" if not complete else
                            "bytes_complete_queue_drained" if queue_rows == 0 else
                            "bytes_complete_queue_pending"
                        ),
                        target_bytes=target,
                        offset_bytes=offset,
                        remaining_bytes=max(0, target - offset),
                        progress_pct=100.0 if target == 0 else 100.0 * offset / target,
                        queue_drained=queue_rows == 0,
                    )
        result.update(
            state_db_available=True,
            queue_rows=queue_rows,
            queue_utilization_pct=utilization,
            replay=replay,
        )
        return result
    except (OSError, sqlite3.Error, ValueError, TypeError, OverflowError):
        # Do not expose paths, SQL errors, or database contents through the API.
        return result
    finally:
        if db is not None:
            db.close()


def collector_status(
    state_dir=None,
    now=None,
    max_age_seconds=90,
    max_queue_rows=None,
):
    """Return bounded collector diagnostics without modifying the spool."""
    state_dir = Path(state_dir or os.getenv("COLLECTOR_STATE_PATH", "/collector-state"))
    now = time.time() if now is None else float(now)
    max_age_seconds = _positive_int(max_age_seconds, 90)
    if max_queue_rows is not None:
        queue_limit = _positive_int(max_queue_rows, 200000)
    else:
        try:
            batch_limit = max(1, int(os.getenv("BATCH_SIZE", "2000")))
        except (TypeError, ValueError, OverflowError):
            batch_limit = 2000
        try:
            configured_limit = int(os.getenv("SPOOL_MAX_ROWS", "200000"))
        except (TypeError, ValueError, OverflowError):
            configured_limit = 200000
        # The Collector's effective cap is max(BATCH_SIZE, SPOOL_MAX_ROWS).
        queue_limit = max(batch_limit, configured_limit)

    heartbeat_age = None
    try:
        heartbeat_age = max(0.0, now - (state_dir / "heartbeat").stat().st_mtime)
    except OSError:
        pass

    spool = _read_spool(state_dir, queue_limit)
    warnings = []
    if heartbeat_age is None:
        status = "unknown"
        warnings.append("Collector heartbeat has not been observed")
    elif heartbeat_age > max_age_seconds:
        status = "stale"
        warnings.append("Collector heartbeat is stale")
    elif not spool["state_db_available"]:
        status = "degraded"
        warnings.append("Collector spool database is unavailable")
    elif spool["queue_utilization_pct"] >= 90:
        status = "warning"
        warnings.append("Collector queue is above 90% of configured capacity")
    else:
        status = "healthy"

    replay = spool["replay"]
    if replay["state"] == "invalid":
        warnings.append("History replay checkpoint is invalid")
    elif replay["state"] == "bytes_complete_queue_pending":
        warnings.append("History byte replay is complete but the shared queue still has pending rows")

    return {
        "available": heartbeat_age is not None,
        "status": status,
        "heartbeat_age_seconds": None if heartbeat_age is None else round(heartbeat_age, 1),
        "heartbeat_max_age_seconds": max_age_seconds,
        **spool,
        "warnings": warnings,
    }
