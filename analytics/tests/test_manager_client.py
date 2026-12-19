import unittest
from unittest.mock import AsyncMock

import httpx

from backend.manager_client import ManagerClient, ManagerSettings


class ManagerSettingsTests(unittest.TestCase):
    def test_disabled_by_default_is_not_configured(self):
        settings = ManagerSettings(False, "", "", "", "")
        self.assertIn("disabled", settings.validation_error())

    def test_requires_https_by_default(self):
        settings = ManagerSettings(True, "http://manager.local", "svc", "password", "")
        self.assertIn("HTTPS is required", settings.validation_error())

    def test_rejects_embedded_url_credentials(self):
        settings = ManagerSettings(True, "https://user:pass@manager.local", "svc", "password", "")
        self.assertIn("without embedded credentials", settings.validation_error())

    def test_allows_https_with_dedicated_credentials(self):
        settings = ManagerSettings(True, "https://manager.local", "svc", "password", "")
        self.assertIsNone(settings.validation_error())


class ManagerClientTests(unittest.IsolatedAsyncioTestCase):
    async def test_login_requires_non_owner_account_session(self):
        calls = []

        def handler(request):
            calls.append((request.method, request.url.path))
            if request.url.path == "/api/auth/status":
                return httpx.Response(200, json={
                    "authenticationEnabled": True,
                    "isAuthenticated": True,
                    "accountId": "service-account",
                    "isMainAdmin": False,
                    "sessionType": "User",
                })
            return httpx.Response(500)

        client = ManagerClient(
            ManagerSettings(True, "https://manager.local", "svc", "password", ""),
            transport=httpx.MockTransport(handler),
        )
        try:
            result = await client.status()
            self.assertTrue(result["connected"])
            self.assertEqual(calls, [("GET", "/api/auth/status")])
        finally:
            await client.close()

    async def test_refuses_owner_session(self):
        def handler(request):
            return httpx.Response(200, json={
                "authenticationEnabled": True,
                "isAuthenticated": True,
                "accountId": "owner",
                "isMainAdmin": True,
                "sessionType": "Admin",
            })

        client = ManagerClient(
            ManagerSettings(True, "https://manager.local", "svc", "password", ""),
            transport=httpx.MockTransport(handler),
        )
        try:
            result = await client.status()
            self.assertFalse(result["connected"])
            self.assertIn("owner", result["message"])
        finally:
            await client.close()

    async def test_refuses_anonymous_or_shared_session(self):
        def handler(request):
            return httpx.Response(200, json={
                "authenticationEnabled": False,
                "isAuthenticated": True,
                "accountId": None,
                "isMainAdmin": False,
                "sessionType": "Admin",
            })

        client = ManagerClient(
            ManagerSettings(True, "https://manager.local", "svc", "password", ""),
            transport=httpx.MockTransport(handler),
        )
        try:
            result = await client.status()
            self.assertFalse(result["connected"])
            self.assertIn("disabled", result["message"])
        finally:
            await client.close()

    async def test_logs_in_and_rejects_owner_identity(self):
        calls = []
        status_count = 0

        def handler(request):
            nonlocal status_count
            calls.append((request.method, request.url.path))
            if request.url.path == "/api/auth/status":
                status_count += 1
                if status_count == 1:
                    return httpx.Response(200, headers={
                        "set-cookie": "LancacheManager.Antiforgery=anti-token; Path=/; Secure; SameSite=Lax"
                    }, json={
                        "authenticationEnabled": True,
                        "isAuthenticated": False,
                        "accountId": None,
                        "isMainAdmin": False,
                    })
                return httpx.Response(200, json={
                    "authenticationEnabled": True,
                    "isAuthenticated": True,
                    "accountId": "service-account",
                    "isMainAdmin": False,
                    "sessionType": "User",
                })
            if request.url.path == "/api/auth/login":
                self.assertEqual(request.headers.get("x-antiforgery-token"), "anti-token")
                return httpx.Response(200, headers={
                    "set-cookie": "LancacheManager.Session=test-session; Path=/; HttpOnly; Secure; SameSite=Lax"
                }, json={"success": True})
            return httpx.Response(404)

        client = ManagerClient(
            ManagerSettings(True, "https://manager.local", "svc", "password", ""),
            transport=httpx.MockTransport(handler),
        )
        try:
            result = await client.status()
            self.assertTrue(result["connected"])
            self.assertEqual(calls, [
                ("GET", "/api/auth/status"),
                ("POST", "/api/auth/login"),
                ("GET", "/api/auth/status"),
            ])
        finally:
            await client.close()

    async def test_summary_uses_only_read_only_get_routes(self):
        requests = []

        def handler(request):
            requests.append((request.method, request.url.path))
            if request.url.path == "/api/auth/status":
                return httpx.Response(200, json={
                    "authenticationEnabled": True,
                    "isAuthenticated": True,
                    "accountId": "service-account",
                    "isMainAdmin": False,
                    "sessionType": "User",
                })
            return httpx.Response(200, json={"ok": True})

        client = ManagerClient(
            ManagerSettings(True, "https://manager.local", "svc", "password", ""),
            transport=httpx.MockTransport(handler),
        )
        try:
            result = await client.summary()
            self.assertTrue(result["connected"])
            self.assertEqual(len(result["resources"]), 5)
            self.assertTrue(all(v["available"] for v in result["resources"].values()))
            self.assertTrue(all(method == "GET" for method, _ in requests))
            self.assertNotIn("/api/games", [path for _, path in requests])
        finally:
            await client.close()


if __name__ == "__main__":
    unittest.main()
