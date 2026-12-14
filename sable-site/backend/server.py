#!/usr/bin/env python3
"""SABLE CODE FULL backend — browser edition, new UI. Original Sable code.

Python 3.12 stdlib only: FastAPI is NOT available in this environment
(verified: `import fastapi` fails), so the HTTP layer is http.server with a
modular design (modules/* are framework-free and can be mounted under FastAPI
later without changes). Serves ../frontend statically on / and the API on /api.

Scope note: browser-only, no app/APK. Shizuku is out of browser scope; Android
control would need a separate companion later (the /api/android/* contract is
kept, approval-gated, and makes no web-control claim).

Run:  python3 server.py [--port 8765]   Env: SABLE_DATA_DIR, SABLE_WORKSPACE,
      SABLE_FRONTEND_DIR, OLLAMA_HOST, SABLE_SECRET (optional).
"""
import argparse, base64, collections, gzip, hashlib, json, mimetypes, os, re, sys, threading, time, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs, unquote

sys.path.insert(0, str(Path(__file__).resolve().parent))
from modules import db, security, agents, providers, memory, skills, mcp_client
from modules import terminal as terminal_mod, files as files_mod, connectors, runtime, android
from modules import permissions, hooks, checkpoints, project, extras, training, auth, intelligence, powertools, prefs, catalog, codesearch, doctor, i18n, global_api, sable_next, math_tools, agent_prompts, research_pack, github_batch1, github_batch2, github_batch3, github_batches4567, github_tools, prompt_chat, openmotion, n8n_workflows, integrations
from modules.chat import chat as chat_fn
from modules.pipeline import run_pipeline, ROLES as PIPELINE_ROLES
from modules import agent_brain, agent_intel, conversations

BASE = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("SABLE_DATA_DIR", BASE / "data"))
WORKSPACE = Path(os.environ.get("SABLE_WORKSPACE", DATA_DIR / "workspace"))
FRONTEND = Path(os.environ.get("SABLE_FRONTEND_DIR", BASE.parent / "frontend"))

_RATE={}; _RATE_LOCK=threading.Lock()
RATE_LIMIT=int(os.environ.get("SABLE_RATE_LIMIT","300"))       # req/min per user+ip
RATE_SENSITIVE=int(os.environ.get("SABLE_RATE_SENSITIVE","60")) # sensitive POST/min
MAX_BODY_BYTES=int(os.environ.get("SABLE_MAX_BODY_BYTES", str(16*1024*1024)))
CORS_ORIGINS=[o.strip() for o in os.environ.get("SABLE_CORS_ORIGINS","*").split(",") if o.strip()]
RATE_AUTH=int(os.environ.get("SABLE_RATE_AUTH","30"))  # auth POST/min per IP
def rate_ok(user, ip, sensitive, bucket=None):
    """Sliding-window limiter with bounded memory: deques per key, stale
    keys pruned, hard cap on tracked keys (no unbounded growth)."""
    now=time.time()
    if bucket == "auth":
        key, limit = ("auth", ip), RATE_AUTH
    elif bucket == "machine":
        # Platform webhooks / device polling: authenticated by signature
        # or device token, not a session; limit per IP at general rate.
        key, limit = ("machine", ip), RATE_LIMIT
    elif bucket == "anon" or str(user).startswith("g_"):
        # Unauthenticated / guest: one bucket per IP, so rotating
        # X-Sable-User or minting fresh guest identities cannot bypass
        # the limit (scrypt / proxy / storage DoS).
        key = ("anon", ip, "s" if sensitive else "g")
        limit = RATE_SENSITIVE if sensitive else RATE_LIMIT
    else:
        key=(user,ip,"s" if sensitive else "g")
        limit=RATE_SENSITIVE if sensitive else RATE_LIMIT
    with _RATE_LOCK:
        if len(_RATE)>10000:
            for k in [k for k,v in _RATE.items() if not v or now-v[-1]>=60]:
                _RATE.pop(k,None)
        hits=_RATE.setdefault(key, collections.deque())
        while hits and now-hits[0]>=60:
            hits.popleft()
        if len(hits)>=limit:
            return False
        hits.append(now); return True

def user_workspace(user):
    """Per-user isolated project workspace."""
    ws = WORKSPACE / user
    ws.mkdir(parents=True, exist_ok=True)
    return ws

def init():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    WORKSPACE.mkdir(parents=True, exist_ok=True)
    security.init_secret(DATA_DIR)
    db.init(DATA_DIR)
    # Seal legacy plaintext/v1-global-key records under per-user DEKs
    # before anything reads them. Counts only in the log, never content.
    _mig = security.migrate_at_rest()
    if _mig["sealed"] or _mig["failed"]:
        print(f"SABLE vault migration: sealed={_mig['sealed']} "
              f"failed={_mig['failed']} already={_mig['already']}", flush=True)
    def _user_chat(user, payload):
        return chat_fn(user, user_workspace(security.sanitize_user(user)), payload)
    runtime.init(WORKSPACE, _user_chat)
    connectors.init(_user_chat)


_CSP_BASE = ("default-src 'self'; script-src 'self'{hashes}; "
             "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
             "connect-src 'self'; frame-ancestors 'none'; "
             "base-uri 'none'; form-action 'self'; object-src 'none'; "
             "worker-src 'self'; manifest-src 'self'")
_INLINE_SCRIPT_RE = re.compile(rb"<script\b([^>]*)>(.*?)</script\s*>",
                               re.S | re.I)

def _csp_for_html(data):
    """CSP for a served HTML page. Single-file UIs (hermes-classic) carry
    inline <script> blocks that plain script-src 'self' silently blocks
    (dead UI). Allow exactly those blocks by sha256 hash — never
    'unsafe-inline' — so injected/foreign inline script stays blocked
    and hashes track the file automatically when it changes."""
    hashes = []
    for attrs, body in _INLINE_SCRIPT_RE.findall(data):
        if b"src=" in attrs.lower() or not body.strip():
            continue
        digest = base64.b64encode(hashlib.sha256(body).digest()).decode()
        token = f" 'sha256-{digest}'"
        if token not in hashes:
            hashes.append(token)
    return _CSP_BASE.format(hashes="".join(hashes))

_STATIC_CACHE = {}
_STATIC_LOCK = threading.Lock()
def _static_cached(target):
    """Safe static cache keyed by (path, mtime, size): changed files are
    re-read immediately; total cached bytes bounded (~16MB)."""
    st = target.stat()
    key = (str(target), st.st_mtime_ns, st.st_size)
    with _STATIC_LOCK:
        hit = _STATIC_CACHE.get(key)
        if hit:
            return hit
    data = target.read_bytes()
    etag = '"' + hashlib.sha256(data).hexdigest()[:20] + '"'
    gz = gzip.compress(data, 6) if len(data) > 1024 else None
    csp = _csp_for_html(data) if target.suffix.lower() in (".html", ".htm") else None
    if len(data) <= 4 * 1024 * 1024:
        with _STATIC_LOCK:
            if sum(len(v[0]) for v in _STATIC_CACHE.values()) > 16 * 1024 * 1024:
                _STATIC_CACHE.clear()
            _STATIC_CACHE[key] = (data, etag, gz, csp)
    return data, etag, gz, csp

