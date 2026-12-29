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
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect
from backend.ops_origins import management_origins, policy_for_headers
from backend.product_release import release_cache
from backend.service_release import service_catalog_cache

router = APIRouter(prefix="/api/appliance")
HEX = re.compile(r"[0-9a-f]{64}\Z")
ACTOR = re.compile(r"[A-Za-z0-9_.-]{1,72}\Z")
SOCKET = "/run/xcache-ops/agent.sock"
RESPONSE_LIMIT = 3 * 1024 * 1024
PASSWORD_LIMIT = 2048
PASSWORD_FORMAT = re.compile(r"[A-Za-z0-9._~!@%+=,:/-]{16,72}\Z")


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


class EmptyAdminRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StorageExecution(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nonce: str = Field(pattern=r"^[a-f0-9]{64}$")
    confirmation: str = Field(pattern=r"^GROW [a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$")


class NetworkPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["dhcp","static"]
    address: str | None = Field(default=None,max_length=64)
    gateway: str | None = Field(default=None,max_length=64)
    dns: list[str] | None = Field(default=None,max_length=4)


class NetworkExecution(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nonce: str = Field(pattern=r"^[a-f0-9]{64}$")
    confirmation: Literal["APPLY"]


class NetworkConfirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(pattern=r"^[a-f0-9]{64}$")
    confirmation: Literal["KEEP"]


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
            if data.get("op") in ("storage_status","storage_preview","storage_execute","network_status","network_preview","network_execute","network_trial","network_confirm"):
                raise HTTPException(status, {400:"Invalid administration request",
                    409:"Administration status, validation or confirmation unavailable; refresh before retrying",
                    429:"Too many pending confirmations"}.get(status,errors[status]))
            if data.get("op") in ("password_challenge", "password_execute"):
                raise HTTPException(status, {400: "Invalid password request", 409: "Password operation busy, unavailable or confirmation expired",
                                               429: "Password operation rate limited; try later"}.get(status, errors[status]))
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


async def password_body(request, expected):
    # Manual bounded decoding avoids default validation responses echoing
    # raw Pydantic input containing password fields.
    raw = bytearray()
    try:
        async for part in request.stream():
            if len(raw) + len(part) > PASSWORD_LIMIT:
                raise ValueError()
            raw.extend(part)
        def unique(pairs):
            obj = {}
            for key, value in pairs:
                if key in obj:
                    raise ValueError()
                obj[key] = value
            return obj
        body = json.loads(raw, object_pairs_hook=unique)
        if not isinstance(body, dict) or set(body) != expected:
            raise ValueError()
        return body
    except (ValueError, UnicodeError, TypeError, ClientDisconnect):
        raise HTTPException(400, "Invalid password request") from None


@router.post("/password/challenge")
async def password_challenge(request: Request):
    username = actor(request, mutate=True)
    await password_body(request, set())
    return await run_in_threadpool(relay, {"op": "password_challenge", "actor": username})


@router.post("/password/execute", status_code=202)
async def password_execute(request: Request):
    username = actor(request, mutate=True)
    data = await password_body(request, {"nonce", "confirmation", "current_password",
                                        "new_password", "repeat_password"})
    current, new, repeated, nonce = (data[k] for k in ("current_password","new_password","repeat_password","nonce"))
    if (not all(isinstance(v, str) for v in (current,new,repeated,nonce))
            or not PASSWORD_FORMAT.fullmatch(current) or not PASSWORD_FORMAT.fullmatch(new)
            or not PASSWORD_FORMAT.fullmatch(repeated) or not HEX.fullmatch(nonce)
            or not hmac.compare_digest(new,repeated) or hmac.compare_digest(current,new)
            or data["confirmation"] != "CHANGE"):
        raise HTTPException(400, "Invalid password request")
    return await run_in_threadpool(relay, {"op": "password_execute", "actor": username,
                                          "nonce": nonce, "confirmation": "CHANGE",
                                          "current_password": current, "new_password": new})


@router.get("/storage/status")
def storage_status(request: Request):
    return relay({"op":"storage_status","actor":actor(request,sensitive=True)})


@router.post("/storage/preview")
def storage_preview(request: Request, body: EmptyAdminRequest):
    return relay({"op":"storage_preview","actor":actor(request,mutate=True)})


@router.post("/storage/execute",status_code=202)
def storage_execute(request: Request, body: StorageExecution):
    return relay({"op":"storage_execute","actor":actor(request,mutate=True),**body.model_dump()})


class StoragePreparationExecution(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nonce: str = Field(pattern=r"^[a-f0-9]{64}$")
    confirmation: str = Field(pattern=r"^PREPARE (?:wwn-|scsi-|nvme-|ata-|virtio-)[A-Za-z0-9._:+-]{1,120}$")


@router.get("/storage/prepare/status")
def storage_prepare_status(request: Request):
    return relay({"op":"storage_prepare_status","actor":actor(request,sensitive=True)})


@router.post("/storage/prepare/preview")
def storage_prepare_preview(request: Request, body: EmptyAdminRequest):
    return relay({"op":"storage_prepare_preview","actor":actor(request,mutate=True)})


@router.post("/storage/prepare/execute",status_code=202)
def storage_prepare_execute(request: Request, body: StoragePreparationExecution):
    return relay({"op":"storage_prepare_execute","actor":actor(request,mutate=True),**body.model_dump()})


def product_release_inventory(operator):
    try:
        return relay({"op":"product_release_identity","actor":operator})
    except HTTPException:
        return None


@router.get("/product-release/status")
def product_release_status(request: Request):
    operator=actor(request,sensitive=True)
    return release_cache.check(product_release_inventory(operator))


@router.post("/product-release/check")
def product_release_check(request: Request, body: EmptyAdminRequest):
    operator=actor(request,mutate=True)
    return release_cache.check(product_release_inventory(operator),force=True)


@router.get("/updates/status")
def updates_status(request: Request):
    # Inventory is management-only; OS package installation is not exposed.
    return relay({"op":"updates_status","actor":actor(request,sensitive=True)})


class UpdateRefresh(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nonce: str = Field(pattern=r"^[a-f0-9]{64}$")
    confirmation: Literal["REFRESH"]


@router.post("/updates/preview")
def updates_preview(request: Request, body: EmptyAdminRequest):
    return relay({"op":"updates_preview","actor":actor(request,mutate=True)})


@router.post("/updates/challenge")
def updates_challenge(request: Request, body: EmptyAdminRequest):
    return relay({"op":"updates_challenge","actor":actor(request,mutate=True)})


@router.post("/updates/refresh",status_code=202)
def updates_refresh(request: Request, body: UpdateRefresh):
    return relay({"op":"updates_refresh","actor":actor(request,mutate=True),**body.model_dump()})


class FrontendUpdateExecution(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nonce: str = Field(pattern=r"^[a-f0-9]{64}$")
    confirmation: Literal["UPDATE"]
    out_of_band: StrictBool


class ServiceReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["cache","collector"]


class ServiceExecution(ServiceReview):
    nonce: str = Field(pattern=r"^[a-f0-9]{64}$")
    confirmation: Literal["UPDATE"]
    out_of_band: StrictBool


@router.get("/updates/service/status")
def service_update_status(request: Request):
    return relay({"op":"service_update_status","actor":actor(request,sensitive=True)})


@router.post("/updates/service/check")
def service_update_check(request: Request, body: ServiceReview):
    username=actor(request,mutate=True)
    release=service_catalog_cache.check()
    if release["state"]!="available":
        return {"catalog_state":release["state"],"services":{}}
    result=relay({"op":"service_catalog","actor":username,"kind":body.kind,
                  "manifest":release["manifest"],"signature":release["signature"]})
    return {"catalog_state":"reviewed",**result}


@router.post("/updates/service/challenge")
def service_update_challenge(request: Request, body: ServiceReview):
    return relay({"op":"service_update_challenge","actor":actor(request,mutate=True),"kind":body.kind})


@router.post("/updates/service/execute",status_code=202)
def service_update_execute(request: Request, body: ServiceExecution):
    if not body.out_of_band:raise HTTPException(400,"Confirm independent recovery access")
    return relay({"op":"service_update_execute","actor":actor(request,mutate=True),**body.model_dump()})


@router.post("/updates/frontend/challenge")
def frontend_update_challenge(request: Request, body: EmptyAdminRequest):
    return relay({"op":"frontend_update_challenge","actor":actor(request,mutate=True)})


@router.post("/updates/frontend/execute",status_code=202)
def frontend_update_execute(request: Request, body: FrontendUpdateExecution):
    if not body.out_of_band:
        raise HTTPException(400,"Confirm independent recovery access")
    return relay({"op":"frontend_update_execute","actor":actor(request,mutate=True),**body.model_dump()})

def product_candidate():
    bundle=release_cache.approved_bundle()
    if not bundle:
        raise HTTPException(409,"No fresh verified newer release available")
    return bundle["sha256"]


def product_bundle(bundle):
    if not bundle:return {"candidate":None,"manifest":None,"signature":None}
    raw=bundle["raw"];signature=bundle["signature"]
    if not isinstance(raw,bytes) or not 1<=len(raw)<=4096 or not isinstance(signature,bytes) or len(signature)!=64:
        raise HTTPException(409,"Release exceeds reviewed worker format")
    return {"candidate":bundle["sha256"],"manifest":base64.b64encode(raw).decode(),
            "signature":base64.b64encode(signature).decode()}



@router.get("/product-release/install/status")
def product_install_status(request: Request):
    operator=actor(request,sensitive=True)
    bundle=release_cache.approved_bundle()
    return relay({"op":"product_update_status","actor":operator,**product_bundle(bundle)})


@router.post("/product-release/install/challenge")
def product_install_challenge(request: Request, body: EmptyAdminRequest):
    operator=actor(request,mutate=True)
    bundle=release_cache.approved_bundle()
    if not bundle:raise HTTPException(409,"No fresh verified newer release available")
    return relay({"op":"product_update_challenge","actor":operator,**product_bundle(bundle)})


@router.post("/product-release/install/execute",status_code=202)
def product_install_execute(request: Request, body: FrontendUpdateExecution):
    operator=actor(request,mutate=True)
    if not body.out_of_band:
        raise HTTPException(400,"Confirm independent recovery access")
    return relay({"op":"product_update_execute","actor":operator,"candidate":product_candidate(),**body.model_dump()})


class OSUpgradeExecution(FrontendUpdateExecution):
    pass

@router.get("/updates/os/status")
def os_upgrade_status(request: Request):
    return relay({"op":"os_upgrade_status","actor":actor(request,sensitive=True)})


@router.post("/updates/os/challenge")
def os_upgrade_challenge(request: Request, body: EmptyAdminRequest):
    return relay({"op":"os_upgrade_challenge","actor":actor(request,mutate=True)})


@router.post("/updates/os/execute",status_code=202)
def os_upgrade_execute(request: Request, body: OSUpgradeExecution):
    if not body.out_of_band:
        raise HTTPException(400,"Confirm independent console and snapshot recovery")
    return relay({"op":"os_upgrade_execute","actor":actor(request,mutate=True),**body.model_dump()})



class PolicyUpdateSelection(BaseModel):
    model_config=ConfigDict(extra="forbid")
    kind: Literal["routine","kernel"]
    action: Literal["prepare","apply"]

class PolicyUpdateExecution(PolicyUpdateSelection):
    nonce: str=Field(pattern=r"^[a-f0-9]{64}$")
    confirmation: Literal["REVIEW","UPDATE"]
    out_of_band: StrictBool

@router.get("/updates/policy/status")
def policy_update_status(request: Request):
    return relay({"op":"policy_update_status","actor":actor(request,sensitive=True)})

@router.post("/updates/policy/challenge")
def policy_update_challenge(request: Request, body: PolicyUpdateSelection):
    return relay({"op":"policy_update_challenge","actor":actor(request,mutate=True),**body.model_dump()})

@router.post("/updates/policy/execute",status_code=202)
def policy_update_execute(request: Request, body: PolicyUpdateExecution):
    if (body.action=="apply" and (body.confirmation!="UPDATE" or not body.out_of_band)) or (body.action=="prepare" and (body.confirmation!="REVIEW" or body.out_of_band)):
        raise HTTPException(400,"Review update scope and recovery confirmation")
    return relay({"op":"policy_update_execute","actor":actor(request,mutate=True),**body.model_dump()})

class ShutdownExecution(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nonce: str = Field(pattern=r"^[a-f0-9]{64}$")
    confirmation: Literal["SHUTDOWN"]
    out_of_band: StrictBool


@router.get("/power/status")
def power_status(request: Request):
    return relay({"op":"shutdown_status","actor":actor(request,sensitive=True)})


@router.post("/power/challenge")
def power_challenge(request: Request, body: EmptyAdminRequest):
    return relay({"op":"shutdown_challenge","actor":actor(request,mutate=True)})


@router.post("/power/shutdown",status_code=202)
def power_shutdown(request: Request, body: ShutdownExecution):
    if not body.out_of_band:
        raise HTTPException(400,"Confirm independent power-on access")
    return relay({"op":"shutdown_execute","actor":actor(request,mutate=True),**body.model_dump()})


class TimezonePreview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    timezone: str = Field(max_length=96, pattern=r"^[A-Za-z0-9][A-Za-z0-9_+\-]*(?:/[A-Za-z0-9][A-Za-z0-9_+\-]*){0,3}$")


class TimezoneExecution(TimezonePreview):
    nonce: str = Field(pattern=r"^[a-f0-9]{64}$")
    confirmation: Literal["CHANGE"]


@router.get("/information/timezones")
def timezones(request: Request):
    return relay({"op":"timezone_status","actor":actor(request,sensitive=True)})


@router.post("/information/timezone/challenge")
def timezone_challenge(request: Request, body: TimezonePreview):
    return relay({"op":"timezone_challenge","actor":actor(request,mutate=True),**body.model_dump()})


@router.post("/information/timezone/execute",status_code=202)
def timezone_execute(request: Request, body: TimezoneExecution):
    return relay({"op":"timezone_execute","actor":actor(request,mutate=True),**body.model_dump()})


@router.get("/information")
def information(request: Request):
    return relay({"op":"information","actor":actor(request,sensitive=True)})


@router.get("/network/status")
def network_status(request: Request):
    return relay({"op":"network_status","actor":actor(request,sensitive=True)})


@router.post("/network/preview")
def network_preview(request: Request, body: NetworkPreview):
    username=actor(request,mutate=True)
    result=relay({"op":"network_preview","actor":username,
                  "fields":body.model_dump(exclude_none=True)})
    # A direct target must have been enrolled in BOTH the root helper and
    # the existing exact management origin policy, not inferred from headers.
    origins=management_origins(os.environ.get("XCACHE_OPS_ORIGIN",""),os.environ.get("XCACHE_OPS_ORIGINS",""))
    if result.get("web_apply") and result.get("web_origin") not in {entry.value for entry in origins if entry.secure}:
        result={**result,"web_apply":False,"web_origin":None,
                "apply_reason":"Direct HTTPS management origin is not enrolled; no network changes available."}
        result.pop("nonce",None)
    return result


@router.post("/network/execute",status_code=202)
def network_execute(request: Request, body: NetworkExecution):
    return relay({"op":"network_execute","actor":actor(request,mutate=True),**body.model_dump()})


@router.post("/network/trial")
def network_trial(request: Request, body: EmptyAdminRequest):
    username,policy=authorize(request,mutate=True)
    return relay({"op":"network_trial","actor":username,"origin":policy.value})


@router.post("/network/confirm")
def network_confirm(request: Request, body: NetworkConfirmation):
    username,policy=authorize(request,mutate=True)
    return relay({"op":"network_confirm","actor":username,"origin":policy.value,**body.model_dump()})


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
