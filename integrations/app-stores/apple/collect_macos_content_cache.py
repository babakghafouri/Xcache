#!/usr/bin/env python3
"""Read-only Apple Content Caching metrics collector for macOS.

Reads Apple's local Core Data metrics database in SQLite read-only mode.
It never changes Content Caching settings or client network configuration.
"""
import argparse
import datetime as dt
import json
import os
import pathlib
import re
import sqlite3
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

METRICS_DB = pathlib.Path(
    "/Library/Application Support/Apple/AssetCache/Metrics/Metrics.db"
)
CORE_DATA_EPOCH = 978307200
FIELD_MAP = {
    "bytesfromcachetoclient": "bytes_from_cache_to_client",
    "bytesfromorigintoclient": "bytes_from_origin_to_client",
    "bytesfromparenttoclient": "bytes_from_parent_to_client",
    "bytesfrompeertoclient": "bytes_from_peer_to_client",
    "bytespurgedtotal": "bytes_purged_total",
    "requestsrejectedfornospace": "requests_rejected_for_no_space",
}


def run_tool(command):
    try:
        result = subprocess.run(
            ["/usr/bin/AssetCacheManagerUtil", command],
            check=False,
            capture_output=True,
            text=True,
            timeout=12,
        )
        return {
            "exit_code": result.returncode,
            "stdout": result.stdout.strip(),
            "stderr": result.stderr.strip(),
        }
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"exit_code": None, "stdout": "", "stderr": str(exc)}