_CONCURRENCY = threading.BoundedSemaphore(
    int(os.environ.get("SABLE_MAX_CONCURRENT", "96")))

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "Sable"
    sys_version = ""

    def version_string(self):
        return "Sable"

    def send_error(self, code, message=None, explain=None):
        # JSON, no stdlib HTML page, no version/explain leakage.
        try:
            self._send(code, {"ok": False, "error_code": "http_error",
                              "error": message or "request error"})
        except Exception:
            pass
    timeout = 60  # slowloris guard: idle/slow sockets die in 60s
    def log_message(self, fmt, *args):  # never log headers/bodies (keys)
        sys.stderr.write(f"{self.command} {urlparse(self.path).path}\n")

    # ---------- helpers ----------
    @property
    def session_token(self):
        authz = self.headers.get("Authorization", "")
        if authz.lower().startswith("bearer "): return authz[7:].strip()
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k in ("sable_session", "__Host-sable_session"): return v
        return ""

    @property
    def auth_uid(self):
        # Memoized per request: authenticate() is a DB lookup and was
        # running 2-3x per request (user + require-auth + route).
        if not hasattr(self, "_auth_uid"):
            self._auth_uid = auth.authenticate(self.session_token)
        return self._auth_uid

    @property
    def user(self):
        # A valid login session always wins; X-Sable-User can never spoof it.
        if self.auth_uid: return self.auth_uid
        return security.sanitize_user(self.headers.get("X-Sable-User", "default"))

    @property
    def client_ip(self):
        if os.environ.get("SABLE_TRUST_PROXY") == "1":
            xff = (self.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
            if xff: return xff[:64]
        return self.client_address[0]

    @property
    def _https(self):
        # X-Forwarded-Proto is trusted only behind a proxy / in cloud
        # (require-auth) mode; in local mode a spoofed header must not
        # force a Secure cookie the browser then refuses over http
        # (login appears to silently not stick).
        if os.environ.get("SABLE_COOKIE_SECURE") == "1":
            return True
        if self.headers.get("X-Forwarded-Proto") != "https":
            return False
        return (os.environ.get("SABLE_TRUST_PROXY") == "1"
                or os.environ.get("SABLE_REQUIRE_AUTH") == "1")

    def _cookie_name(self):
        # __Host- prefix: browser refuses it unless Secure + Path=/ +
        # no Domain — a subdomain cannot plant/overwrite our session.
        return "__Host-sable_session" if self._https else "sable_session"

    def _session_cookie(self, token, max_age=None):
        secure = "; Secure" if self._https else ""
        age = auth.SESSION_TTL if max_age is None else max_age
        return {"Set-Cookie": f"{self._cookie_name()}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={age}{secure}"}

    def _clear_cookie(self):
        secure = "; Secure" if self._https else ""
        return {"Set-Cookie": f"{self._cookie_name()}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0{secure}"}

    def _body(self, max_bytes=None):
        if self.headers.get("Transfer-Encoding"):
            self.close_connection = True
            raise ValueError("chunked request bodies are not supported; send Content-Length")
        try: length = int(self.headers.get("Content-Length") or 0)
        except ValueError: length = -1
        if length < 0: raise ValueError("invalid Content-Length")
        cap = MAX_BODY_BYTES if max_bytes is None else max_bytes
        if length > cap:
            # Drain a bounded amount so the client actually receives the
            # 413 (closing mid-send = broken pipe); absurd lengths close.
            remaining = min(length, 1024 * 1024)
            try:
                # Short drain deadline: a client that declared a huge
                # body but sends slowly must not hold the worker.
                self.connection.settimeout(2)
                while remaining > 0:
                    chunk = self.rfile.read(min(65536, remaining))
                    if not chunk: break
                    remaining -= len(chunk)
            except Exception:
                pass
            finally:
                try: self.connection.settimeout(60)
                except Exception: pass
            self.close_connection = True  # unread body must not poison keep-alive
            raise OverflowError(f"payload too large ({cap} bytes max for this route)")
        raw = self.rfile.read(length) if length else b""
        self._raw = raw
        if not raw: return {}
        ctype = (self.headers.get("Content-Type") or "").lower()
        if "multipart/form-data" in ctype:
            return {}  # parsed from _raw by the upload route
        try:
            parsed = json.loads(raw.decode())
        except Exception:
            raise ValueError("invalid JSON body")
        if not isinstance(parsed, dict):
            raise ValueError("JSON body must be an object")
        return parsed

    def _send(self, status, payload, content_type="application/json; charset=utf-8", headers=None):
        data = payload if isinstance(payload, bytes) else json.dumps(
            payload, ensure_ascii=False, separators=(",", ":")).encode()
        headers = dict(headers or {})
        # Smoothness: gzip anything sizable (UI 60KB, skills 187KB -> ~15KB);
        # never re-gzip precompressed static or binary downloads.
        if (len(data) > 1024 and "Content-Encoding" not in headers
                and content_type.split(";")[0] in (
                    "application/json", "text/html", "text/css",
                    "text/javascript", "application/javascript", "image/svg+xml",
                    "text/plain", "text/event-stream")
                and "gzip" in (self.headers.get("Accept-Encoding") or "")):
            data = gzip.compress(data, 6)
            headers["Content-Encoding"] = "gzip"
            headers["Vary"] = (headers.get("Vary", "") + ", Accept-Encoding").strip(", ")
        if getattr(self, "_t0", None):
            headers["X-Sable-Ms"] = str(round((time.perf_counter() - self._t0) * 1000, 1))
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        origin = self.headers.get("Origin") or ""
        # Cloud/multi-user mode: no wildcard CORS by default (same-origin
        # UI + explicit SABLE_CORS_ORIGINS only). Local dev keeps "*".
        wildcard = "*" in CORS_ORIGINS and os.environ.get("SABLE_REQUIRE_AUTH") != "1"
        if wildcard:
            self.send_header("Access-Control-Allow-Origin", "*")
        elif origin and origin in CORS_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            headers["Vary"] = (headers.get("Vary", "") + ", Origin").strip(", ")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Sable-User, X-Device-Id, Authorization, Accept-Language, X-Sable-Locale, X-Sable-Timezone")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
        self.send_header("X-Content-Type-Options", "nosniff")
        # Caller-supplied CSP/Cache-Control REPLACE the defaults (static
        # HTML carries script hashes + ETag revalidation). Emitting both
        # meant "no-store" won and the ETag/304 path never got used.
        self.send_header("Content-Security-Policy",
                         headers.pop("Content-Security-Policy", None)
                         or _CSP_BASE.format(hashes=""))
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("X-Permitted-Cross-Domain-Policies", "none")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-DNS-Prefetch-Control", "off")
        self.send_header("Origin-Agent-Cluster", "?1")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Permissions-Policy", "camera=(), microphone=(self), geolocation=()")
        self.send_header("X-Request-Id", getattr(self, "_rid", ""))
        if self._https:
            self.send_header("Strict-Transport-Security",
                             "max-age=31536000; includeSubDomains")
        self.send_header("Cache-Control",
                         headers.pop("Cache-Control", None) or "no-store")
        vary = []
        for v in (headers.pop("Vary", None),):
            if v:
                vary += [p.strip() for p in v.split(",") if p.strip()]
        if vary:
            self.send_header("Vary", ", ".join(dict.fromkeys(vary)))
        for k, v in headers.items(): self.send_header(k, v)
        self.end_headers()
        if not getattr(self, "_head_only", False):
            self.wfile.write(data)

    def _err(self, status, code, message):
        self._send(status, {"ok": False, "error_code": code, "error": security.redact(message)})

    def do_OPTIONS(self): self._send(204, b"")

    # ---------- routing ----------
    def do_GET(self): self._route("GET")
    def do_HEAD(self):
        self._route("GET", head=True)
    def do_POST(self): self._route("POST")
    def do_PUT(self): self._route("PUT")
    def do_DELETE(self): self._route("DELETE")

    @property
    def locale(self):
        return i18n.normalize_locale(
            self.headers.get("X-Sable-Locale")
            or i18n.parse_accept_language(self.headers.get("Accept-Language")))

    def _route(self, method, head=False):
        # BaseHTTPRequestHandler reuses this instance for every request
        # on a keep-alive connection: per-request state MUST reset here,
        # or a cached auth_uid from before login (None) / before logout
        # (the old user) sticks to later requests on the same socket —
        # login appears not to stick, logout appears not to work.
        self._head_only = head
        self._raw = b""
        if hasattr(self, "_auth_uid"):
            del self._auth_uid
        if not _CONCURRENCY.acquire(blocking=False):
            return self._err(503, "busy", "Server busy; retry in a moment.")
        try:
            return self._route_inner(method)
        finally:
            _CONCURRENCY.release()

    def _route_inner(self, method):
        self._t0 = time.perf_counter()
        self._rid = uuid.uuid4().hex[:16]
        parsed = urlparse(self.path)
        path, qs = unquote(parsed.path), {k: v[0] for k, v in parse_qs(parsed.query).items()}
        _allowed_hosts = [h.strip().lower() for h in
                          os.environ.get("SABLE_ALLOWED_HOSTS", "").split(",") if h.strip()]
        if _allowed_hosts:
            _host = (self.headers.get("Host") or "").strip().lower()
            _host = _host.rsplit(":", 1)[0] if _host.count(":") == 1 else _host
            if _host not in _allowed_hosts:
                self.close_connection = True
                return self._err(403, "host_blocked", "Host not allowed.")
        user = self.user
        try:
            seg = [x for x in path.split("/") if x]
            rest = seg[1:] if seg[:1] == ["api"] else []
            is_webhook = rest[:1] == ["webhooks"] and len(rest) == 2 and method == "POST"
            is_device = rest in (["android", "pending"], ["android", "result"])
            machine_route = is_webhook or is_device
            if method in ("POST", "PUT", "DELETE") and not machine_route:
                _origin = self.headers.get("Origin") or ""
                _host = self.headers.get("Host") or ""
                # Origin check, plus Sec-Fetch-Site (browser-set, cannot
                # be spoofed by a web page) for requests with no Origin.
                # Allowlisted CORS origins stay allowed either way.
                if _origin not in CORS_ORIGINS and (
                        (_origin and _host and urlparse(_origin).netloc != _host)
                        or (self.headers.get("Sec-Fetch-Site") or "").lower() == "cross-site"):
                    self.close_connection = True
                    return self._err(403, "csrf_blocked",
                                     "Cross-origin request blocked.")
            if not path.startswith("/api/") and not (path.startswith("/v1/") or path == "/v1"):
                if method != "GET":
                    self.close_connection = True
                    return self._err(405, "method_not_allowed",
                                     "Static files are read-only (GET).")
                return self._static(path)  # static: never read a body
            # Rate-limit and authenticate BEFORE reading the body, so an
            # unauthenticated client cannot make the server buffer/parse
            # up to 16MB per request (body-before-auth audit finding).
            sensitive = method in ("POST", "PUT", "DELETE")
            require_auth = os.environ.get("SABLE_REQUIRE_AUTH") == "1"
            if path.startswith("/api/auth/") and method == "POST" and path != "/api/auth/logout":
                # Logout is authenticated and must always work, even
                # while login attempts are rate-limited (attack case).
                bucket = "auth"
            elif machine_route:
                bucket = "machine"
            elif not self.auth_uid:
                bucket = "anon"
            else:
                bucket = None
            if not rate_ok(user, self.client_ip, sensitive, bucket=bucket):
                self.close_connection = True
                db.audit(user, "security.rate_limited", f"{method} {path} rid={self._rid}")
                return self._send(429, {"ok": False, "error_code": "rate_limited",
                                        "error": i18n.t("rate_limited", self.locale)},
                                  headers={"Retry-After": "60"})
            if require_auth and not self.auth_uid and not machine_route \
                    and rest != ["health"] and rest[:1] != ["auth"]:
                self.close_connection = True  # body unread; do not reuse socket
                if path.startswith("/v1/") or path == "/v1":
                    return self._openai(method, path, {}, user)
                return self._err(401, "login_required",
                                 "Sign in with your email to continue.")
            # Route-sized body caps for pre-auth/machine surfaces.
            if rest[:1] == ["auth"] or rest == ["approvals"]:
                cap = 16 * 1024
            elif is_webhook:
                cap = 256 * 1024
            elif rest == ["android", "result"]:
                cap = 64 * 1024
            else:
                cap = MAX_BODY_BYTES
            body = self._body(cap) if method in ("POST", "PUT") else {}
            if "approved" in body:
                # Only JSON true is approval. Truthy stand-ins (1, "false")
                # previously skipped the bound-approval check (which tests
                # `is True`) while routes accepted them as approval.
                body["approved"] = body["approved"] is True
            if is_webhook and not self.auth_uid and qs.get("user"):
                # Platform has no session: target user comes from ?user=
                # and is only trusted once the webhook signature verifies
                # against that user's connector secret (cloud mode).
                user = security.sanitize_user(qs["user"])
            if security.bound_approvals_required() \
                    and method in ("POST", "PUT", "DELETE") \
                    and body.get("approved") is True and rest != ["approvals"]:
                action = f"{method} {path}"
                if not security.consume_approval(
                        user, action, security.approval_detail(body),
                        body.get("approval_token")):
                    return self._err(
                        403, "approval_required",
                        "Server-bound approval required: POST /api/approvals "
                        f"with action={action!r} and detail=sha256 of the "
                        "canonical body without approval fields, then resend "
                        "with approved=true and the single-use approval_token.")
            if path.startswith("/v1/") or path == "/v1":
                return self._openai(method, path, body, user)
            return self._api(method, path, qs, body, user)
        except OverflowError as e:
            return self._err(413, "payload_too_large", str(e))
        except PermissionError as e:
            # Surface the stable machine code modules already prefix
            # (guest_limited / approval_required / ssrf_blocked).
            code = str(e).split(":", 1)[0].strip()
            if code not in ("guest_limited", "approval_required", "ssrf_blocked",
                            "cloud_exec_disabled"):
                code = "forbidden"
            return self._err(403, code, str(e))
        except FileNotFoundError as e:
            return self._err(404, "not_found", str(e))
        except security.PathEscape as e:
            db.audit(user, "security.path_escape_blocked", path)
            return self._err(403, "path_escape_blocked", str(e))
        except providers.ProviderError as e:
            status = 403 if e.code == "ssrf_blocked" else 400
            return self._err(status, e.code, str(e))
        except ValueError as e:
            return self._err(400, "bad_request", str(e))
        except Exception as e:
            return self._err(500, "internal", f"{type(e).__name__}: {e}")

    def _static(self, path):
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        # Dotfiles/dot-dirs (.env, .git/...) and secret-shaped names are
        # never static content, even if dropped into the frontend dir.
        if any(seg.startswith(".") and seg not in (".", "..")
               for seg in rel.split("/")) or rel.lower().endswith(
                   (".db", ".sqlite", ".sqlite3", ".key", ".pem", ".env")):
            return self._err(404, "not_found", "frontend file not found")
        try:
            target = security.safe_path(FRONTEND, rel)
        except security.PathEscape:
            return self._err(403, "path_escape_blocked", "path escapes frontend")
        if not target.is_file():
            if "." not in Path(rel).name and (FRONTEND / "index.html").is_file():
                target = FRONTEND / "index.html"  # SPA fallback
            else:
                return self._err(404, "not_found", f"frontend file not found: {rel} (frontend dir: {FRONTEND})")
        data, etag, gz, csp = _static_cached(target)
        extra = {"Content-Security-Policy": csp} if csp else {}
        if self.headers.get("If-None-Match") == etag:
            return self._send(304, b"", headers={"ETag": etag, "Cache-Control": "no-cache", **extra})
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if gz and "gzip" in (self.headers.get("Accept-Encoding") or ""):
            return self._send(200, gz, ctype,
                              {"ETag": etag, "Cache-Control": "no-cache",
                               "Content-Encoding": "gzip", "Vary": "Accept-Encoding", **extra})
        self._send(200, data, ctype, {"ETag": etag, "Cache-Control": "no-cache", **extra})

    def _api(self, method, path, qs, body, user):
        seg = [s for s in path.split("/") if s]  # ['api', ...]
        rest = seg[1:]

        if rest and rest[0] == "auth":
            return self._auth(method, rest, body)
        _machine = (rest[:1] == ["webhooks"] and len(rest) == 2) or \
            rest in (["android", "pending"], ["android", "result"])
        if os.environ.get("SABLE_REQUIRE_AUTH") == "1" and rest != ["health"] \
                and not self.auth_uid and not _machine:
            return self._err(401, "login_required", "Sign in with your email to continue.")
        # Cloud multi-user safety: free code execution (terminal, MCP stdio
        # servers, hooks) runs as the server user with no per-user sandbox,
        # so one registered account could read every user's data. In
        # require-auth (cloud) mode it stays off unless the operator
        # explicitly opts in with SABLE_ALLOW_EXEC=1 (single trusted user).
        if os.environ.get("SABLE_REQUIRE_AUTH") == "1" \
                and os.environ.get("SABLE_ALLOW_EXEC") != "1" \
                and method in ("POST", "PUT", "DELETE") and rest and (
                    rest[0] in ("terminal", "hooks", "pipeline", "team",
                                 "sable-next", "intelligence", "runtime",
                                 "subagents", "mcp", "git")):
            return self._err(403, "cloud_exec_disabled",
                             "Code execution is disabled in cloud multi-user mode "
                             "to protect every user's isolated data. The operator "
                             "can enable it with SABLE_ALLOW_EXEC=1 for a single "
                             "trusted user, or run Sable locally for full power.")
        if user.startswith("g_") and method in ("POST", "PUT", "DELETE") and not _machine:
            _guest_blocked = ("terminal", "providers", "connectors", "hooks", "permissions",
                              "android", "training", "prefs", "sable-next", "pipeline",
                              "team", "intelligence", "subagents", "webhooks", "settings",
                              "approvals")
            if rest and (rest[0] in _guest_blocked or rest[:2] in
                         (["files", "write"], ["files", "upload"], ["files", "edit"], ["git", "commit"],
                          ["git", "init"], ["git", "pr"], ["checkpoints", "rollback"], ["checkpoints", "restore"],
                          ["mcp", "servers"], ["runtime", "schedules"], ["runtime", "tasks"],
                          ["project", "init"], ["skills", "config"],
                          ["skills", "external"], ["memory", "import"],
                          ["memory", "compress"], ["catalog", "select"])
                         or rest == ["project"]):
                return self._err(403, "guest_limited",
                                 "وضع الضيف محدود: هذا الإجراء يحتاج حساباً بالإيميل. المحادثة والمهارات والأدوات المحلية متاحة لك.")
        # Device/terminal execution in multi-user (or strict) mode needs a
        # server-bound single-use approval token bound to user+action+body
        # hash; a client-claimed approved=true alone is not approval.
        # (strict bound mode already consumed/checked in _handle for every
        # approved route; this adds terminal/device in auth mode)
        if security.exec_approval_required() \
                and not security.bound_approvals_required() and method == "POST" \
                and rest in (["terminal"], ["android", "command"]) \
                and body.get("approved") is True:
            action = f"{method} {path}"
            if not security.consume_approval(
                    user, action, security.approval_detail(body),
                    body.get("approval_token")):
                return self._err(
                    403, "approval_required",
                    "Execution approval must be server-bound: POST "
                    "/api/approvals with action=" + repr(action) +
                    " and detail=sha256 of the canonical body without "
                    "approved/approval_token, then resend with "
                    "approved=true and the single-use approval_token.")
        if rest == ["health"] and method == "GET":
            if os.environ.get("SABLE_REQUIRE_AUTH") == "1" and not self.auth_uid:
                # Public liveness only: no version/python/db fingerprint.
                return self._send(200, {"ok": True, "service": "sable-code-full",
                                        "auth_required": True})
            return self._send(200, {"ok": True, "service": "sable-code-full", "edition": "browser, new UI",
                                    "version": "2.0.0", "python": sys.version.split()[0],
                                    "framework": "stdlib http.server (FastAPI unavailable)",
                                    "frontend_present": FRONTEND.exists(),
                                    "auth_required": os.environ.get("SABLE_REQUIRE_AUTH") == "1",
                                    "standards": {"openai_compatible": "/v1/chat/completions, /v1/models",
                                                  "mcp": "POST /api/mcp/rpc (JSON-RPC 2.0)"},
                                    "locales": i18n.SUPPORTED, "default_locale": i18n.DEFAULT_LOCALE,
                                    "default_timezone": i18n.DEFAULT_TZ, "storage_timezone": "UTC",
                                    "db": db.health()})
        if rest == ["i18n"] and method == "GET":
            loc = qs.get("locale") or self.locale
            tz = qs.get("timezone") or self.headers.get("X-Sable-Timezone")
            return self._send(200, i18n.locale_info(loc, tz))
        if rest == ["time"] and method == "GET":
            return self._send(200, i18n.now_in(qs.get("timezone")
                                               or self.headers.get("X-Sable-Timezone")))
        if rest == ["mcp", "rpc"] and method == "POST":
            resp = global_api.mcp_rpc(user, user_workspace(user), body, chat_fn)
            if resp is None:
                return self._send(202, b"")
            return self._send(200, resp)
        if rest == ["doctor"] and method == "GET":
            return self._send(200, doctor.run(user, user_workspace(user), FRONTEND))
        if rest == ["usage"] and method == "GET":
            return self._send(200, doctor.usage(user))
        if rest == ["code", "grep"] and method == "POST":
            return self._send(200, codesearch.grep(
                user_workspace(user), body.get("pattern", ""), body.get("path", "."),
                body.get("include", ""), bool(body.get("case_sensitive")),
                int(body.get("context") or 0), int(body.get("limit") or 100)))
        if rest == ["code", "glob"] and method == "POST":
            return self._send(200, codesearch.glob(
                user_workspace(user), body.get("pattern", ""),
                int(body.get("limit") or 200)))
        if rest == ["catalog"] and method == "GET":
            return self._send(200, catalog.search(user, qs))
        if rest == ["catalog", "select"] and method == "POST":
            return self._send(200, catalog.select(user, body))
        if rest == ["engine", "status"] and method == "GET":
            return self._send(200, providers.engine_status(user))
        if rest and rest[0] == "tools":
            if rest == ["tools"] and method == "GET": return self._send(200, powertools.catalog(user))
            if rest == ["tools", "enable"] and method == "POST": return self._send(200, powertools.enable(user, body))
            if rest == ["tools", "run"] and method == "POST": return self._send(200, powertools.run(user, body))
        if rest == ["prefs"]:
            if method == "GET":
                return self._send(200, {"prefs": prefs.get(user), "budget": prefs.api_budget(user),
                                        "fixed_safety": prefs.fixed_safety(),
                                        "guest": user.startswith("g_")})
            if method == "POST": return self._send(200, prefs.save(user, body))
        if rest and rest[0] == "conversations":
            try:
                if rest == ["conversations"] and method == "GET":
                    return self._send(200, conversations.list_conversations(user, qs.get("limit", 50)))
                if rest == ["conversations"] and method == "POST":
                    return self._send(201, conversations.create(user, body))
                if rest == ["conversations", "all"] and method == "DELETE":
                    return self._send(200, conversations.delete_all(user))
                if len(rest) == 2 and rest[1].isdigit():
                    if method == "GET": return self._send(200, conversations.get(user, rest[1]))
                    if method == "DELETE": return self._send(200, conversations.delete(user, rest[1]))
                if len(rest) == 3 and rest[1].isdigit() and rest[2] == "messages" and method == "POST":
                    return self._send(201, conversations.append(user, rest[1], body))
            except KeyError:
                return self._err(404, "conversation_not_found", "المحادثة غير موجودة أو ليست لك.")
            except PermissionError as e:
                return self._err(403, "conversation_quota", str(e))
            except ValueError as e:
                return self._err(400, "bad_request", str(e))
            return self._err(404, "not_found", "conversations route not found")
        if rest == ["chat"] and method == "POST":
            return self._send(200, chat_fn(user, user_workspace(user), body))
        if rest == ["chat", "stream"] and method == "POST":
            return self._sse(user, body)
        if rest == ["pipeline"] and method == "POST":
            return self._send(200, run_pipeline(user, user_workspace(user), body))
        if rest == ["sable-next", "tools"] and method == "GET":
            return self._send(200, sable_next.status())
        if rest == ["sable-next", "run"] and method == "POST":
            if not body.get("approved"):
                return self._err(403, "approval_required",
                                 "Running a sable-next tool needs your visible approval (approved=true).")
            try:
                return self._send(200, sable_next.run(user, user_workspace(user), body))
            except PermissionError as e:
                return self._err(403, "approval_required", str(e))
            except (ValueError, RuntimeError) as e:
                return self._err(400, "sable_next_error", str(e))
        if rest == ["openmotion"] and method == "GET":
            return self._send(200, openmotion.status())
        if rest == ["openmotion", "run"] and method == "POST":
            # OpenMotion adapter: render needs approval per call, never
            # auto-allow, no keys; pure ops (parse/plan/html) are local.
            try:
                args = body.get("args") or {}
                if isinstance(args, dict) and args.get("op") == "render_mp4":
                    from modules.security import cloud_exec_disabled
                    if cloud_exec_disabled():
                        raise PermissionError("cloud_exec_disabled: rendering is disabled in cloud multi-user mode")
                    if str(user).startswith("g_"):
                        raise PermissionError("guest_limited: rendering needs an email account")
                    if body.get("approved") is not True and args.get("approved") is not True:
                        raise PermissionError("approval_required: rendering (ffmpeg) needs explicit approval (approved=true)")
                return self._send(200, {"tool": "openmotion",
                                        "result": openmotion.run(args)})
            except PermissionError as e:
                return self._err(403, "approval_required", str(e))
            except (ValueError, RuntimeError) as e:
                return self._err(400, "openmotion_error", str(e))
        if rest == ["github-tools"] and method == "GET":
            return self._send(200, github_tools.status())
        if rest == ["github-tools", "run"] and method == "POST":
            # Unified auto-linked registry: approval per call, never
            # auto-allow, no keys. Batch gates apply inside.
            try:
                return self._send(200, github_tools.run(user, body))
            except PermissionError as e:
                return self._err(403, "approval_required", str(e))
            except (ValueError, RuntimeError) as e:
                return self._err(400, "github_tools_error", str(e))
        if rest == ["github-batch2"] and method == "GET":
            return self._send(200, github_batch2.status())
        if rest == ["github-batch2", "run"] and method == "POST":
            try:
                return self._send(200, github_batch2.run(user, body))
            except PermissionError as e:
                return self._err(403, "approval_required", str(e))
            except (ValueError, RuntimeError) as e:
                return self._err(400, "github_batch2_error", str(e))
        if rest == ["prompt-chat"] and method == "GET":
            return self._send(200, prompt_chat.status())
        if rest == ["prompt-chat", "search"] and method == "POST":
            # prompt-chat: approval per call, never auto-allow, no keys,
            # local filtered CC0 snapshot only, max 3 templates.
            try:
                return self._send(200, prompt_chat.search(body))
            except PermissionError as e:
                return self._err(403, "approval_required", str(e))
            except ValueError as e:
                return self._err(400, "prompt_chat_error", str(e))
        if rest == ["github-batch3"] and method == "GET":
            return self._send(200, github_batch3.status())
        if rest == ["github-batch3", "run"] and method == "POST":
            try:
                return self._send(200, github_batch3.run(user, body))
            except PermissionError as e:
                return self._err(403, "approval_required", str(e))
            except (ValueError, RuntimeError) as e:
                return self._err(400, "github_batch3_error", str(e))
        if len(rest) in (1, 2) and rest[0] in ("github-batch4", "github-batch5",
                                               "github-batch6", "github-batch7"):
            batch_no = int(rest[0][-1])
            if len(rest) == 1 and method == "GET":
                return self._send(200, github_batches4567.status(batch_no))
            if len(rest) == 2 and rest[1] == "run" and method == "POST":
                try:
                    tool = str(body.get("tool") or "")
                    if github_batches4567.TOOLS.get(tool, {}).get("batch") != batch_no:
                        raise ValueError(f"tool {tool} is not in batch {batch_no}")
                    return self._send(200, github_batches4567.run(user, body))
                except PermissionError as e:
                    return self._err(403, "approval_required", str(e))
                except (ValueError, RuntimeError) as e:
                    return self._err(400, "github_batch_error", str(e))
        if rest == ["n8n"] and method == "GET":
            return self._send(200, n8n_workflows.status())
        if rest == ["n8n", "run"] and method == "POST":
            # Original adapter: pure plan/audit/export; external workflow
            # execution is refused inside. No keys accepted or stored.
            try:
                return self._send(200, {"tool": "n8n-workflows",
                                        "result": n8n_workflows.run(body.get("args") or {})})
            except PermissionError as e:
                return self._err(403, "approval_required", str(e))
            except (ValueError, RuntimeError) as e:
                return self._err(400, "n8n_error", str(e))
        if rest == ["integrations"] and method == "GET":
            return self._send(200, integrations.status())
        if rest == ["integrations", "run"] and method == "POST":
            # Firecrawl/PostHog/Playwright/Composio adapters: external
            # calls need approval + the user's own key per call.
            try:
                return self._send(200, {"result": integrations.run(user, body)})
            except PermissionError as e:
                return self._err(403, "approval_required", str(e))
            except (ValueError, RuntimeError) as e:
                return self._err(400, "integrations_error", str(e))
        if rest == ["github-batch1"] and method == "GET":
            return self._send(200, github_batch1.status())
        if rest == ["github-batch1", "run"] and method == "POST":
            # GitHub batch 1: approval per call, never auto-allow, no keys.
            try:
                return self._send(200, github_batch1.run(user, body))
            except PermissionError as e:
                return self._err(403, "approval_required", str(e))
            except (ValueError, RuntimeError) as e:
                return self._err(400, "github_batch1_error", str(e))
        if rest == ["math"] and method == "GET":
            return self._send(200, math_tools.status())
        if rest and rest[0] == "math" and method == "POST" and len(rest) == 2:
            # Verified exact math: local, no keys, guest-safe (AST-whitelisted).
            try:
                payload = dict(body or {})
                if rest[1] != "run":
                    payload["op"] = rest[1]
                return self._send(200, math_tools.run(payload))
            except ValueError as e:
                return self._err(400, "math_error", str(e))
        if rest and rest[0] == "research-pack":
            # Research pack 2026-12-14: original skills + MIT tools (FSRS/KAPLAY/KaTeX).
            # Pure computation / JSON scaffolds only: nothing written or published.
            try:
                if rest == ["research-pack"] and method == "GET":
                    return self._send(200, research_pack.status())
                if rest == ["research-pack", "curriculum"] and method == "GET":
                    return self._send(200, research_pack.curriculum())
                if rest == ["research-pack", "practice"] and method == "POST":
                    return self._send(200, research_pack.practice(
                        body.get("stage", "arith"), body.get("seed", 7), body.get("count", 5)))
                if rest == ["research-pack", "plan"] and method == "POST":
                    return self._send(200, research_pack.plan_dag(body.get("tasks")))
                if rest == ["research-pack", "site"] and method == "POST":
                    return self._send(200, research_pack.scaffold_site(
                        body.get("title", ""), body.get("lang", "ar")))
                if rest == ["research-pack", "game"] and method == "POST":
                    return self._send(200, research_pack.scaffold_game(body.get("title", "")))
                if rest == ["research-pack", "fsrs"] and method == "POST":
                    return self._send(200, intelligence.fsrs_review(body))
            except ValueError as e:
                return self._err(400, "research_pack_error", str(e))
        if rest == ["agents", "intel"] and method == "POST":
            # Batch 8 collective intelligence: route/consensus/debate/
            # plan-quality/self-check. Read-only, executes nothing.
            return self._send(200, agent_intel.intel(body))
        if rest == ["agents", "prompts"] and method == "GET":
            return self._send(200, agent_prompts.catalog())
        if rest == ["agents", "brain"] and method == "POST":
            # Read-only reasoning preview: analysis + DAG plan + task-aware
            # model choice over the cached catalog. Executes nothing,
            # needs no key; needs-key models are labeled, never assumed.
            task = str(body.get("task") or body.get("message") or "").strip()
            if not task:
                return self._err(400, "task_required", "task required")
            analysis = agent_brain.analyze_task(task)
            items = memory.list_memory(user, limit=500)
            lessons = agent_brain.similar_lessons(task, items)
            plan = agent_brain.build_plan(
                analysis, [r for r, _ in PIPELINE_ROLES], lessons)
            configured = list(providers.api_providers(user))
            if providers.colab_configured(user):
                configured.append("colab")
            return self._send(200, {
                "analysis": analysis, "plan": plan,
                "plan_check": agent_brain.validate_plan(plan),
                "routing": agent_brain.route_models(
                    analysis, catalog.cached_models(), configured,
                    prefer=str(body.get("prefer") or "balanced")),
                "memory_hits": [{"id": h.get("id"), "title": h.get("title"),
                                 "score": h.get("_score"),
                                 "matched": h.get("_matched")}
                                for h in agent_brain.retrieve(task, items, 5)],
                "lessons_applied": lessons, "wishes": agent_brain.WISHES})
        if rest == ["agents"]:
            if method == "GET": return self._send(200, {"agents": agents.list_agents(user),
                "collaboration": agents.collaboration_plan([a["id"] for a in agents.BUILTIN[:3]])})
            if method == "POST": return self._send(201, agents.create_agent(user, body))
        if rest and rest[0] == "skills":
            return self._skills(method, rest, body, user, qs)
        if rest and rest[0] == "intelligence":
            if rest == ["intelligence", "tools"] and method == "GET":
                return self._send(200, intelligence.status())
            if rest == ["intelligence", "ruff"] and method == "POST":
                return self._send(200, intelligence.ruff_check(user, user_workspace(user), body.get("path", "")))
            if rest == ["intelligence", "extract"] and method == "POST":
                return self._send(200, intelligence.extract_html(user, body))
            if rest == ["intelligence", "memory", "search"] and method == "POST":
                return self._send(200, intelligence.vector_memory_search(
                    user, body.get("query", ""), int(body.get("limit") or 5)))
            if rest == ["intelligence", "property-test"] and method == "POST":
                if not body.get("approved"):
                    return self._err(403, "approval_required",
                                     "Property testing executes workspace code; needs explicit approval (approved=true).")
                return self._send(200, intelligence.property_test(
                    user, user_workspace(user), body.get("path", ""), body.get("function", ""),
                    body.get("kind", ""), int(body.get("examples") or 100)))
        if rest and rest[0] == "mcp":
            return self._mcp(method, rest, body, user)
        if rest and rest[0] == "providers":
            if rest == ["providers"] and method == "GET": return self._send(200, providers.list_providers(user))
            if rest == ["providers"] and method == "POST": return self._send(201, providers.save(user, body))
            if rest == ["providers", "test"] and method == "POST": return self._send(200, providers.test_provider(user, body))
            if rest == ["providers", "select"] and method == "POST": return self._send(200, providers.select_provider(user, body))
            if rest == ["providers", "setup"] and method == "POST": return self._send(200, providers.setup_provider(user, body))
            if rest == ["providers", "groq", "invoke"] and method == "POST": return self._send(200, providers.invoke_groq(user, body))
            if rest == ["providers", "default"] and method == "POST": return self._send(200, providers.set_default(user, body))
            if len(rest) == 2 and method == "DELETE":
                return self._send(200, providers.delete_provider(user, rest[1], qs.get("approved") == "true"))
        if rest and rest[0] == "runtime":
            if rest == ["runtime", "tasks"] and method == "GET": return self._send(200, {"tasks": runtime.list_tasks(user)})
            if rest == ["runtime", "tasks"] and method == "POST": return self._send(201, runtime.submit(user, body))
            if len(rest) == 3 and rest[1] == "tasks" and method == "GET":
                task = runtime.get(user, int(rest[2]))
                return self._send(200, task) if task else self._err(404, "not_found", "task not found")
            if rest == ["runtime", "schedules"] and method == "GET": return self._send(200, {"schedules": runtime.list_schedules(user)})
            if rest == ["runtime", "schedules"] and method == "POST":
                if not body.get("approved"): return self._err(403, "approval_required", "Scheduling background work needs your visible approval (approved=true).")
                return self._send(201, runtime.create_schedule(user, body))
            if len(rest) == 3 and rest[1] == "schedules" and method == "DELETE":
                return self._send(200, {"deleted": runtime.delete_schedule(user, int(rest[2]))})
        if rest and rest[0] == "android":
            return self._android(method, rest, qs, body, user)
        if rest and rest[0] == "connectors" and len(rest) == 2:
            name = rest[1]
            if method == "GET": return self._send(200, connectors.status(user, name))
            if method == "POST":
                if not body.get("approved"): return self._err(403, "approval_required", "Saving connector credentials needs your visible approval (approved=true).")
                return self._send(200, connectors.save(user, name, body))
        if rest and rest[0] == "webhooks" and len(rest) == 2 and method == "POST":
            return self._send(200, connectors.handle_webhook(
                user, rest[1], body, headers=dict(self.headers),
                raw=getattr(self, "_raw", b"")))
        if rest and rest[0] == "memory":
            if rest == ["memory", "export"] and method == "GET":
                return self._send(200, memory.export_memory(user))
            if rest == ["memory", "import"] and method == "POST":
                return self._send(200, memory.import_memory(user, body))
            if rest == ["memory", "extract"] and method == "POST":
                return self._send(200, memory.extract_facts(user, body.get("text", "")))
            if rest == ["memory", "compress"] and method == "POST":
                return self._send(200, memory.compress(user, body))
            if rest == ["memory", "consolidate"] and method == "POST":
                return self._send(200, memory.consolidate(user))
            if rest == ["memory"] and method == "GET":
                limit = int(qs["limit"]) if qs.get("limit", "").isdigit() else 200
                offset = int(qs["offset"]) if qs.get("offset", "").isdigit() else 0
                return self._send(200, {"items": memory.list_memory(
                                            user, qs.get("q", ""), qs.get("layer", ""),
                                            limit=limit, offset=offset),
                                        "layers": memory.layer_counts(user),
                                        "limit": limit, "offset": offset})
            if rest == ["memory"] and method == "POST": return self._send(201, memory.create(user, body))
            if len(rest) == 2 and method == "PUT":
                item = memory.update(user, int(rest[1]), body)
                return self._send(200, item) if item else self._err(404, "not_found", "memory item not found")
            if len(rest) == 2 and method == "DELETE":
                return self._send(200, {"deleted": memory.delete(user, int(rest[1]))})
        if rest == ["terminal"] and method == "POST":
            try:
                return self._send(200, terminal_mod.run(user, user_workspace(user), body.get("command", ""),
                                                        bool(body.get("approved")), mode=body.get("mode")))
            except terminal_mod.TerminalError as e:
                return self._err(403 if e.code in ("approval_required", "blocked", "path_blocked",
                                                   "permission_denied", "hook_blocked") else 400, e.code, str(e))
        if rest == ["permissions"]:
            if method == "GET": return self._send(200, permissions.get_state(user))
            if method == "POST":
                if not body.get("approved"):
                    return self._err(403, "approval_required",
                                     "Changing permission rules/mode needs explicit approval (approved=true).")
                return self._send(200, permissions.set_state(user, body))
        if rest == ["permissions", "evaluate"] and method == "POST":
            return self._send(200, permissions.evaluate(user, body.get("tool", "Bash"),
                                                        body.get("value", ""), mode_override=body.get("mode")))
        if rest == ["hooks"]:
            if method == "GET":
                return self._send(200, {"hooks": hooks.get_hooks(user), "events": list(hooks.EVENTS)})
            if method == "POST":
                if not body.get("approved"):
                    return self._err(403, "approval_required",
                                     "Configuring hooks (they run commands) needs explicit approval (approved=true).")
                return self._send(200, hooks.set_hooks(user, body))
        if rest == ["project"]:
            if method == "GET": return self._send(200, project.get_instructions(user_workspace(user)))
            if method == "POST":
                if not body.get("approved"): return self._err(403, "approval_required", "Writing project instructions needs your visible approval (approved=true).")
                return self._send(200, project.write_instructions(user, user_workspace(user), body.get("content", "")))
        if rest == ["project", "init"] and method == "POST":
            return self._send(200, project.init_instructions(user, user_workspace(user)))
        if rest == ["project", "context"] and method == "GET":
            return self._send(200, project.load_context(user_workspace(user)))
        if rest == ["checkpoints"] and method == "GET":
            return self._send(200, {"checkpoints": checkpoints.list_checkpoints(user_workspace(user))})
        if rest == ["checkpoints", "rollback"] and method == "POST":
            if not body.get("approved"):
                return self._err(403, "approval_required",
                                 "/rollback rewrites files; needs explicit approval (approved=true).")
            return self._send(200, checkpoints.rollback_n(user, user_workspace(user), int(body.get("n") or 1)))
        if rest == ["training", "dataset"] and method == "POST":
            if not body.get("approved"): return self._err(403, "approval_required", "Building a training dataset from your files needs your visible approval (approved=true).")
            return self._send(200, training.build_dataset(user, user_workspace(user),
                                redact_pii=bool(body.get("redact_pii"))))
        if rest == ["training", "advise"] and method == "POST":
            # Advisor only: no artificial cap; recommends resource/cost
            # bounds, the user chooses. Read-only, no approval needed.
            return self._send(200, training.advise_training(
                examples=body.get("examples"), tokens=body.get("tokens"),
                avg_tokens_per_example=int(body.get("avg_tokens_per_example") or 350),
                params_b=body.get("params_b"), epochs=body.get("epochs"),
                method=body.get("method"), seq_len=body.get("seq_len"),
                batch=int(body.get("batch") or 4), gpu=str(body.get("gpu") or "t4"),
                vram_gb=body.get("vram_gb"), price_per_hour=body.get("price_per_hour"),
                budget=body.get("budget"), goal=str(body.get("goal") or "balanced")))
        if rest == ["training", "status"] and method == "GET":
            return self._send(200, training.status(user_workspace(user)))
        if rest == ["training", "tiny"] and method == "POST":
            if not body.get("approved"): return self._err(403, "approval_required", "Training the tiny router writes a model file; needs your visible approval (approved=true).")
            return self._send(200, training.train_tiny_router(
                user, user_workspace(user), extra_rows=body.get("extra_rows"))["report"])
        if rest == ["training", "eval"] and method == "POST":
            return self._send(200, training.evaluate_heldout(body.get("pairs") or []))
        if rest == ["training", "distill", "check"] and method == "POST":
            return self._send(200, training.validate_distillation(body))
        if rest == ["training", "export"] and method in ("GET", "POST"):
            return self._send(200, training.export_plan(
                params_b=float(body.get("params_b") or 3.0),
                quant=str(body.get("quant") or "Q4_K_M"),
                model_name=str(body.get("model_name") or "sable-model")))
        if rest == ["model", "free"] and method == "GET":
            st = providers.engine_status(user)
            return self._send(200, {"free_models": [{"id": m, "source": "ollama-local", "key_required": False}
                                                     for m in st["ollama"]["models"]],
                                    "active_engine": st["active_engine"],
                                    "note": "نماذج مجانية محلية بلا مفتاح. نماذج OpenCode Free مقفلة على تطبيق OpenCode فلا تُعرض كأنها مربوطة؛ العقل المعتمد API بمفتاحك ثم Colab ثم Ollama."})
        if rest == ["team"] and method == "POST":
            return self._send(200, run_pipeline(user, user_workspace(user), body))
        if rest == ["checkpoints", "restore"] and method == "POST":
            if not body.get("approved"):
                return self._err(403, "approval_required",
                                 "Restoring a checkpoint rewrites a file; needs explicit approval (approved=true).")
            return self._send(200, checkpoints.restore(user, user_workspace(user), body.get("id", "")))
        if rest and rest[0] == "files":
            if rest == ["files"] and method == "GET":
                return self._send(200, files_mod.list_or_read(user_workspace(user), qs.get("path", ".")))
            if rest == ["files", "write"] and method == "POST":
                verdict = permissions.evaluate(user, "Write", body.get("path", ""), mode_override=body.get("mode"))
                if verdict["decision"] == "deny":
                    return self._err(403, "permission_denied", f"Write denied ({verdict['reason']}).")
                if verdict["decision"] == "ask" and not body.get("approved"):
                    return self._err(403, "approval_required", "Writing a file needs your visible approval (approved=true).")
                pre = hooks.run_hooks(user, user_workspace(user), "PreToolUse",
                                      {"tool": "Write", "path": body.get("path", "")})
                if pre["blocked"]:
                    return self._err(403, "hook_blocked", f"Blocked by PreToolUse hook: {pre['reason']}")
                result = files_mod.write(user, user_workspace(user), body.get("path", ""), body.get("content", ""))
                post = hooks.run_hooks(user, user_workspace(user), "PostToolUse",
                                       {"tool": "Write", "path": body.get("path", "")})
                return self._send(200, {**result, "permission": verdict,
                                        "hooks": pre["results"] + post["results"]})
            if rest == ["files", "edit"] and method == "POST":
                verdict = permissions.evaluate(user, "Write", body.get("path", ""), mode_override=body.get("mode"))
                if verdict["decision"] == "deny":
                    return self._err(403, "permission_denied", f"Edit denied ({verdict['reason']}).")
                if verdict["decision"] == "ask" and not body.get("approved"):
                    return self._err(403, "approval_required", "Editing a file needs your visible approval (approved=true).")
                pre = hooks.run_hooks(user, user_workspace(user), "PreToolUse",
                                      {"tool": "Write", "path": body.get("path", "")})
                if pre["blocked"]:
                    return self._err(403, "hook_blocked", f"Blocked by PreToolUse hook: {pre['reason']}")
                result = files_mod.edit(user, user_workspace(user), body.get("path", ""),
                                        body.get("old_text", ""), body.get("new_text", ""),
                                        bool(body.get("replace_all")))
                post = hooks.run_hooks(user, user_workspace(user), "PostToolUse",
                                       {"tool": "Write", "path": body.get("path", "")})
                return self._send(200, {**result, "permission": verdict,
                                        "hooks": pre["results"] + post["results"]})
            if rest == ["files", "diff"] and method == "POST":
                return self._send(200, checkpoints.diff(user_workspace(user), body.get("path", ""), body.get("content", "")))
            if rest == ["files", "upload"] and method == "POST":
                if not (body.get("approved") or qs.get("approved") == "true"):
                    return self._err(403, "approval_required", "Uploading a file needs your visible approval (approved=true).")
                if body.get("content_base64"):
                    try:
                        data = base64.b64decode(body["content_base64"], validate=True)
                    except Exception:
                        return self._err(400, "bad_upload", "content_base64 is not valid base64")
                    return self._send(200, files_mod.upload(user, user_workspace(user), body.get("path", ""), data))
                return self._multipart_upload(user, qs)
            if rest == ["files", "download"] and method == "GET":
                data, ctype, name = files_mod.download(user_workspace(user), qs.get("path", ""))
                return self._send(200, data, ctype, {"Content-Disposition": f'attachment; filename="{name}"'})
        if rest and rest[0] == "git":
            ws = user_workspace(user)
            if rest == ["git", "status"] and method == "GET": return self._send(200, extras.git_status(ws))
            if rest == ["git", "diff"] and method == "GET": return self._send(200, extras.git_diff(ws))
            if rest == ["git", "init"] and method == "POST": return self._send(200, extras.git_init(user, ws, bool(body.get("approved"))))
            if rest == ["git", "commit"] and method == "POST": return self._send(200, extras.git_commit(user, ws, body.get("message", ""), bool(body.get("approved"))))
            if rest == ["git", "pr"] and method == "POST": return self._send(200, extras.git_pr(user, ws))
        if rest == ["web", "fetch"] and method == "POST":
            return self._send(200, extras.web_fetch(body.get("url", "")))
        if rest == ["web", "search"] and method == "POST":
            return self._send(200, extras.web_search(body.get("query", "")))
        if rest == ["context", "compact"] and method == "POST":
            return self._send(200, extras.compact(body.get("messages") or [], int(body.get("limit_chars") or 6000)))
        if rest == ["subagents", "worktree"] and method == "POST":
            return self._send(200, extras.subagent_worktree(user, user_workspace(user), body.get("name", "sub")))
        if rest == ["settings"]:
            if method == "GET":
                rows = db.query("SELECT key,value FROM settings WHERE user_id=?", (user,))
                return self._send(200, {"settings": {r["key"]: json.loads(r["value"]) if r["value"][:1] in "[{" else r["value"] for r in rows}})
            if method == "POST":
                items = body.get("settings") if isinstance(body.get("settings"), dict) else body
                if len(items) > 50:
                    return self._err(400, "bad_request", "at most 50 settings per save")
                for k, v in items.items():
                    if len(str(k)) > 80 or len(json.dumps(v, ensure_ascii=False, default=str)) > 8192:
                        return self._err(400, "bad_request", "setting key/value too large")
                    if re.search(r"(?i)api[_-]?key|token|secret|password", k) \
                            or security.redact(json.dumps(v, ensure_ascii=False, default=str)) != json.dumps(v, ensure_ascii=False, default=str):
                        return self._err(400, "secret_in_settings", "Secrets belong in Providers (encrypted/session-only), not settings.")
                    db.execute("INSERT INTO settings(user_id,key,value) VALUES(?,?,?) ON CONFLICT(user_id,key) DO UPDATE SET value=excluded.value",
                               (user, str(k), v if isinstance(v, str) else json.dumps(v)))
                db.audit(user, "settings.save", ",".join(items.keys()))
                return self._send(200, {"saved": list(items.keys())})
        if rest == ["approvals"]:
            if method == "POST":
                _detail = str(body.get("detail", ""))
                aid = db.execute("INSERT INTO approvals(user_id,action,detail,approved,created_at) VALUES(?,?,?,?,?)",
                                 (user, str(body.get("action", ""))[:200],
                                  "sha256:" + hashlib.sha256(_detail.encode()).hexdigest()[:16],
                                  1 if body.get("approved") else 0, db.now()))
                db.audit(user, "approval.record", str(body.get("action", "")))
                out = {"id": aid, "recorded": True}
                if body.get("approved"):
                    out.update(security.issue_approval(
                        user, str(body.get("action", "")),
                        str(body.get("detail", ""))))
                    out["bound_approval"] = {
                        "action": str(body.get("action", "")),
                        "detail": str(body.get("detail", "")),
                        "note": "Single-use token bound to user+action+detail. "
                                "In strict mode (SABLE_REQUIRE_BOUND_APPROVALS=1) "
                                "action must be '<METHOD> <path>' and detail the "
                                "sha256 of the canonical JSON body without "
                                "approved/approval_token."}
                return self._send(201, out)
            if method == "GET":
                return self._send(200, {"approvals": db.query("SELECT * FROM approvals WHERE user_id=? ORDER BY id DESC LIMIT 100", (user,)),
                                        "audit": db.query("SELECT * FROM audit_log WHERE user_id=? ORDER BY id DESC LIMIT 100", (user,))})
        return self._err(404, "not_found", f"no route {method} {path}")


    def _openai(self, method, path, body, user):
        """OpenAI-compatible surface: /v1/models, /v1/chat/completions."""
        if os.environ.get("SABLE_REQUIRE_AUTH") == "1" and not self.auth_uid:
            status, payload = global_api.openai_error(
                401, i18n.t("login_required", self.locale), code="login_required",
                err_type="authentication_error")
            return self._send(status, payload)
        if user.startswith("g_") and method == "POST":
            body = {**body, "approved": False}  # guests never approve via /v1
        if path == "/v1/models" and method == "GET":
            return self._send(200, global_api.list_models(user))
        if path.startswith("/v1/models/") and method == "GET":
            model = global_api.get_model(user, unquote(path[len("/v1/models/"):]))
            if not model:
                status, payload = global_api.openai_error(404, "model not found", code="model_not_found")
                return self._send(status, payload)
            return self._send(200, model)
        if path == "/v1/chat/completions" and method == "POST":
            body = {**body, "locale": body.get("locale") or self.locale,
                    "timezone": body.get("timezone") or self.headers.get("X-Sable-Timezone")}
            status, payload, is_sse = global_api.chat_completions(
                user, user_workspace(user), body, chat_fn)
            if is_sse:
                return self._send(status, payload, "text/event-stream; charset=utf-8",
                                  {"Cache-Control": "no-cache"})
            return self._send(status, payload)
        status, payload = global_api.openai_error(404, f"no route {method} {path}", code="not_found")
        return self._send(status, payload)

    def _auth(self, method, rest, body):
        ip = self.client_ip
        old_token = self.session_token
        try:
            if rest == ["auth", "register"] and method == "POST":
                r = auth.register(body.get("email"), body.get("password"), ip)
                if old_token and old_token != r["token"]:
                    auth.logout(old_token)  # rotate: previous identity dies
                return self._send(201, {"ok": True, "user_id": r["user_id"], "email": r["email"]},
                                  headers=self._session_cookie(r["token"]))
            if rest == ["auth", "login"] and method == "POST":
                r = auth.login(body.get("email"), body.get("password"), ip,
                               totp_code=body.get("totp_code"))
                if old_token and old_token != r["token"]:
                    auth.logout(old_token)
                return self._send(200, {"ok": True, "user_id": r["user_id"], "email": r["email"]},
                                  headers=self._session_cookie(r["token"]))
            if rest == ["auth", "guest"] and method == "POST":
                r = auth.guest(ip)
                if old_token and old_token != r["token"]:
                    auth.logout(old_token)
                return self._send(200, {"ok": True, "user_id": r["user_id"], "guest": True,
                                        "limits": r["limits"]},
                                  headers=self._session_cookie(r["token"], auth.GUEST_TTL))
            if rest == ["auth", "logout"] and method == "POST":
                auth.logout(self.session_token)
                return self._send(200, {"ok": True, "logged_out": True},
                                  headers=self._clear_cookie())
            if rest == ["auth", "me"] and method == "GET":
                uid = self.auth_uid
                info = auth.me(uid) if uid else None
                if not info: return self._err(401, "login_required", "Sign in with your email to continue.")
                return self._send(200, {"ok": True, **info})
            if rest[:2] == ["auth", "totp"] or rest[:2] == ["auth", "sessions"]:
                uid = self.auth_uid
                if not uid: return self._err(401, "login_required", "Sign in with your email to continue.")
                if rest == ["auth", "totp"] and method == "GET":
                    return self._send(200, {"ok": True, **auth.totp_status(uid)})
                if rest == ["auth", "totp", "setup"] and method == "POST":
                    return self._send(200, {"ok": True, **auth.totp_setup(uid)})
                if rest == ["auth", "totp", "confirm"] and method == "POST":
                    return self._send(200, {"ok": True,
                                            **auth.totp_confirm(uid, body.get("code"))})
                if rest == ["auth", "totp", "disable"] and method == "POST":
                    return self._send(200, {"ok": True, **auth.totp_disable(
                        uid, body.get("password"), body.get("code"), ip)})
                if rest == ["auth", "sessions"] and method == "GET":
                    return self._send(200, {"ok": True,
                                            **auth.list_sessions(uid, self.session_token)})
                if rest == ["auth", "sessions", "revoke"] and method == "POST":
                    return self._send(200, {"ok": True, **auth.revoke_sessions(
                        uid, self.session_token, body.get("session_id"))})
                return self._err(404, "not_found", "auth route not found")
            if rest == ["auth", "password"] and method == "POST":
                uid = self.auth_uid
                if not uid: return self._err(401, "login_required", "Sign in with your email to continue.")
                r = auth.change_password(uid, body.get("old_password"),
                                         body.get("new_password"), ip)
                token = r.pop("token", None)
                return self._send(200, {"ok": True, **r},
                                  headers=self._session_cookie(token) if token else None)
        except auth.AuthError as e:
            return self._err(e.status, e.code, str(e))
        return self._err(404, "not_found", "auth route not found")

    def _skills(self, method, rest, body, user, qs=None):
        if rest == ["skills"] and method == "GET":
            qs = qs or {}
            raw_limit = qs.get("limit", "200")  # paginated by default
            limit = None if raw_limit == "all" else (
                int(raw_limit) if raw_limit.isdigit() else 200)
            offset = int(qs["offset"]) if qs.get("offset", "").isdigit() else 0
            return self._send(200, skills.list_skills(
                user, limit=limit, offset=offset, q=qs.get("q", "")))
        if rest == ["skills"] and method == "POST": return self._send(201, skills.create(user, body))
        if rest == ["skills", "find"] and method == "POST":
            if user.startswith("g_"):
                body = {**body, "approved": False}
            return self._send(200, skills.find_skills(user, body))
        if rest == ["skills", "config"] and method == "POST":
            return self._send(200, skills.set_config(user, body))
        if rest == ["skills", "external", "activate"] and method == "POST":
            return self._send(200, skills.activate_external(user, body))
        if len(rest) == 2 and rest[1].isdigit():
            if method == "PUT":
                item = skills.update(user, int(rest[1]), body)
                return self._send(200, item) if item else self._err(404, "not_found", "skill not found")
            if method == "DELETE": return self._send(200, {"deleted": skills.delete(user, int(rest[1]))})
        return self._err(404, "not_found", "skills route not found")

    def _mcp(self, method, rest, body, user):
        if rest == ["mcp", "servers"] and method == "GET":
            return self._send(200, {"servers": mcp_client.list_servers(user)})
        if rest == ["mcp", "servers"] and method == "POST":
            if not body.get("approved"): return self._err(403, "approval_required", "Adding an MCP server (it can run tools) needs your visible approval (approved=true).")
            return self._send(201, mcp_client.add_server(user, body))
        if len(rest) == 4 and rest[1] == "servers" and rest[2].isdigit():
            sid = int(rest[2])
            try:
                if rest[3] == "discover" and method == "POST":
                    return self._send(200, mcp_client.discover(
                        user, sid, approved=bool(body.get("approved")),
                        workspace=user_workspace(user)))
                if rest[3] == "toggle" and method == "POST":
                    item = mcp_client.set_enabled(user, sid, bool(body.get("enabled", True)))
                    return self._send(200, item) if item else self._err(404, "not_found", "mcp server not found")
                if rest[3] == "call" and method == "POST":
                    return self._send(200, mcp_client.call_tool(
                        user, sid, body.get("tool", ""),
                        body.get("arguments") or {}, bool(body.get("approved")),
                        workspace=user_workspace(user)))
            except mcp_client.MCPError as e:
                code = "approval_required" if "approval_required" in str(e) else "mcp_error"
                return self._err(403 if code == "approval_required" else 400, code, str(e))
        return self._err(404, "not_found", "mcp route not found")

    def _android(self, method, rest, qs, body, user):
        try:
            if rest == ["android", "status"] and method == "GET":
                return self._send(200, android.status(user))
            if rest == ["android", "command"] and method == "POST":
                return self._send(201, android.create_command(user, body))
            if rest == ["android", "register"] and method == "POST":
                return self._send(201, android.register(user, body))
            if rest in (["android", "pending"], ["android", "result"]):
                device_id = self.headers.get("X-Device-Id") or qs.get("device_id") or body.get("device_id")
                auth = self.headers.get("Authorization", "")
                bearer = auth[7:] if auth.lower().startswith("bearer ") else ""
                device = android.authenticate(device_id, bearer)
                if rest == ["android", "pending"] and method == "GET":
                    return self._send(200, android.pending(device))
                if rest == ["android", "result"] and method == "POST":
                    return self._send(200, android.submit_result(device, body))
        except android.AndroidError as e:
            return self._err(e.status, e.code, str(e))
        return self._err(404, "not_found", "android route not found")

    def _multipart_upload(self, user, qs):
        ctype = self.headers.get("Content-Type", "")
        m = re.search(r"boundary=(.+)", ctype)
        if not m: return self._err(400, "bad_upload", "send JSON {path, content_base64} or multipart form-data")
        boundary = m.group(1).strip().strip('"').encode()
        for part in self._raw.split(b"--" + boundary):
            if b"filename=" in part:
                head, _, data = part.partition(b"\r\n\r\n")
                fname = re.search(rb'filename="([^"]+)"', head)
                name = qs.get("path") or (fname.group(1).decode() if fname else "upload.bin")
                return self._send(200, files_mod.upload(user, user_workspace(user), name, data.rstrip(b"\r\n")))
        return self._err(400, "bad_upload", "no file part found")

    def _sse(self, user, body):
        result = chat_fn(user, user_workspace(user), body)
        events = [{"event": "plan", "plan": result.get("plan")}]
        events += [{"event": "progress", **p} for p in result.get("progress", [])]
        events += [{"event": "step", **s} for s in result.get("steps", [])]
        reply = result.get("reply", "")
        events += [{"event": "token", "text": reply[i:i+40]} for i in range(0, len(reply), 40)]
        events.append({"event": "done", "reply": reply, "routing": result.get("routing"),
                       "review": result.get("review"), "usage": result.get("usage")})
        payload = "".join(f"event: {e['event']}\ndata: {json.dumps(e, ensure_ascii=False)}\n\n" for e in events).encode()
        self._send(200, payload, "text/event-stream; charset=utf-8", {"Cache-Control": "no-cache"})

def main():
    ap = argparse.ArgumentParser(description="Sable Code Full backend")
    ap.add_argument("--host", default=os.environ.get("SABLE_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", os.environ.get("SABLE_PORT", "8765"))))
    args = ap.parse_args()
    if args.host not in ("127.0.0.1", "localhost", "::1") \
            and os.environ.get("SABLE_REQUIRE_AUTH") != "1" \
            and os.environ.get("SABLE_ALLOW_OPEN") != "1":
        # Never expose header-trust local mode to a network by accident.
        os.environ["SABLE_REQUIRE_AUTH"] = "1"
        print("SABLE: non-loopback host -> SABLE_REQUIRE_AUTH=1 forced "
              "(set SABLE_ALLOW_OPEN=1 only for a trusted private network)",
              flush=True)
    init()
    ThreadingHTTPServer.daemon_threads = True
    ThreadingHTTPServer.request_queue_size = 128
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    # Warm the light local model in the background: first chat, no load lag.
    threading.Thread(target=providers.warm_local, daemon=True, name="sable-warm").start()
    print(f"SABLE CODE FULL backend on http://{args.host}:{args.port}  frontend={FRONTEND} data={DATA_DIR}", flush=True)
    try: server.serve_forever()
    except KeyboardInterrupt: pass

if __name__ == "__main__":
    main()
