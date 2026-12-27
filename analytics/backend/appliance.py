"""Authenticated same-origin relay to an opt-in, fixed-command host agent."""
import base64
import binascii
import hmac
import json
import os
import re
import socket
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from backend.ops_origins import management_origins, policy_for_headers

router = APIRouter(prefix="/api/appliance")
HEX = re.compile(r"[0-9a-f]{64}\Z")
ACTOR = re.compile(r"[A-Za-z0-9_.-]{1,72}\Z")
SOCKET = "/run/xcache-ops/agent.sock"
RESPONSE_LIMIT = 3 * 1024 * 1024


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["restart", "reboot", "backup"]
    target: Literal["lancache", "analytics", "clickhouse", "collector", "backend",
                    "frontend", "host", "configuration"]


class Submission(Action):
    nonce: str = Field(pattern=r"^[a-f0-9]{64}$")
    confirmation: str = Field(default="", max_length=6)


class RestorePreview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    size: int = Field(strict=True, ge=4, le=2*1024*1024)


class RestoreExecution(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nonce: str = Field(pattern=r"^[a-f0-9]{64}$")
    confirmation: Literal["RESTORE"]


def authorize(request, *, mutate=False, sensitive=False):
    relay = os.environ.get("XCACHE_OPS_RELAY", "")
    operator = os.environ.get("XCACHE_OPS_OPERATOR", "")
    primary = os.environ.get("XCACHE_OPS_ORIGIN", "")
    if not HEX.fullmatch(relay) or not ACTOR.fullmatch(operator) or not primary:
        raise HTTPException(503, "Appliance operations are not enabled")
    try:
        allowed = management_origins(primary, os.environ.get("XCACHE_OPS_ORIGINS", ""))
    except ValueError:
        raise HTTPException(503, "Management origin configuration invalid") from None
    supplied = request.headers.get("X-XCache-Relay", "")
    username = request.headers.get("X-XCache-Operator", "")
    if not HEX.fullmatch(supplied) or not hmac.compare_digest(supplied, relay) or username != operator:
        raise HTTPException(403, "Appliance operator authentication required")
    try:
        policy = policy_for_headers(request.headers, allowed, mutate=mutate, sensitive=sensitive)
    except ValueError:
        raise HTTPException(403, "Listed management origin and secure same-origin access required") from None
    return username, policy


def actor(request, *, mutate=False, sensitive=False):
    return authorize(request, mutate=mutate, sensitive=sensitive)[0]


def relay(data):
    message = json.dumps(data, separators=(",", ":")).encode() + b"\n"
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(20)
            conn.connect(SOCKET)
            conn.sendall(message)
            with conn.makefile("rb") as stream:
                raw = stream.readline(RESPONSE_LIMIT + 1)
        if len(raw) > RESPONSE_LIMIT or not raw.endswith(b"\n"):
            raise ValueError("Invalid host response")
        reply = json.loads(raw)
        if reply.get("ok") is True and isinstance(reply.get("data"), dict):
            return reply["data"]
        # Never pass arbitrary agent error strings through to clients.
        status = reply.get("status")
        errors = {400: "Invalid operation or confirmation", 403: "Host authorization refused",
                  404: "Backup unavailable or expired", 409: "Operation busy, expired or already used",
                  429: "Too many pending confirmations"}
        if status in errors:
            restore_errors = {
                400: "Retained archive failed validation or confirmation invalid",
                404: "Selected file does not match a retained local backup",
                409: "Restore unavailable: mount/Compose incompatible, changed preview, expired confirmation or operation busy",
            }
            raise HTTPException(status, restore_errors.get(status, errors[status])
                                if data.get("op") in ("restore_preview", "restore_execute") else errors[status])
        raise ValueError("Agent error")
    except (OSError, ValueError, TypeError, AttributeError):
        raise HTTPException(503, "Host agent unavailable; check status before retrying") from None


@router.get("/status")
def status(request: Request):
    username, policy = authorize(request)
    result = relay({"op": "status", "actor": username})
    return {**result, "write_allowed": policy.secure, "access_mode": "read_write" if policy.secure else "read_only"}


@router.post("/challenge")
def challenge(request: Request, body: Action):
    return relay({"op": "challenge", "actor": actor(request, mutate=True), **body.model_dump()})


@router.post("/execute", status_code=202)
def execute(request: Request, body: Submission):
    return relay({"op": "submit", "actor": actor(request, mutate=True), **body.model_dump()})


@router.post("/restore/preview")
def restore_preview(request: Request, body: RestorePreview):
    return relay({"op": "restore_preview", "actor": actor(request, mutate=True), **body.model_dump()})


@router.post("/restore/execute", status_code=202)
def restore_execute(request: Request, body: RestoreExecution):
    return relay({"op": "restore_execute", "actor": actor(request, mutate=True), **body.model_dump()})


@router.get("/backups/{job_id}")
def download(request: Request, job_id: str):
    username = actor(request, sensitive=True)
    if not re.fullmatch(r"[a-f0-9]{32}", job_id):
        raise HTTPException(400, "Invalid backup ID")
    data = relay({"op": "download", "actor": username, "id": job_id})
    try:
        archive = base64.b64decode(data["archive"], validate=True)
        if not archive.startswith(b"PK") or len(archive) > 2 * 1024 * 1024:
            raise ValueError()
    except (KeyError, ValueError, TypeError, binascii.Error):
        raise HTTPException(503, "Invalid backup archive") from None
    return Response(content=archive, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="xcache-config-{job_id}.zip"',
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    })