def read_metrics(minutes):
    if not METRICS_DB.is_file():
        raise RuntimeError(
            "Apple Metrics.db is not present yet. Enable Content Caching and wait "
            "for its first metrics interval before collecting served-byte evidence."
        )

    uri = "file:" + urllib.parse.quote(str(METRICS_DB), safe="/") + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=5)
    connection.row_factory = sqlite3.Row
    try:
        tables = [
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        ]
        selected = None
        columns = {}
        for table in tables:
            info = connection.execute(
                'PRAGMA table_info("' + table.replace('"', '""') + '")'
            ).fetchall()
            candidate = {
                re.sub(r"^z", "", row["name"].lower()): row["name"]
                for row in info
            }
            if "creationdate" in candidate and any(
                key in candidate for key in FIELD_MAP
            ):
                selected = table
                columns = candidate
                break
        if not selected:
            raise RuntimeError(
                "The Apple metrics database schema is not recognized. "
                "No cache-hit metrics were inferred."
            )
        required_metrics = {"bytesfromcachetoclient", "bytesfromorigintoclient"}
        if not required_metrics.issubset(columns):
            raise RuntimeError(
                "The Apple metrics database is missing required cache/origin byte fields. "
                "No cache-hit ratio was inferred."
            )

        date_column = columns["creationdate"].replace('"', '""')
        table_name = selected.replace('"', '""')
        rows = connection.execute(
            'SELECT * FROM "' + table_name + '" ORDER BY "' + date_column + '" DESC LIMIT 120'
        ).fetchall()

        now = dt.datetime.now(dt.timezone.utc).timestamp()
        cutoff = now - minutes * 60
        totals = {target: 0 for source, target in FIELD_MAP.items() if source in columns}
        row_count = 0
        newest = None
        for row in rows:
            raw_date = row[columns["creationdate"]]
            if raw_date is None:
                continue
            timestamp = float(raw_date)
            if timestamp < 1000000000:
                timestamp += CORE_DATA_EPOCH
            if timestamp < cutoff:
                continue
            row_count += 1
            newest = max(newest or timestamp, timestamp)
            for source, target in FIELD_MAP.items():
                column = columns.get(source)
                if column is None:
                    continue
                value = row[column]
                if value is not None:
                    number = int(value)
                    if number >= 0:
                        totals[target] += number

        if row_count == 0:
            raise RuntimeError(
                "No Apple metrics rows were found in the selected time window. "
                "Wait for another metrics interval; do not treat missing data as zero."
            )

        served = sum(
            totals.get(key, 0)
            for key in (
                "bytes_from_cache_to_client",
                "bytes_from_origin_to_client",
                "bytes_from_parent_to_client",
                "bytes_from_peer_to_client",
            )
        )
        cached = totals["bytes_from_cache_to_client"]
        totals["bytes_served_to_client"] = served
        if served > 0:
            totals["cache_hit_ratio_basis_points"] = round(cached * 10000 / served)
        totals["metric_rows"] = row_count
        totals["window_seconds"] = minutes * 60
        return totals, newest
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="xcache-apple-content-cache.json")
    parser.add_argument("--window-minutes", type=int, default=10)
    parser.add_argument("--upload", action="store_true")
    parser.add_argument("--api", default=os.environ.get("XCACHE_API_BASE", ""))
    parser.add_argument(
        "--agent-id",
        default=os.environ.get("XCACHE_AGENT_ID", "apple-content-cache"),
    )
    args = parser.parse_args()
    if args.window_minutes < 1 or args.window_minutes > 60:
        raise SystemExit("--window-minutes must be between 1 and 60.")

    activated = run_tool("isActivated")
    activation_text = activated["stdout"].strip().lower()
    metrics = {}
    if activated["exit_code"] == 0:
        if re.search(r"(^|[^a-z])(true|yes|activated)([^a-z]|$)", activation_text) or activation_text in {"1"}:
            metrics["cache_activated"] = True
        elif re.search(r"(^|[^a-z])(false|no|not activated|deactivated)([^a-z]|$)", activation_text) or activation_text in {"0"}:
            metrics["cache_activated"] = False

    quality = "activation_only"
    newest_metric = None
    metric_error = None
    try:
        apple_metrics, newest_metric = read_metrics(args.window_minutes)
        metrics.update(apple_metrics)
        quality = "apple_native_content_cache_metrics"
    except (OSError, sqlite3.Error, RuntimeError, ValueError) as exc:
        metric_error = str(exc)

    report = {
        "provider_id": "apple-app-store",
        "agent_id": args.agent_id,
        "observed_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "collector": "AssetCacheManagerUtil+Apple-CoreData-Metrics-read-only",
        "metrics": metrics,
        "metric_quality": quality,
        "latest_metric_timestamp": (
            dt.datetime.fromtimestamp(newest_metric, dt.timezone.utc).isoformat()
            if newest_metric
            else None
        ),
        "commands": {"isActivated": activated},
        "metrics_error": metric_error,
        "payload_cache_enabled_in_xcache": False,
        "note": (
            "Apple native cache-served bytes are reported from the local Metrics.db. "
            "They are host-wide counters; correlate a controlled client test window "
            "before attributing savings to a specific App Store download."
        ),
    }
    pathlib.Path(args.output).write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, indent=2))

    if args.upload:
        if not any(key in metrics for key in (
            "cache_activated", "bytes_from_cache_to_client"
        )):
            raise SystemExit(
                "No supported Apple metric is available; local evidence was preserved "
                "and upload skipped."
            )
        if not args.api.startswith("https://"):
            raise SystemExit("XCACHE_API_BASE must be an HTTPS URL.")
        token = os.environ.get("XCACHE_API_TOKEN", "")
        token_file = os.environ.get("XCACHE_API_TOKEN_FILE", "")
        if not token and token_file:
            try:
                token = pathlib.Path(token_file).read_text(encoding="utf-8").strip()
            except OSError as exc:
                raise SystemExit("Unable to read XCACHE_API_TOKEN_FILE: " + str(exc))
        if not token:
            raise SystemExit("XCACHE_API_TOKEN or XCACHE_API_TOKEN_FILE is required.")
        payload = {
            key: report[key]
            for key in ("provider_id", "agent_id", "observed_at", "metrics")
        }
        request = urllib.request.Request(
            args.api.rstrip("/")
            + "/api/v1/integrations/app-stores/telemetry",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": "Bearer " + token,
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                print(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError) as exc:
            raise SystemExit(
                "Telemetry upload failed; local evidence was preserved: " + str(exc)
            )


if __name__ == "__main__":
    main()
