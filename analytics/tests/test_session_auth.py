"""Session gateway unit and loopback HTTP contract; Docker smoke checks nginx routing."""
from pathlib import Path
import base64
import http.client
import importlib.util
import json
import sys
import threading
import unittest

spec = importlib.util.spec_from_file_location("session_auth", Path(__file__).parents[1] / "frontend/session_auth.py")
auth = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = auth
spec.loader.exec_module(auth)

USER = "admin"
PASSWORD = "fixture-only-secret-1234"
HOST = "127.0.0.1:18088"
ORIGIN = "http://" + HOST
HTTPS_HOST = "192.168.200.166:8443"
HTTPS_ORIGIN = "https://" + HTTPS_HOST


class AuthTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.gate = auth.Gateway(lambda u, p: (u, p) == (USER, PASSWORD), lambda: self.now)
        self.server = auth.Server(("127.0.0.1", 0), auth.Handler)
        self.server.gateway = self.gate
        self.worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.worker.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.worker.join()

    def request(self, method, path, *, host=HOST, origin=None, body=None, cookie=None, headers=None):
        h = {"Host": host, "X-XCache-Client": "fixture",
             "X-XCache-Request-Method": method, **(headers or {})}
        if origin is not None:
            h["Origin"] = origin
        if cookie:
            h["Cookie"] = cookie
        if body is not None:
            h["Content-Type"] = "application/json"
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        conn.request(method, path, json.dumps(body) if body is not None else None, h)
        r = conn.getresponse()
        result = r.status, dict(r.getheaders()), r.read()
        conn.close()
        return result

    def login(self, host=HOST, origin=ORIGIN, password=PASSWORD):
        return self.request("POST", "/login", host=host, origin=origin,
                            body={"username": USER, "password": password})

    def test_cookie_and_logout(self):
        code, headers, _ = self.login()
        self.assertEqual(code, 204)
        cookie = headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        self.assertIn("Path=/", cookie)
        self.assertNotIn("Domain=", cookie)
        self.assertNotIn("Secure", cookie)  # loopback-only HTTP
        token = cookie.split(";", 1)[0]
        code, h, _ = self.request("GET", "/check", cookie=token)
        self.assertEqual(code, 204)
        self.assertEqual(h["X-XCache-Operator"], USER)
        self.assertEqual(self.request("POST", "/logout", origin="https://evil.example", cookie=token)[0], 403)
        self.assertEqual(self.request("GET", "/check", cookie=token)[0], 204)
        code, h, _ = self.request("POST", "/logout", origin=ORIGIN, cookie=token)
        self.assertEqual(code, 204)
        self.assertIn("Max-Age=0", h["Set-Cookie"])
        self.assertEqual(self.request("GET", "/check", cookie=token)[0], 401)

    def test_origin_https_and_session_binding(self):
        for origin in (None, "null", "https://evil.example", ORIGIN + "/", "http://" + HTTPS_HOST):
            self.assertEqual(self.login(host=HTTPS_HOST, origin=origin)[0], 403)
        code, h, _ = self.login(host=HTTPS_HOST, origin=HTTPS_ORIGIN)
        self.assertEqual(code, 204)
        self.assertIn("; Secure", h["Set-Cookie"])
        token = h["Set-Cookie"].split(";", 1)[0]
        self.assertEqual(self.request("GET", "/check", host=HTTPS_HOST, cookie=token)[0], 204)
        self.assertEqual(self.request("GET", "/check", host=HOST, cookie=token)[0], 401)
        for headers, origin in (({"Sec-Fetch-Site":"same-site"}, None),
                                ({"X-XCache-Request-Method":"POST"}, None),
                                ({"X-XCache-Upgrade":"websocket"}, None),
                                ({"X-XCache-Upgrade":"websocket"}, "https://evil.example")):
            self.assertEqual(self.request("GET", "/check", host=HTTPS_HOST, cookie=token, origin=origin,headers=headers)[0], 401)
        self.assertEqual(self.request("GET", "/check", host=HTTPS_HOST, cookie=token,
                                      origin=HTTPS_ORIGIN, headers={"X-XCache-Upgrade":"websocket"})[0], 204)

    def test_cli_and_browser_forgery(self):
        self.assertEqual(self.request("GET", "/check", headers={"X-XCache-Operator":"admin","X-XCache-Relay":"1"*64})[0],401)
        pair = "Basic " + base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode()
        code, h, _ = self.request("GET", "/check", headers={"Authorization":pair})
        self.assertEqual(code,204)
        self.assertEqual(h["X-XCache-Operator"],USER)
        code, h, _ = self.request("GET", "/check", headers={"Authorization":pair,"Sec-Fetch-Site":"none"})
        self.assertEqual(code,401)
        self.assertNotIn("WWW-Authenticate",h)
        self.assertEqual(self.request("GET", "/check", headers={"Authorization":pair}, origin="https://other.invalid")[0],401)

    def test_expiry_restart_and_rate_limit(self):
        _, h, _ = self.login()
        token = h["Set-Cookie"].split(";", 1)[0]
        self.now += auth.SESSION_IDLE
        self.assertEqual(self.request("GET", "/check", cookie=token)[0],401)
        _, h, _ = self.login()
        token = h["Set-Cookie"].split(";", 1)[0]
        self.server.gateway = auth.Gateway(lambda u,p: (u,p)==(USER,PASSWORD),lambda:self.now)
        self.assertEqual(self.request("GET", "/check", cookie=token)[0],401,"frontend restart revokes all sessions")
        for _ in range(auth.MAX_FAILURES):
            code,h,_=self.login(password="incorrect")
            self.assertEqual(code,401)
            self.assertNotIn("WWW-Authenticate",h)
        self.assertEqual(self.login()[0],429)
        self.now += auth.FAIL_WINDOW
        self.assertEqual(self.login()[0],204)

    def test_invalid_input_and_origin_parsing(self):
        for body in ({"username":USER}, {"username":USER,"password":PASSWORD,"extra":1}, [], "bad"):
            self.assertEqual(self.request("POST","/login",origin=ORIGIN,body=body)[0],400)
        for host, origin in (("x.example", "https://x.example@evil.example"),
                             ("x.example", "https://x.example.evil.example"),
                             ("x.example", "https://x.example?x=y"),
                             ("x.example", "https://x.example#hash"),
                             ("x.example", "http://x.example"),
                             ("bad/path","https://bad/path")):
            self.assertIsNone(auth.matching_origin(origin,host))
        self.assertEqual(auth.matching_origin("https://x.example","x.example:443"),("https","x.example",443))

    def test_initial_setup_never_grants_dashboard_or_cli_session(self):
        self.gate.setup_required = True
        self.gate.verifier=lambda u,p:(u,p)==("admin","xcache")
        code,headers,_=self.login(password="xcache")
        self.assertEqual(code,423)
        self.assertNotIn("Set-Cookie",headers)
        pair="Basic "+base64.b64encode(b"admin:xcache").decode()
        for request_headers in ({"Authorization":pair},
                                {"Authorization":pair,"X-XCache-Upgrade":"websocket"},
                                {"Authorization":pair,"X-XCache-Operator":"admin","X-XCache-Relay":"1"*64}):
            self.assertEqual(self.request("GET","/check",headers=request_headers)[0],401)
        self.assertEqual(json.loads(self.request("GET","/setup-state")[2]),{"required":True})
        with self.assertRaises(RuntimeError):
            self.gate.issue("admin",auth.matching_origin(ORIGIN,HOST))
        self.assertEqual(self.login(host=HTTPS_HOST,origin=HTTPS_ORIGIN,password="xcache")[0],423)


if __name__ == "__main__":
    unittest.main()
