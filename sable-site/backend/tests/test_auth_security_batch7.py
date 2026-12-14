"""Batch 7 (2026-12-14): login reliability + site protection, live attacks.

Confirmed holes fixed here:
- Keep-alive handler reuse kept a cached auth_uid across requests on one
  socket: login appeared not to stick, logout appeared not to work.
- Account lockout was global after 5 fails: an attacker could lock the
  victim out from anywhere, and locked-vs-unknown (429 vs 401)
  enumerated registered emails. Now per IP+email (identical for ghost
  emails) + a 20-fail global threshold for distributed stuffing.
- Unbounded concurrent scrypt (~128MB + ~1s each): login burst = OOM.
- Change-password killed the current session with no new cookie and had
  no old-password throttle; guest change-password was a confusing 401.
- Session for a deleted user returned 500 (me() -> None unpack).
- Guest cookie Max-Age was 7 days for a 24h session; guest accounts /
  expired sessions were never pruned on a long-running server.
- Rate limits keyed by user: minting guests / rotating X-Sable-User
  reset them. Guests/anon now share one bucket per IP.
- No logout/account UI (guest was stuck as guest), session expiry
  mid-use never reopened the login gate, double-submit raced.
- Service worker cached any GET incl. /v1 (per-user data on shared
  devices); static served dotfiles via SPA fallback and accepted POST;
  HEAD was 501 HTML; Server header leaked Python version; unauthenticated
  /api/health fingerprinted version/python/db in require-auth mode.
- CSRF check ignored Sec-Fetch-Site; no opt-in Host allowlist
  (DNS-rebinding); login/register kept the previous session alive.

Run: python3 -m unittest tests.test_auth_security_batch7 -v (from backend/)
"""
import http.client, json, os, sqlite3, subprocess, sys, tempfile, time
import unittest, urllib.error, urllib.request, uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("OLLAMA_HOST", "http://127.0.0.1:9")
os.environ.pop("SABLE_SECRET", None)
os.environ.pop("SABLE_REQUIRE_AUTH", None)

import server  # noqa: E402
from modules import auth, db, security  # noqa: E402

PW = "correct-horse-battery-9"
PORT, PORT_HOSTS = 8918, 8919


