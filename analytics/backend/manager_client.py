"""Read-only, server-side integration with an existing LANCache Manager instance.

The browser never receives manager credentials or session cookies. The integration uses a
non-owner account and refuses anonymous/shared sessions and the installation owner account.
"""
from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

import httpx

LOG = logging.getLogger("analytics.manager")


@dataclass(frozen=True)
class ManagerSettings:
    enabled: bool
    base_url: str
    username: str
    password: str
    api_key: str
    allow_insecure_http: bool = False

    @classmethod
    def from_env(cls) -> "ManagerSettings":
        return cls(
            enabled=os.getenv("MANAGER_CONTROL_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"},
            base_url=os.getenv("MANAGER_BASE_URL", "").strip().rstrip("/"),
            username=os.getenv("MANAGER_USERNAME", ""),
            password=os.getenv("MANAGER_PASSWORD", ""),
            api_key=os.getenv("MANAGER_API_KEY", ""),
            allow_insecure_http=os.getenv("MANAGER_ALLOW_INSECURE_HTTP", "false").strip().lower() in {"1", "true", "yes", "on"},
        )

    def validation_error(self) -> str | None:
        if not self.enabled:
            return "Control-plane integration is disabled."
        if not self.base_url or not self.username or not self.password:
            return "Manager URL and dedicated service-account credentials are not configured."
        parsed = urlsplit(self.base_url)
        if parsed.scheme not in {"https", "http"} or not parsed.hostname or parsed.username or parsed.password:
            return "Manager URL must be an absolute HTTP(S) URL without embedded credentials."
        if parsed.query or parsed.fragment:
            return "Manager URL must not contain a query string or fragment."
        if parsed.scheme == "http" and not self.allow_insecure_http:
            return "HTTPS is required. Plain HTTP needs explicit MANAGER_ALLOW_INSECURE_HTTP=true on a trusted private network."
        return None


def _safe_payload(value):
    """Remove filesystem paths and credential-like fields from manager responses."""
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            normalized = str(key).replace("_", "").replace("-", "").lower()
            if any(part in normalized for part in ("password", "secret", "token", "apikey", "credential", "privatekey", "filepath", "rootpath")):
                continue
            cleaned[key] = _safe_payload(item)
        return cleaned
    if isinstance(value, list):
        return [_safe_payload(item) for item in value[:200]]
    return value


class ManagerClient:
    """Small async client. It only issues GET requests after establishing an account session."""

    def __init__(self, settings: ManagerSettings | None = None, transport=None):
        self.settings = settings or ManagerSettings.from_env()
        self._transport = transport
        self._client: httpx.AsyncClient | None = None
        self._session_lock = asyncio.Lock()

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self.settings.base_url,
                timeout=httpx.Timeout(8.0, connect=3.0),
                follow_redirects=False,
                trust_env=False,
                transport=self._transport,
                headers={"Accept": "application/json", "User-Agent": "XCache-Control-Plane/1.0"},
            )
        return self._client

    async def close(self):
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    @staticmethod
    def _is_dedicated_account_session(data: dict) -> bool:
        return (
            data.get("isAuthenticated") is True
            and bool(data.get("accountId"))
            and data.get("isMainAdmin") is False
            and str(data.get("sessionType", "")).lower() in {"user", "admin"}
        )

    async def _status_response(self) -> dict | None:
        try:
            response = await self._http().get("/api/auth/status")
            if response.status_code != 200:
                return None
            data = response.json()
            return data if isinstance(data, dict) else None
        except (httpx.HTTPError, ValueError):
            return None

    async def _ensure_session(self) -> tuple[bool, str]:
        error = self.settings.validation_error()
        if error:
            return False, error
        async with self._session_lock:
            status = await self._status_response()
            if status and status.get("authenticationEnabled") is not True:
                return False, "Manager sign-in is disabled; a dedicated account session cannot be established safely."
            if status and self._is_dedicated_account_session(status):
                return True, "Connected with a non-owner account session."
            if status and status.get("isAuthenticated") and status.get("isMainAdmin") is True:
                return False, "The configured session belongs to the installation owner; use a dedicated non-owner account."
            try:
                antiforgery = self._http().cookies.get("LancacheManager.Antiforgery")
                if not antiforgery:
                    return False, "Manager did not issue the antiforgery token required for secure sign-in."
                response = await self._http().post(
                    "/api/auth/login",
                    headers={"X-Antiforgery-Token": unquote(antiforgery)},
                    json={
                        "username": self.settings.username,
                        "password": self.settings.password,
                        "apiKey": self.settings.api_key or None,
                    },
                )
            except httpx.HTTPError:
                return False, "LANCache Manager is unreachable."
            if response.status_code != 200:
                return False, "Service-account sign-in failed; check the dedicated account and whether an installation API key is required."
            verified = await self._status_response()
            if not verified or not self._is_dedicated_account_session(verified):
                return False, "Manager did not establish a verifiable non-owner account session."
            return True, "Connected with a non-owner account session."

    async def status(self) -> dict:
        error = self.settings.validation_error()
        if error:
            return {"configured": False, "connected": False, "mode": "read-only", "message": error}
        ok, message = await self._ensure_session()
        return {"configured": True, "connected": ok, "mode": "read-only", "message": message}

    async def _get_json(self, path: str):
        response = await self._http().get(path)
        if response.status_code == 401:
            raise PermissionError("Manager session expired or is not authorized.")
        if response.status_code == 403:
            raise PermissionError("The dedicated account is not permitted to read this resource.")
        if response.status_code == 404:
            raise LookupError("This read-only endpoint is not available in the connected Manager version.")
        response.raise_for_status()
        return response.json()

    async def _resource(self, path: str) -> dict:
        try:
            value = await self._get_json(path)
            return {"available": True, "data": _safe_payload(value)}
        except PermissionError as exc:
            return {"available": False, "error": str(exc)}
        except LookupError as exc:
            return {"available": False, "error": str(exc)}
        except (httpx.HTTPError, ValueError):
            return {"available": False, "error": "Manager resource is temporarily unavailable."}

    async def summary(self) -> dict:
        ok, message = await self._ensure_session()
        if not ok:
            return {
                "connected": False,
                "mode": "read-only",
                "message": message,
                "resources": {
                    "cache": {"available": False, "error": "Manager connection unavailable."},
                    "persistent_prefill": {"available": False, "error": "Manager connection unavailable."},
                    "scheduled_prefill": {"available": False, "error": "Manager connection unavailable."},
                    "operations_waiting": {"available": False, "error": "Manager connection unavailable."},
                    "operations_runs": {"available": False, "error": "Manager connection unavailable."},
                },
            }
        paths = {
            "cache": "/api/cache",
            "persistent_prefill": "/api/system/prefill/persistent/list",
            "scheduled_prefill": "/api/system/schedules/scheduledPrefill/config",
            "operations_waiting": "/api/operations/waiting",
            "operations_runs": "/api/operations/runs",
        }
        values = await asyncio.gather(*(self._resource(path) for path in paths.values()))
        return {
            "connected": True,
            "mode": "read-only",
            "message": message,
            "resources": dict(zip(paths.keys(), values)),
        }
