"""Small loopback-only session gateway. All credential checks use the active htpasswd."""
from collections import OrderedDict, deque
from dataclasses import dataclass
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import base64
import binascii
import ipaddress
import json
import os
import re
import secrets
import subprocess
import threading
import time
from urllib.parse import urlsplit

HTPASSWD = "/etc/nginx/dashboard.htpasswd"
COOKIE = "xcache_session"
SESSION_LIFETIME = 8 * 60 * 60
SESSION_IDLE = 30 * 60
MAX_SESSIONS = 128
FAIL_WINDOW = 60
MAX_FAILURES = 8
MAX_CLIENTS = 1024
MAX_BODY = 4096
USER_RE = re.compile(r"[A-Za-z0-9_.-]{1,128}\Z")
TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{43}\Z")
AUTHORITY = re.compile(r"(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:]+\])(?::[0-9]{1,5})?\Z")


def endpoint(host: str, scheme: str) -> tuple[str, str, int] | None:
    if scheme not in ("http", "https") or not AUTHORITY.fullmatch(host or ""):
        return None
    try:
        p = urlsplit(f"{scheme}://{host}")
        if not p.hostname or p.username or p.password or p.path or p.query or p.fragment:
            return None
        port = p.port if p.port is not None else (443 if scheme == "https" else 80)
        if port < 1:
            return None
        name = p.hostname.lower()
        if ":" in name:
            name = str(ipaddress.IPv6Address(name))
        return scheme, name, port
    except ValueError:
        return None


def loopback(name: str) -> bool:
    if name == "localhost":
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


def matching_origin(origin: str, host: str, *, secure_required: bool = True):
    try:
        p = urlsplit(origin)
    except ValueError:
        return None
    if not origin or origin != f"{p.scheme}://{p.netloc}" or p.path or p.query or p.fragment or p.username or p.password:
        return None
    actual = endpoint(p.netloc, p.scheme)
    expected = endpoint(host, p.scheme)
    if actual is None or actual != expected:
        return None
    if secure_required and actual[0] != "https" and not loopback(actual[1]):
        return None
    return actual


def active_user():
    with open(HTPASSWD, "r", encoding="ascii") as f:
        line = f.readline(1024)
        user, sep, _ = line.partition(":")
        if not sep or not USER_RE.fullmatch(user) or f.readline(1):
            raise RuntimeError("Invalid dashboard password file")
        return user


def credential_well_formed(user, password):
    if not isinstance(user, str) or not USER_RE.fullmatch(user):
        return False
    if not isinstance(password, str) or any(c in password for c in ("\r", "\n", "\x00")):
        return False
    try:
        return 0 < len(password.encode("utf-8")) <= 72
    except UnicodeEncodeError:
        return False


def verify_htpasswd(user, password):
    # The configured user is always verified, even if the submitted user differs.
    configured = active_user()
    try:
        result = subprocess.run(
            ["htpasswd", "-iv", HTPASSWD, configured],
            input=password.encode("utf-8") + b"\n",
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5,
            check=False,
        )
        return result.returncode == 0 and secrets.compare_digest(user, configured)
    except (OSError, subprocess.TimeoutExpired):
        return False


@dataclass
class Session:
    user: str
    authority: tuple
    created: float
    seen: float


class Gateway:
    def __init__(self, verifier=verify_htpasswd, clock=time.monotonic, setup_required=False):
        self.verifier, self.clock = verifier, clock
        self.setup_required = setup_required
        self.lock = threading.RLock()
        self.verify_slots = threading.BoundedSemaphore(4)
        self.sessions = OrderedDict()
        self.failures = OrderedDict()

    def verify(self, client, user, password):
        """Return (valid, limited). Bound failed attempts, memory and bcrypt concurrency."""
        if self.setup_required:
            return False, False
        now = self.clock()
        with self.lock:
            failures = self.failures.get(client)
            if failures:
                while failures and now - failures[0] >= FAIL_WINDOW:
                    failures.popleft()
                if len(failures) >= MAX_FAILURES:
                    return False, True
        if not credential_well_formed(user, password):
            valid = False
        elif not self.verify_slots.acquire(blocking=False):
            return False, True
        else:
            try:
                valid = self.verifier(user, password)
            except Exception:
                valid = False  # fail closed, never print credential data
            finally:
                self.verify_slots.release()
        with self.lock:
            if valid:
                self.failures.pop(client, None)
            else:
                failures = self.failures.setdefault(client, deque(maxlen=MAX_FAILURES))
                failures.append(now)
                self.failures.move_to_end(client)
                while len(self.failures) > MAX_CLIENTS:
                    self.failures.popitem(last=False)
        return bool(valid), False

    def _prune(self, now):
        for token, session in list(self.sessions.items()):
            if now - session.created >= SESSION_LIFETIME or now - session.seen >= SESSION_IDLE:
                del self.sessions[token]

    def issue(self, user, authority):
        if self.setup_required:
            raise RuntimeError("Initial setup cannot issue a dashboard session")
        now = self.clock()
        with self.lock:
            self._prune(now)
            token = secrets.token_urlsafe(32)
            self.sessions[token] = Session(user, authority, now, now)
            while len(self.sessions) > MAX_SESSIONS:
                self.sessions.popitem(last=False)
            return token

    def lookup(self, token, host, origin="", *, unsafe=False, websocket=False, fetch_site=""):
        if self.setup_required or not TOKEN_RE.fullmatch(token or "") or fetch_site not in ("", "same-origin", "none"):
            return None
        now = self.clock()
        with self.lock:
            self._prune(now)
            session = self.sessions.get(token)
            if session is None or endpoint(host, session.authority[0]) != session.authority:
                return None
            if (unsafe or websocket) and not origin:
                return None
            if origin and matching_origin(origin, host) != session.authority:
                return None
            session.seen = now
            self.sessions.move_to_end(token)
            return session.user

    def revoke(self, token, host, authority):
        with self.lock:
            session = self.sessions.get(token)
            if session and session.authority == authority and endpoint(host, authority[0]) == authority:
                self.sessions.pop(token, None)