def start_server(port, extra_env):
    tmp = tempfile.mkdtemp(prefix="sable-b7-")
    env = {**os.environ, "SABLE_DATA_DIR": f"{tmp}/data",
           "SABLE_WORKSPACE": f"{tmp}/ws",
           "SABLE_FRONTEND_DIR": str(BACKEND.parent / "frontend"),
           "OLLAMA_HOST": "http://127.0.0.1:9", **extra_env}
    env.pop("SABLE_ALLOW_EXEC", None)
    proc = subprocess.Popen(
        [sys.executable, str(BACKEND / "server.py"), "--port", str(port)],
        env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for _ in range(80):
        try:
            req(port, "GET", "/api/health")
            return proc, tmp
        except Exception:
            time.sleep(0.2)
    raise RuntimeError(f"server on {port} did not start")


def req(port, method, path, body=None, headers=None, raw=None):
    h = {"Content-Type": "application/json", **(headers or {})}
    data = raw if raw is not None else (
        json.dumps(body).encode() if body is not None else None)
    r = urllib.request.Request(f"http://127.0.0.1:{port}" + path,
                               method=method, headers=h, data=data)
    try:
        with urllib.request.urlopen(r, timeout=60) as resp:
            payload = resp.read()
            try:
                j = json.loads(payload or b"{}")
            except Exception:
                j = {"_text": payload.decode("utf-8", "replace")}
            return resp.status, j, resp.headers
    except urllib.error.HTTPError as e:
        payload = e.read()
        try:
            j = json.loads(payload or b"{}")
        except Exception:
            j = {"_text": payload.decode("utf-8", "replace")}
        return e.code, j, e.headers


class LiveAuthTest(unittest.TestCase):
    _ip_seq = 0

    @classmethod
    def setUpClass(cls):
        cls.proc, cls.tmp = start_server(PORT, {
            "SABLE_REQUIRE_AUTH": "1", "SABLE_TRUST_PROXY": "1"})

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(timeout=5)

    def setUp(self):
        LiveAuthTest._ip_seq += 1
        self.ip = f"10.7.{LiveAuthTest._ip_seq}.1"
        self.tag = uuid.uuid4().hex[:8]

    def call(self, method, path, body=None, cookie=None, ip=None, headers=None):
        h = {"X-Forwarded-For": ip or self.ip, **(headers or {})}
        if cookie:
            h["Cookie"] = cookie
        return req(PORT, method, path, body, h)

    def register(self, email=None, ip=None):
        email = email or f"u-{self.tag}@example.com"
        code, j, h = self.call("POST", "/api/auth/register",
                               {"email": email, "password": PW}, ip=ip)
        self.assertEqual(code, 201, j)
        return email, h["Set-Cookie"].split(";")[0], h["Set-Cookie"]

    # --- login reliability ---
    def test_keepalive_login_logout_same_socket(self):
        """Regression: cached auth_uid across keep-alive requests."""
        conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=60)
        email = f"ka-{self.tag}@example.com"

        def raw(method, path, body=None, cookie=None):
            h = {"Content-Type": "application/json",
                 "X-Forwarded-For": self.ip}
            if cookie:
                h["Cookie"] = cookie
            conn.request(method, path,
                         json.dumps(body) if body is not None else None, h)
            r = conn.getresponse()
            data = r.read()
            return r.status, json.loads(data or b"{}"), r.getheader("Set-Cookie", "")

        self.assertEqual(raw("GET", "/api/auth/me")[0], 401)
        code, j, ck = raw("POST", "/api/auth/register",
                          {"email": email, "password": PW})
        self.assertEqual(code, 201, j)
        cookie = ck.split(";")[0]
        code, j, _ = raw("GET", "/api/auth/me", cookie=cookie)
        self.assertEqual((code, j.get("email")), (200, email), j)
        self.assertEqual(raw("POST", "/api/auth/logout", {}, cookie)[0], 200)
        self.assertEqual(raw("GET", "/api/auth/me", cookie=cookie)[0], 401)
        conn.close()

    def test_cookie_flags_and_guest_max_age(self):
        _, _, ck = self.register()
        for flag in ("HttpOnly", "SameSite=Strict", "Path=/", "Max-Age=604800"):
            self.assertIn(flag, ck)
        code, j, h = self.call("POST", "/api/auth/guest", {})
        self.assertEqual(code, 200, j)
        self.assertIn("Max-Age=86400", h["Set-Cookie"])  # guest session is 24h
        self.assertIn("SameSite=Strict", h["Set-Cookie"])

    def test_login_rotates_and_revokes_previous_session(self):
        email, cookie_a, _ = self.register()
        code, j, h = self.call("POST", "/api/auth/login",
                               {"email": email, "password": PW}, cookie=cookie_a)
        self.assertEqual(code, 200, j)
        cookie_b = h["Set-Cookie"].split(";")[0]
        self.assertNotEqual(cookie_a, cookie_b)
        self.assertEqual(self.call("GET", "/api/auth/me", cookie=cookie_a)[0], 401)
        self.assertEqual(self.call("GET", "/api/auth/me", cookie=cookie_b)[0], 200)

    def test_bearer_session_and_header_spoof(self):
        email, cookie, _ = self.register()
        token = cookie.split("=", 1)[1]
        code, j, _ = self.call("GET", "/api/auth/me",
                               headers={"Authorization": f"Bearer {token}"})
        self.assertEqual((code, j.get("email")), (200, email))
        code, j, _ = self.call("GET", "/api/auth/me", cookie=cookie,
                               headers={"X-Sable-User": "u_attacker"})
        self.assertEqual(j.get("email"), email)
        self.assertEqual(self.call(
            "GET", "/api/memory", headers={"X-Sable-User": "u_attacker"})[0], 401)

    # --- lockout: no enumeration, no victim lockout, global backstop ---
    def test_lockout_per_ip_no_enumeration_no_victim_lock(self):
        email, _, _ = self.register()
        ghost = f"ghost-{self.tag}@example.com"
        attacker = "10.9.0.2"
        for _ in range(5):
            self.assertEqual(self.call("POST", "/api/auth/login",
                {"email": email, "password": "wrong-password-1"}, ip=attacker)[0], 401)
            self.assertEqual(self.call("POST", "/api/auth/login",
                {"email": ghost, "password": "wrong-password-1"}, ip=attacker)[0], 401)
        # Identical locked answer for real and ghost (no enumeration)...
        c1, j1, _ = self.call("POST", "/api/auth/login",
                              {"email": email, "password": PW}, ip=attacker)
        c2, j2, _ = self.call("POST", "/api/auth/login",
                              {"email": ghost, "password": PW}, ip=attacker)
        self.assertEqual((c1, j1.get("error_code")), (429, "locked"))
        self.assertEqual((c2, j2.get("error_code")), (429, "locked"))
        # ...and the victim still logs in from their own IP.
        code, j, _ = self.call("POST", "/api/auth/login",
                               {"email": email, "password": PW}, ip="10.9.0.3")
        self.assertEqual(code, 200, j)

    def test_global_lock_after_20_distributed_fails(self):
        email, _, _ = self.register()

        def fail(i):
            return self.call("POST", "/api/auth/login",
                             {"email": email, "password": "wrong-password-1"},
                             ip=f"10.8.{i % 5}.1")[0]
        with ThreadPoolExecutor(max_workers=5) as ex:
            codes = list(ex.map(fail, range(20)))
        self.assertTrue(all(c == 401 for c in codes), codes)
        code, j, _ = self.call("POST", "/api/auth/login",
                               {"email": email, "password": PW}, ip="10.8.99.1")
        self.assertEqual((code, j.get("error_code")), (429, "locked"), j)

    def test_register_clears_pre_lock(self):
        email = f"pre-{self.tag}@example.com"
        for _ in range(5):
            self.call("POST", "/api/auth/login",
                      {"email": email, "password": "wrong-password-1"})
        self.assertEqual(self.call("POST", "/api/auth/login",
                                   {"email": email, "password": PW})[0], 429)
        self.register(email)
        code, j, _ = self.call("POST", "/api/auth/login",
                               {"email": email, "password": PW})
        self.assertEqual(code, 200, j)

    def test_parallel_login_burst_bounded_no_500(self):
        def attempt(i):
            return self.call("POST", "/api/auth/login",
                             {"email": f"burst{i}-{self.tag}@example.com",
                              "password": "wrong-password-1"},
                             ip=f"10.6.{i}.1")[0]
        with ThreadPoolExecutor(max_workers=8) as ex:
            codes = list(ex.map(attempt, range(8)))
        self.assertTrue(all(c == 401 for c in codes), codes)

    # --- change password ---
    def test_change_password_rotates_current_revokes_others(self):
        email, cookie_a, _ = self.register()
        code, j, h = self.call("POST", "/api/auth/login",
                               {"email": email, "password": PW}, ip="10.5.0.9")
        cookie_other = h["Set-Cookie"].split(";")[0]
        code, j, h = self.call("POST", "/api/auth/password",
                               {"old_password": PW,
                                "new_password": "new-strong-pass-42"},
                               cookie=cookie_a)
        self.assertEqual(code, 200, j)
        self.assertTrue(j.get("sessions_revoked"))
        cookie_new = h["Set-Cookie"].split(";")[0]
        self.assertEqual(self.call("GET", "/api/auth/me", cookie=cookie_new)[0], 200)
        self.assertEqual(self.call("GET", "/api/auth/me", cookie=cookie_a)[0], 401)
        self.assertEqual(self.call("GET", "/api/auth/me", cookie=cookie_other)[0], 401)
        self.assertEqual(self.call("POST", "/api/auth/login",
                                   {"email": email, "password": PW})[0], 401)
        self.assertEqual(self.call("POST", "/api/auth/login",
                                   {"email": email,
                                    "password": "new-strong-pass-42"})[0], 200)

    def test_guest_limits_and_guest_password_change(self):
        code, j, h = self.call("POST", "/api/auth/guest", {})
        guest = h["Set-Cookie"].split(";")[0]
        self.assertEqual(self.call("GET", "/api/auth/me", cookie=guest)[1].get("guest"), True)
        for path, body in (("/api/terminal", {"command": "ls", "approved": True}),
                           ("/api/providers", {"type": "custom"}),
                           ("/api/files/write", {"path": "x", "content": "y"}),
                           ("/api/git/pr", {}),
                           ("/api/auth/password", {"old_password": "x",
                                                   "new_password": "new-strong-pass-42"})):
            code, j, _ = self.call("POST", path, body, cookie=guest)
            self.assertEqual(code, 403, (path, j))
            # terminal in cloud mode is cloud_exec_disabled first; both
            # are hard 403 blocks for guests.
            self.assertIn(j.get("error_code"),
                          ("guest_limited", "cloud_exec_disabled"), (path, j))
        # Guest-safe surface still works (no login problem for guests).
        code, j, _ = self.call("POST", "/api/math/run",
                               {"op": "evaluate", "expr": "2+3"}, cookie=guest)
        self.assertEqual(code, 200, j)

    # --- session lifecycle edges ---
    def test_deleted_user_and_idle_session_401_not_500(self):
        email, cookie, _ = self.register()
        conn = sqlite3.connect(f"{self.tmp}/data/sable.db")
        conn.execute("DELETE FROM auth_users WHERE email=?", (email,))
        conn.commit(); conn.close()
        self.assertEqual(self.call("GET", "/api/auth/me", cookie=cookie)[0], 401)
        email2, cookie2, _ = self.register(f"idle-{self.tag}@example.com")
        conn = sqlite3.connect(f"{self.tmp}/data/sable.db")
        conn.execute("UPDATE auth_sessions SET last_seen=? WHERE user_id="
                     "(SELECT id FROM auth_users WHERE email=?)",
                     (time.time() - 25 * 3600, email2))
        conn.commit(); conn.close()
        self.assertEqual(self.call("GET", "/api/auth/me", cookie=cookie2)[0], 401)

    def test_bad_input_types_never_500(self):
        cases = [
            ("/api/auth/register", {"email": 123, "password": PW}),
            ("/api/auth/register", {"email": f"x-{self.tag}@example.com",
                                    "password": ["list"]}),
            ("/api/auth/register", {"email": None, "password": None}),
            ("/api/auth/login", {"email": ["a"], "password": PW}),
            ("/api/auth/login", {"email": f"x-{self.tag}@example.com",
                                 "password": "y" * 300}),
            ("/api/auth/register", {"email": f"w-{self.tag}@example.com",
                                    "password": "Password12345"}),
            ("/api/auth/register", {"email": f"w2-{self.tag}@example.com",
                                    "password": "aaaaaaaaaaaa"}),
        ]
        for path, body in cases:
            code, j, _ = self.call("POST", path, body)
            self.assertIn(code, (400, 401), (path, body, j))
        code, j, _ = req(PORT, "POST", "/api/auth/login",
                         headers={"X-Forwarded-For": self.ip}, raw=b"{not json")
        self.assertEqual(code, 400, j)
        code, j, _ = req(PORT, "POST", "/api/auth/login",
                         headers={"X-Forwarded-For": self.ip},
                         raw=b'{"email":"' + b"a" * 20000 + b'"}')
        self.assertEqual(code, 413, j)

    # --- site protection ---
    def test_csrf_origin_and_sec_fetch(self):
        code, j, _ = self.call("POST", "/api/auth/guest", {},
                               headers={"Origin": "https://evil.example"})
        self.assertEqual((code, j.get("error_code")), (403, "csrf_blocked"))
        code, j, _ = self.call("POST", "/api/auth/guest", {},
                               headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual((code, j.get("error_code")), (403, "csrf_blocked"))
        code, j, _ = self.call("POST", "/api/auth/guest", {},
                               headers={"Sec-Fetch-Site": "same-origin",
                                        "Origin": f"http://127.0.0.1:{PORT}",
                                        "Host": f"127.0.0.1:{PORT}"})
        self.assertEqual(code, 200, j)

    def test_static_dotfiles_methods_head_and_headers(self):
        for path in ("/.env", "/.git/config", "/vendor/../.env"):
            code, j, _ = self.call("GET", path)
            self.assertIn(code, (403, 404), (path, code))
        self.assertEqual(self.call("POST", "/index.html", {})[0], 405)
        conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=30)
        conn.request("HEAD", "/", headers={"X-Forwarded-For": self.ip})
        r = conn.getresponse(); body = r.read()
        self.assertEqual(r.status, 200)
        self.assertEqual(body, b"")
        self.assertEqual(r.getheader("Server"), "Sable")
        self.assertNotIn("Python", r.getheader("Server") or "")
        conn.close()
        code, j, h = self.call("GET", "/")
        self.assertEqual(code, 200)
        self.assertIn("frame-ancestors 'none'", h["Content-Security-Policy"])
        self.assertEqual(h["Cross-Origin-Resource-Policy"], "same-origin")
        self.assertEqual(h["X-Content-Type-Options"], "nosniff")
        self.assertEqual(h["X-Frame-Options"], "DENY")

    def test_health_minimal_unauth_full_auth(self):
        code, j, _ = self.call("GET", "/api/health")
        self.assertEqual(code, 200)
        self.assertTrue(j["auth_required"])
        for leaked in ("python", "version", "db", "framework", "frontend_present"):
            self.assertNotIn(leaked, j)
        _, cookie, _ = self.register()
        code, j, _ = self.call("GET", "/api/health", cookie=cookie)
        self.assertIn("db", j)

    def test_cors_no_wildcard_in_require_auth(self):
        code, j, h = self.call("GET", "/api/health",
                               headers={"Origin": "https://evil.example"})
        self.assertNotEqual(h.get("Access-Control-Allow-Origin"), "*")
        self.assertIsNone(h.get("Access-Control-Allow-Origin"))


class HostAllowlistTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.proc, cls.tmp = start_server(PORT_HOSTS, {
            "SABLE_REQUIRE_AUTH": "1", "SABLE_ALLOWED_HOSTS": "127.0.0.1"})

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(timeout=5)

    def test_host_allowlist_blocks_rebinding_name(self):
        code, j, _ = req(PORT_HOSTS, "GET", "/api/health",
                         headers={"Host": "evil.example"})
        self.assertEqual((code, j.get("error_code")), (403, "host_blocked"))
        code, j, _ = req(PORT_HOSTS, "GET", "/api/health",
                         headers={"Host": f"127.0.0.1:{PORT_HOSTS}"})
        self.assertEqual(code, 200, j)


class UnitTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sable-b7-unit-"))
        security.init_secret(self.tmp)
        db.init(self.tmp)

    def test_prune_expired_guests_only(self):
        now = time.time()
        db.execute("INSERT INTO auth_users(id,email,pw_hash,created_at,failed_count,locked_until) VALUES(?,?,?,?,0,0)",
                   ("guest-old", "guest-old@guest.sable.invalid", "x", now - 90000))
        db.execute("INSERT INTO auth_users(id,email,pw_hash,created_at,failed_count,locked_until) VALUES(?,?,?,?,0,0)",
                   ("guest-live", "guest-live@guest.sable.invalid", "x", now))
        db.execute("INSERT INTO auth_users(id,email,pw_hash,created_at,failed_count,locked_until) VALUES(?,?,?,?,0,0)",
                   ("real1", "real@example.com", "x", now - 90000))
        db.execute("INSERT INTO memory_items(user_id,title,content,tags,created_at,updated_at)"
                   " VALUES('g_guest-old','t','c','','','')")
        counts = auth.prune_expired(force=True)
        self.assertEqual(counts["guests"], 1, counts)
        ids = [r["id"] for r in db.query("SELECT id FROM auth_users ORDER BY id")]
        self.assertEqual(ids, ["guest-live", "real1"])
        self.assertEqual(db.query("SELECT * FROM memory_items"), [])

    def test_verify_rejects_tampered_scrypt_params(self):
        import base64
        salt = base64.b64encode(b"0" * 16).decode()
        h = base64.b64encode(b"0" * 32).decode()
        for params in ("n=1073741824,r=8,p=1", "n=131071,r=8,p=1",
                       "n=131072,r=999,p=1", "n=2,r=8,p=1"):
            self.assertFalse(auth.verify_password(
                PW, f"scrypt${params}${salt}${h}"), params)

    def test_guest_rate_bucket_shared_per_ip(self):
        server._RATE.clear()
        ip = "10.99.0.1"
        for i in range(server.RATE_SENSITIVE):
            self.assertTrue(server.rate_ok(f"g_guest-{i}", ip, True))
        # A freshly minted guest from the same IP gets no new allowance.
        self.assertFalse(server.rate_ok("g_guest-fresh", ip, True))
        # A registered user from that IP keeps their own bucket.
        self.assertTrue(server.rate_ok("u_real", ip, True))
        server._RATE.clear()

    def test_frontend_logout_gate_and_sw(self):
        fe = BACKEND.parent / "frontend"
        app = (fe / "app.js").read_text()
        self.assertIn("/api/auth/logout", app)
        self.assertIn("showAuthGate", app)
        self.assertIn('id="accountBtn"', (fe / "index.html").read_text())
        sw = (fe / "sw.js").read_text()
        self.assertIn("STATIC.includes", sw)
        self.assertNotIn('includes("/api/")', sw)


if __name__ == "__main__":
    unittest.main()
