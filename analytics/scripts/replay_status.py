#!/usr/bin/env python3
"""Read-only summary of the Collector's durable history-replay state."""
from pathlib import Path
import sqlite3
import sys


def read_status(path="/state/spool.sqlite"):
    db_path = Path(path)
    if not db_path.is_file():
        raise FileNotFoundError("collector spool database is unavailable")

    uri = f"{db_path.resolve().as_uri()}?mode=ro"
    db = sqlite3.connect(uri, uri=True, timeout=2)
    try:
        db.execute("PRAGMA query_only=ON")
        tables = {
            row[0]
            for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name IN ('queue', 'history_replay')"
            )
        }
        queue_rows = db.execute("SELECT count(*) FROM queue").fetchone()[0] if "queue" in tables else None
        if "history_replay" not in tables:
            return {"replay_state": "not_initialized", "queue_rows": queue_rows}

        row = db.execute(
            "SELECT target, offset FROM history_replay WHERE id=1"
        ).fetchone()
        if row is None:
            return {"replay_state": "not_initialized", "queue_rows": queue_rows}

        target, offset = (int(row[0]), int(row[1]))
        if target < 0 or offset < 0 or offset > target:
            raise ValueError("invalid history-replay checkpoint")
        progress = 100.0 if target == 0 else 100.0 * offset / target
        remaining = max(0, target - offset)
        byte_complete = offset >= target
        drained = queue_rows == 0 if queue_rows is not None else False
        if not byte_complete:
            replay_state = "in_progress"
        elif queue_rows is None:
            replay_state = "bytes_complete_queue_unknown"
        elif drained:
            replay_state = "bytes_complete_queue_drained"
        else:
            replay_state = "bytes_complete_queue_pending"
        return {
            "replay_state": replay_state,
            "target_bytes": target,
            "offset_bytes": offset,
            "remaining_bytes": remaining,
            "progress_pct": progress,
            "queue_rows": queue_rows,
            "byte_replay_complete": byte_complete,
            "shared_queue_drained": drained,
            "replay_and_queue_drained": byte_complete and drained,
        }
    finally:
        db.close()


def render(status):
    lines = [f"History replay: {status['replay_state']}"]
    if "target_bytes" in status:
        lines.extend(
            [
                f"Progress: {status['progress_pct']:.2f}% "
                f"({status['offset_bytes']:,}/{status['target_bytes']:,} bytes)",
                f"Remaining: {status['remaining_bytes'] / (1024 ** 3):.2f} GiB",
                f"Byte replay complete: {'yes' if status['byte_replay_complete'] else 'no'}",
            ]
        )
    queue_rows = status.get("queue_rows")
    lines.append(
        "Collector queue (live + replay): "
        + (f"{queue_rows:,} rows" if queue_rows is not None else "unavailable")
    )
    if status.get("replay_and_queue_drained"):
        lines.append("Byte replay and shared queue: drained; database coverage/deduplication not verified")
    elif status.get("byte_replay_complete"):
        lines.append("Byte replay complete, but the shared queue is not confirmed empty")
        lines.append("Database coverage/deduplication: not verified by this SQLite-only check")
    else:
        lines.append("Database coverage/deduplication: not verified by this SQLite-only check")
    return "\n".join(lines)


def main(argv=None):
    argv = sys.argv if argv is None else argv
    path = argv[1] if len(argv) > 1 else "/state/spool.sqlite"
    try:
        print(render(read_status(path)))
    except (OSError, sqlite3.Error, ValueError) as exc:
        print(f"History status unavailable ({type(exc).__name__})", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
