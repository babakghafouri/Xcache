#!/usr/bin/env python3
"""Read-only Apple Content Caching telemetry collector for macOS.

It never activates/deactivates the cache or changes macOS settings.
"""
import argparse
import datetime as dt
import json
import os
import pathlib
import subprocess
import sys
import urllib.error
import urllib.request


def run_tool(command):
    try:
        result = subprocess.run(
            ["AssetCacheManagerUtil", command],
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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="xcache-apple-content-cache.json")
    parser.add_argument("--upload", action="store_true")
    parser.add_argument("--api", default=os.environ.get("XCACHE_API_BASE", ""))
    parser.add_argument("--agent-id", default=os.environ.get("XCACHE_AGENT_ID", "apple-mac"))
    args = parser.parse_args()

    status = run_tool("status")
    settings = run_tool("settings")
    activated = run_tool("isActivated")
    normalized = activated["stdout"].strip().lower()
    metrics = {}
    if activated["exit_code"] == 0:
        if normalized in {"true", "yes", "1", "activated", "is activated"}:
            metrics["cache_activated"] = True
        elif normalized in {"false", "no", "0", "not activated", "deactivated"}:
            metrics["cache_activated"] = False

    report = {
        "provider_id": "apple-app-store",
        "agent_id": args.agent_id,
        "observed_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "collector": "AssetCacheManagerUtil-read-only",
        "metrics": metrics,
        "metric_quality": "command-derived" if metrics else "status-only-unparsed",
        "commands": {"status": status, "settings": settings, "isActivated": activated},
        "payload_cache_enabled_in_xcache": False,
        "note": "This reports macOS Content Caching state only; it is not proof of an App Store payload cache hit.",
    }
    output = pathlib.Path(args.output)
    output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))

    if args.upload:
        if not metrics:
            raise SystemExit("No recognized activation metric; evidence saved locally and upload skipped.")
        if not args.api.startswith("https://"):
            raise SystemExit("XCACHE_API_BASE must be an HTTPS URL.")
        token = os.environ.get("XCACHE_API_TOKEN", "")
        if not token:
            raise SystemExit("XCACHE_API_TOKEN is required.")
        payload = {key: report[key] for key in ("provider_id", "agent_id", "observed_at", "metrics")}
        request = urllib.request.Request(
            args.api.rstrip("/") + "/api/v1/integrations/app-stores/telemetry",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                print(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError) as exc:
            raise SystemExit("Telemetry upload failed; local evidence was preserved: " + str(exc))


if __name__ == "__main__":
    main()
