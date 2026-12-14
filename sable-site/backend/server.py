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
from modules import permissions, hooks, checkpoints, project, extras, training, auth, intelligence, powertools, prefs, catalog, codesearch, doctor, i18n, global_api, sable_next
from modules.chat import chat as chat_fn
from modules.pipeline import run_pipeline

BASE = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("SABLE_DATA_DIR", BASE / "data"))
WORKSPACE = Path(os.environ.get("SABLE_WORKSPACE", DATA_DIR / "workspace"))
FRONTEND = Path(os.environ.get("SABLE_FRONTEND_DIR", BASE.parent / "frontend"))

_RATE={}; _RATE_LOCK=threading.Lock()
RATE_LIMIT=int(os.environ.get("SABLE_RATE_LIMIT","300"))       # req/min per user+ip
RATE_SENSITIVE=int(os.environ.get("SABLE_RATE_SENSITIVE","60")) # sensitive POST/min
MAX_BODY_BYTES=int(os.environ.get("SABLE_MAX_BODY_BYTES", str(16*1024*1024)))
CORS_ORIGINS=[o.strip() for o in os.environ.get("SABLE_CORS_ORIGINS","*").split(",") if o.strip()]
def rate_ok(user, ip, sensitive):
    """Sliding-window limiter with bounded memory: deques per key, stale
    keys pruned, hard cap on tracked keys (no unbounded growth)."""
    now=time.time(); key=(user,ip,"s" if sensitive else "g")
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
    def _user_chat(user, payload):
        return chat_fn(user, user_workspace(security.sanitize_user(user)), payload)
    runtime.init(WORKSPACE, _user_chat)
    connectors.init(_user_chat)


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
    if len(data) <= 4 * 1024 * 1024:
        with _STATIC_LOCK:
            if sum(len(v[0]) for v in _STATIC_CACHE.values()) > 16 * 1024 * 1024:
                _STATIC_CACHE.clear()
            _STATIC_CACHE[key] = (data, etag)
    return data, etag

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, fmt, *args):  # never log headers/bodies (keys)
        sys.stderr.write(f"{self.command} {urlparse(self.path).path}\n")

    # ---------- helpers ----------
    @property
    def session_token(self):
        authz = self.headers.get("Authorization", "")
        if authz.lower().startswith("bearer "): return authz[7:].strip()
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "sable_session": return v
        return ""

    @property
    def user(self):
        # A valid login session always wins; X-Sable-User can never spoof it.
        uid = auth.authenticate(self.session_token)
        if uid: return uid
        return security.sanitize_user(self.headers.get("X-Sable-User", "default"))

    def _session_cookie(self, token):
        secure = "; Secure" if (self.headers.get("X-Forwarded-Proto") == "https") else ""
        return {"Set-Cookie": f"sable_session={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={auth.SESSION_TTL}{secure}"}

    def _body(self):
        try: length = int(self.headers.get("Content-Length") or 0)
        except ValueError: length = -1
        if length < 0: raise ValueError("invalid Content-Length")
        if length > MAX_BODY_BYTES:
            raise OverflowError(f"payload too large ({MAX_BODY_BYTES//(1024*1024)}MB max)")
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
        data = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode()
        headers = dict(headers or {})
        # Smoothness: gzip anything sizable (UI 60KB, skills 187KB -> ~15KB)
        if len(data) > 1024 and "gzip" in (self.headers.get("Accept-Encoding") or ""):
            data = gzip.compress(data, 6)
            headers["Content-Encoding"] = "gzip"
            headers["Vary"] = "Accept-Encoding"
        if getattr(self, "_t0", None):
            headers["X-Sable-Ms"] = str(round((time.perf_counter() - self._t0) * 1000, 1))
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        origin = self.headers.get("Origin") or ""
        if "*" in CORS_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", "*")
        elif origin in CORS_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Sable-User, X-Device-Id, Authorization, Accept-Language, X-Sable-Locale, X-Sable-Timezone")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Permissions-Policy", "camera=(), microphone=(self), geolocation=()")
        self.send_header("X-Request-Id", getattr(self, "_rid", ""))
        self.send_header("Cache-Control", "no-store")
        for k, v in headers.items(): self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _err(self, status, code, message):
        self._send(status, {"ok": False, "error_code": code, "error": security.redact(message)})

    def do_OPTIONS(self): self._send(204, b"")

    # ---------- routing ----------
    def do_GET(self): self._route("GET")
    def do_POST(self): self._route("POST")
    def do_PUT(self): self._route("PUT")
    def do_DELETE(self): self._route("DELETE")

    @property
    def locale(self):
        return i18n.normalize_locale(
            self.headers.get("X-Sable-Locale")
            or i18n.parse_accept_language(self.headers.get("Accept-Language")))

    def _route(self, method):
        self._t0 = time.perf_counter()
        self._rid = uuid.uuid4().hex[:16]
        parsed = urlparse(self.path)
        path, qs = unquote(parsed.path), {k: v[0] for k, v in parse_qs(parsed.query).items()}
        user = self.user
        try:
            body = self._body() if method in ("POST", "PUT") else {}
            if path.startswith("/v1/") or path == "/v1":
                return self._openai(method, path, body, user)
            if not path.startswith("/api/"):
                return self._static(path)
            sensitive = method in ("POST", "PUT", "DELETE")
            if not rate_ok(user, self.client_address[0], sensitive):
                db.audit(user, "security.rate_limited", f"{method} {path} rid={self._rid}")
                return self._send(429, {"ok": False, "error_code": "rate_limited",
                                        "error": i18n.t("rate_limited", self.locale)},
                                  headers={"Retry-After": "60"})
            return self._api(method, path, qs, body, user)
        except OverflowError as e:
            return self._err(413, "payload_too_large", str(e))
        except PermissionError as e:
            return self._err(403, "forbidden", str(e))
        except FileNotFoundError as e:
            return self._err(404, "not_found", str(e))
        except security.PathEscape as e:
            db.audit(user, "security.path_escape_blocked", path)
            return self._err(403, "path_escape_blocked", str(e))
        except ValueError as e:
            return self._err(400, "bad_request", str(e))
        except Exception as e:
            return self._err(500, "internal", f"{type(e).__name__}: {e}")

    def _static(self, path):
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        try:
            target = security.safe_path(FRONTEND, rel)
        except security.PathEscape:
            return self._err(403, "path_escape_blocked", "path escapes frontend")
        if not target.is_file():
            if "." not in Path(rel).name and (FRONTEND / "index.html").is_file():
                target = FRONTEND / "index.html"  # SPA fallback
            else:
                return self._err(404, "not_found", f"frontend file not found: {rel} (frontend dir: {FRONTEND})")
        data, etag = _static_cached(target)
        if self.headers.get("If-None-Match") == etag:
            return self._send(304, b"", headers={"ETag": etag, "Cache-Control": "no-cache"})
        self._send(200, data, mimetypes.guess_type(target.name)[0] or "application/octet-stream",
                   {"ETag": etag, "Cache-Control": "no-cache"})

    def _api(self, method, path, qs, body, user):
        seg = [s for s in path.split("/") if s]  # ['api', ...]
        rest = seg[1:]

        if rest and rest[0] == "auth":
            return self._auth(method, rest, body)
        if os.environ.get("SABLE_REQUIRE_AUTH") == "1" and rest != ["health"] \
                and not auth.authenticate(self.session_token):
            return self._err(401, "login_required", "Sign in with your email to continue.")
        if user.startswith("g_") and method in ("POST", "PUT", "DELETE"):
            _guest_blocked = ("terminal", "providers", "connectors", "hooks", "permissions",
                              "android", "training", "prefs", "sable-next")
            if rest and (rest[0] in _guest_blocked or rest[:2] in
                         (["files", "write"], ["files", "upload"], ["files", "edit"], ["git", "commit"],
                          ["git", "init"], ["checkpoints", "rollback"], ["checkpoints", "restore"],
                          ["mcp", "servers"], ["runtime", "schedules"])):
                return self._err(403, "guest_limited",
                                 "وضع الضيف محدود: هذا الإجراء يحتاج حساباً بالإيميل. المحادثة والمهارات والأدوات المحلية متاحة لك.")
        if rest == ["health"] and method == "GET":
            return self._send(200, {"ok": True, "service": "sable-code-full", "edition": "browser, new UI",
                                    "version": "2.0.0", "python": sys.version.split()[0],
                                    "framework": "stdlib http.server (FastAPI unavailable)",
                                    "frontend_present": FRONTEND.exists(),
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
        if rest == ["agents"]:
            if method == "GET": return self._send(200, {"agents": agents.list_agents(user),
                "collaboration": agents.collaboration_plan([a["id"] for a in agents.BUILTIN[:3]])})
            if method == "POST": return self._send(201, agents.create_agent(user, body))
        if rest and rest[0] == "skills":
            return self._skills(method, rest, body, user)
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
            return self._send(200, connectors.handle_webhook(user, rest[1], body))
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
            return self._send(200, training.build_dataset(user, user_workspace(user)))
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
                    data = base64.b64decode(body["content_base64"])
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
                for k, v in items.items():
                    if re.search(r"(?i)api[_-]?key|token|secret|password", k):
                        return self._err(400, "secret_in_settings", "Secrets belong in Providers (encrypted/session-only), not settings.")
                    db.execute("INSERT INTO settings(user_id,key,value) VALUES(?,?,?) ON CONFLICT(user_id,key) DO UPDATE SET value=excluded.value",
                               (user, str(k), v if isinstance(v, str) else json.dumps(v)))
                db.audit(user, "settings.save", ",".join(items.keys()))
                return self._send(200, {"saved": list(items.keys())})
        if rest == ["approvals"]:
            if method == "POST":
                aid = db.execute("INSERT INTO approvals(user_id,action,detail,approved,created_at) VALUES(?,?,?,?,?)",
                                 (user, str(body.get("action", "")), security.redact(body.get("detail", "")),
                                  1 if body.get("approved") else 0, db.now()))
                db.audit(user, "approval.record", str(body.get("action", "")))
                return self._send(201, {"id": aid, "recorded": True})
            if method == "GET":
                return self._send(200, {"approvals": db.query("SELECT * FROM approvals WHERE user_id=? ORDER BY id DESC LIMIT 100", (user,)),
                                        "audit": db.query("SELECT * FROM audit_log WHERE user_id=? ORDER BY id DESC LIMIT 100", (user,))})
        return self._err(404, "not_found", f"no route {method} {path}")


    def _openai(self, method, path, body, user):
        """OpenAI-compatible surface: /v1/models, /v1/chat/completions."""
        if os.environ.get("SABLE_REQUIRE_AUTH") == "1" and not auth.authenticate(self.session_token):
            status, payload = global_api.openai_error(
                401, i18n.t("login_required", self.locale), code="login_required",
                err_type="authentication_error")
            return self._send(status, payload)
        if not rate_ok(user, self.client_address[0], method == "POST"):
            status, payload = global_api.openai_error(
                429, i18n.t("rate_limited", self.locale), code="rate_limited",
                err_type="rate_limit_error")
            return self._send(status, payload, headers={"Retry-After": "60"})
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
        ip = self.client_address[0]
        try:
            if rest == ["auth", "register"] and method == "POST":
                r = auth.register(body.get("email"), body.get("password"), ip)
                return self._send(201, {"ok": True, "user_id": r["user_id"], "email": r["email"]},
                                  headers=self._session_cookie(r["token"]))
            if rest == ["auth", "login"] and method == "POST":
                r = auth.login(body.get("email"), body.get("password"), ip)
                return self._send(200, {"ok": True, "user_id": r["user_id"], "email": r["email"]},
                                  headers=self._session_cookie(r["token"]))
            if rest == ["auth", "guest"] and method == "POST":
                r = auth.guest(ip)
                return self._send(200, {"ok": True, "user_id": r["user_id"], "guest": True,
                                        "limits": r["limits"]},
                                  headers=self._session_cookie(r["token"]))
            if rest == ["auth", "logout"] and method == "POST":
                auth.logout(self.session_token)
                return self._send(200, {"ok": True, "logged_out": True},
                                  headers={"Set-Cookie": "sable_session=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"})
            if rest == ["auth", "me"] and method == "GET":
                uid = auth.authenticate(self.session_token)
                if not uid: return self._err(401, "login_required", "Sign in with your email to continue.")
                return self._send(200, {"ok": True, **auth.me(uid)})
            if rest == ["auth", "password"] and method == "POST":
                uid = auth.authenticate(self.session_token)
                if not uid: return self._err(401, "login_required", "Sign in with your email to continue.")
                return self._send(200, {"ok": True, **auth.change_password(uid, body.get("old_password"), body.get("new_password"))})
        except auth.AuthError as e:
            return self._err(e.status, e.code, str(e))
        return self._err(404, "not_found", "auth route not found")

    def _skills(self, method, rest, body, user):
        if rest == ["skills"] and method == "GET": return self._send(200, skills.list_skills(user))
        if rest == ["skills"] and method == "POST": return self._send(201, skills.create(user, body))
        if rest == ["skills", "find"] and method == "POST":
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
                    return self._send(200, mcp_client.discover(user, sid))
                if rest[3] == "toggle" and method == "POST":
                    item = mcp_client.set_enabled(user, sid, bool(body.get("enabled", True)))
                    return self._send(200, item) if item else self._err(404, "not_found", "mcp server not found")
                if rest[3] == "call" and method == "POST":
                    return self._send(200, mcp_client.call_tool(user, sid, body.get("tool", ""),
                                                                body.get("arguments") or {}, bool(body.get("approved"))))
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