def cookie_token(raw):
    try:
        jar = cookies.SimpleCookie()
        jar.load(raw or "")
        value = jar[COOKIE].value if COOKIE in jar else ""
        return value if TOKEN_RE.fullmatch(value) else ""
    except cookies.CookieError:
        return ""


def session_cookie(token, authority, *, clear=False):
    secure = "; Secure" if authority[0] == "https" else ""
    age = 0 if clear else SESSION_LIFETIME
    return f"{COOKIE}={token}; Path=/; Max-Age={age}; HttpOnly; SameSite=Strict{secure}"


def basic_pair(header):
    try:
        scheme, encoded = header.split(" ", 1)
        if scheme.lower() != "basic" or len(encoded) > 1024:
            return None
        raw = base64.b64decode(encoded, validate=True).decode("utf-8")
        user, sep, password = raw.partition(":")
        return (user, password) if sep else None
    except (ValueError, UnicodeError, binascii.Error):
        return None


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "XCache"
    sys_version = ""

    def log_message(self, *_):
        # Even malformed requests must not put secrets into logs.
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(8)

    def send(self, code, payload=None, headers=()):
        body = b"" if payload is None else json.dumps(payload, separators=(",", ":")).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        if body:
            self.send_header("Content-Type", "application/json")
        for key, value in headers:
            self.send_header(key, value)
        self.end_headers()
        if body:
            self.wfile.write(body)
        self.close_connection = True

    def fields(self):
        return (self.headers.get("Host", ""), self.headers.get("Origin", ""),
                self.headers.get("X-XCache-Client", "unknown"),
                cookie_token(self.headers.get("Cookie", "")))

    @property
    def gate(self):
        return self.server.gateway

    def do_GET(self):
        if self.path == "/health":
            self.send(200)
        elif self.path == "/setup-state":
            self.send(200, {"required": self.gate.setup_required})
        elif self.path == "/check":
            if self.gate.setup_required:
                self.send(401)
                return
            host, origin, client, token = self.fields()
            method = self.headers.get("X-XCache-Request-Method", "")
            websocket = self.headers.get("X-XCache-Upgrade", "").lower() == "websocket"
            fetch_site = self.headers.get("Sec-Fetch-Site", "")
            authorization = self.headers.get("Authorization", "")
            user = None
            if authorization and not fetch_site:
                # Deliberate compatibility for authenticated CLI clients. No WWW-Authenticate.
                pair = basic_pair(authorization)
                if pair and (not origin or matching_origin(origin, host, secure_required=False)):
                    valid, _ = self.gate.verify(client, *pair)
                    if valid:
                        user = pair[0]
            if not user:
                user = self.gate.lookup(token, host, origin, unsafe=method not in ("GET", "HEAD", "OPTIONS"),
                                        websocket=websocket, fetch_site=fetch_site)
            self.send(204, headers=(("X-XCache-Operator", user),)) if user else self.send(401)
        else:
            self.send(404)

    def do_POST(self):
        host, origin, client, token = self.fields()
        authority = matching_origin(origin, host)
        if not authority or self.headers.get("Sec-Fetch-Site", "") not in ("", "same-origin"):
            self.send(403, {"error": "Login requires the original HTTPS address (or local SSH tunnel)."})
            return
        if self.path == "/logout":
            self.gate.revoke(token, host, authority)
            self.send(204, headers=(("Set-Cookie", session_cookie("", authority, clear=True)),))
            return
        if self.path != "/login":
            self.send(404)
            return
        if self.gate.setup_required:
            self.send(423, {"error": "Initial setup required on the local administrator console."})
            return
        try:
            if (self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "application/json"
                or self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length", [])) != 1):
                raise ValueError
            length = int(self.headers["Content-Length"])
            if not 0 < length <= MAX_BODY:
                raise ValueError
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict) or set(body) != {"username", "password"}:
                raise ValueError
        except (ValueError, UnicodeError, TimeoutError, OSError):
            self.send(400, {"error": "Invalid login request."})
            return
        valid, limited = self.gate.verify(client, body["username"], body["password"])
        if limited:
            self.send(429, {"error": "Too many attempts. Please wait a minute."},
                      (("Retry-After", "60"),))
        elif not valid:
            self.send(401, {"error": "Incorrect username or password."})
        else:
            self.gate.revoke(token, host, authority)
            fresh = self.gate.issue(body["username"], authority)
            self.send(204, headers=(("Set-Cookie", session_cookie(fresh, authority)),))


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 32


if __name__ == "__main__":
    active_user()  # fail closed if startup password file is invalid
    server = Server(("127.0.0.1", 8090), Handler)
    flag = os.environ.get("DASHBOARD_SETUP_REQUIRED", "0")
    if flag not in ("0", "1", "2"):
        raise RuntimeError("Invalid first-install setup state")
    server.gateway = Gateway(setup_required=flag != "0")
    server.serve_forever()
