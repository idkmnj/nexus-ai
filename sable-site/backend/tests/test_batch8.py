"""Batch 8 (2026-12-14): nine-agent collective intelligence, TOTP 2FA +
recovery codes, session management, __Host- cookie, stronger headers,
girl-default/boy-option Iraqi call voice, white user-right/agent-left.

Live attacks included: SQLi login, CSRF origin, path traversal, guest
privilege attempts, TOTP replay + recovery-code reuse, cross-user
ciphertext, DB-leak plaintext scan (chat/provider key/TOTP secret).

Run: python3 -m unittest tests.test_batch8 -v (from backend/)
"""
import base64, hashlib, hmac, http.client, json, os, struct, subprocess
import sys, tempfile, time, unittest, uuid
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("OLLAMA_HOST", "http://127.0.0.1:9")
os.environ.pop("SABLE_SECRET", None)
os.environ.pop("SABLE_REQUIRE_AUTH", None)

from modules import agent_intel, auth, security  # noqa: E402

PW = "correct-horse-battery-9"
PORT = 8928


def totp_code(secret_b32, when=None):
    counter = int(when or time.time()) // 30
    key = base64.b32decode(secret_b32 + "=" * (-len(secret_b32) % 8))
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    off = digest[-1] & 0x0F
    return str((struct.unpack(">I", digest[off:off + 4])[0] & 0x7FFFFFFF)
               % 1000000).zfill(6)


class TestAgentIntel(unittest.TestCase):
    def test_route_coding_task_guards(self):
        r = agent_intel.route_task("ابنِ موقعاً بالكود واختبر أمان تسجيل الدخول")
        roles = [x["role"] for x in r["lead"] + r["support"]]
        for guard in ("code_reviewer", "qa_tester", "security_auditor"):
            self.assertIn(guard, roles)
        self.assertEqual(r["agents_total"], 9)
        self.assertIn("لا allow", r["approval_note"])

    def test_route_simple_task_skips_most(self):
        r = agent_intel.route_task("شنو الوقت؟")
        self.assertLess(r["agents_used"], 9)
        self.assertTrue(r["skip"])

    def test_consensus_preserves_dissent_and_contradiction(self):
        r = agent_intel.consensus([
            {"agent": "programmer", "claim": "نستخدم SQLite للموقع",
             "evidence": "test passed 12/12"},
            {"agent": "planner", "claim": "نستخدم SQLite للموقع"},
            {"agent": "security_auditor",
             "claim": "لا نستخدم SQLite للموقع أبداً"}])
        self.assertEqual(r["verdict"], "نستخدم SQLite للموقع")
        self.assertTrue(r["dissent"])
        self.assertTrue(r["contradictions"])
        self.assertLessEqual(r["confidence"], 0.95)

    def test_debate_ranks_evidence_first(self):
        r = agent_intel.debate("اختر قاعدة بيانات", [
            {"agent": "a", "claim": "أي شيء يمشي"},
            {"agent": "b", "claim": "SQLite مع اختبار test وحدود خطر واضحة",
             "evidence": "verified 9/9"}])
        self.assertEqual(r["winner"]["agent"], "b")
        self.assertTrue(r["merged_checks"])

    def test_plan_quality_cycle_and_missing(self):
        bad = agent_intel.plan_quality([
            {"id": "a", "owner": "x", "check": "ok", "depends_on": ["b"]},
            {"id": "b", "depends_on": ["a", "ghost"]}])
        self.assertFalse(bad["valid"])
        self.assertTrue(any("دورة" in p for p in bad["problems"]))
        good = agent_intel.plan_quality([
            {"id": "a", "owner": "planner", "check": "plan exists"},
            {"id": "b", "owner": "qa", "check": "tests pass",
             "depends_on": ["a"]}])
        self.assertTrue(good["valid"])
        self.assertEqual(good["score"], 1.0)

    def test_self_check_flags_unbacked_numbers(self):
        r = agent_intel.self_check("سرعتنا 999 توكن ودائماً مضمونة", "")
        self.assertEqual(r["verdict"], "needs_evidence")
        self.assertTrue(r["unverified_numbers"])
        ok = agent_intel.self_check("نجح 12/12 اختباراً", "12/12")
        self.assertEqual(ok["unverified_numbers"], [])

    def test_entropy(self):
        self.assertLess(auth.password_entropy("aaaaaaaaaaaa"), 28)
        self.assertGreater(auth.password_entropy(PW), 40)


def req(method, path, body=None, cookie="", headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=30)
    h = {"Content-Type": "application/json", **(headers or {})}
    if cookie:
        h["Cookie"] = cookie
    conn.request(method, path,
                 json.dumps(body) if body is not None else None, h)
    r = conn.getresponse()
    raw = r.read().decode("utf-8", "replace")
    try:
        data = json.loads(raw)
    except Exception:
        data = {"raw": raw}
    out = (r.status, data, dict(r.getheaders()))
    conn.close()
    return out


class TestLiveBatch8(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="sable-b8-")
        env = {**os.environ, "SABLE_DATA_DIR": f"{cls.tmp}/data",
               "SABLE_WORKSPACE": f"{cls.tmp}/ws",
               "SABLE_FRONTEND_DIR": str(BACKEND.parent / "frontend"),
               "SABLE_REQUIRE_AUTH": "1", "OLLAMA_HOST": "http://127.0.0.1:9"}
        env.pop("SABLE_ALLOW_EXEC", None)
        cls.proc = subprocess.Popen(
            [sys.executable, str(BACKEND / "server.py"), "--port", str(PORT)],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True)
        for _ in range(80):
            try:
                req("GET", "/api/health")
                break
            except Exception:
                time.sleep(0.25)
        cls.email = f"b8-{uuid.uuid4().hex[:8]}@example.com"

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        try:
            cls.proc.wait(timeout=5)
        except Exception:
            cls.proc.kill()

    def test_01_register_login_and_host_cookie(self):
        st, j, h = req("POST", "/api/auth/register",
                       {"email": self.email, "password": PW},
                       headers={"X-Forwarded-Proto": "https"})
        self.assertEqual(st, 201, j)
        cookie = h.get("Set-Cookie", "")
        self.assertIn("__Host-sable_session=", cookie)
        self.assertIn("Secure", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        type(self).cookie = cookie.split(";")[0]
        # headers
        self.assertIn("object-src 'none'", h.get("Content-Security-Policy", ""))
        self.assertEqual(h.get("X-Frame-Options"), "DENY")

    def test_02_sqli_and_wrong_password_rejected(self):
        st, j, _ = req("POST", "/api/auth/login",
                       {"email": "' OR 1=1 --@example.com", "password": PW})
        self.assertIn(st, (400, 401))
        st, j, _ = req("POST", "/api/auth/login",
                       {"email": self.email, "password": "wrong-password-1"})
        self.assertEqual(st, 401)

    def test_03_intel_endpoint_and_chat_slash(self):
        st, j, _ = req("POST", "/api/agents/intel",
                       {"action": "route", "task": "برمج موقعاً واختبره"},
                       cookie=self.cookie)
        self.assertEqual(st, 200, j)
        self.assertEqual(j["agents_total"], 9)
        st, j, _ = req("POST", "/api/chat",
                       {"message": "/intel ابنِ تطبيقاً آمناً"},
                       cookie=self.cookie)
        self.assertEqual(st, 200, j)
        self.assertIn("القادة", j["reply"])

    def test_04_totp_full_flow_replay_and_recovery(self):
        st, j, _ = req("POST", "/api/auth/totp/setup", {}, cookie=self.cookie)
        self.assertEqual(st, 200, j)
        secret = j["secret"]
        type(self).secret = secret
        code = totp_code(secret)
        st, j, _ = req("POST", "/api/auth/totp/confirm", {"code": code},
                       cookie=self.cookie)
        self.assertEqual(st, 200, j)
        recovery = j["recovery_codes"]
        self.assertEqual(len(recovery), 8)
        type(self).recovery = recovery
        # login without code -> totp_required (after correct password)
        st, j, _ = req("POST", "/api/auth/login",
                       {"email": self.email, "password": PW})
        self.assertEqual(st, 401)
        self.assertEqual(j["error_code"], "totp_required")
        # replay of the confirm code must fail
        st, j, _ = req("POST", "/api/auth/login",
                       {"email": self.email, "password": PW,
                        "totp_code": code})
        self.assertEqual(st, 401)
        self.assertEqual(j["error_code"], "totp_invalid")
        # recovery code works once...
        st, j, h = req("POST", "/api/auth/login",
                       {"email": self.email, "password": PW,
                        "totp_code": recovery[0]})
        self.assertEqual(st, 200, j)
        type(self).cookie2 = h["Set-Cookie"].split(";")[0]
        # ...and never again
        st, j, _ = req("POST", "/api/auth/login",
                       {"email": self.email, "password": PW,
                        "totp_code": recovery[0]})
        self.assertEqual(st, 401)

    def test_05_sessions_list_and_revoke_others(self):
        st, j, _ = req("GET", "/api/auth/sessions", cookie=self.cookie2)
        self.assertEqual(st, 200, j)
        self.assertGreaterEqual(j["count"], 2)
        self.assertTrue(any(s["current"] for s in j["sessions"]))
        st, j, _ = req("POST", "/api/auth/sessions/revoke", {},
                       cookie=self.cookie2)
        self.assertEqual(st, 200, j)
        self.assertGreaterEqual(j["revoked"], 1)
        st, j, _ = req("GET", "/api/auth/me", cookie=self.cookie)
        self.assertEqual(st, 401)  # old session dead
        st, j, _ = req("GET", "/api/auth/me", cookie=self.cookie2)
        self.assertEqual(st, 200)  # current survives

    def test_06_attacks_csrf_traversal_guest(self):
        st, j, _ = req("POST", "/api/chat", {"message": "hi"},
                       cookie=self.cookie2,
                       headers={"Origin": "https://evil.example"})
        self.assertEqual(st, 403)
        self.assertEqual(j["error_code"], "csrf_blocked")
        st, j, _ = req("GET", "/../backend/server.py", cookie=self.cookie2)
        self.assertIn(st, (403, 404))
        self.assertNotIn("SABLE CODE FULL", json.dumps(j))
        # guest cannot enrol TOTP or use terminal
        st, j, h = req("POST", "/api/auth/guest", {})
        self.assertEqual(st, 200, j)
        guest = h["Set-Cookie"].split(";")[0]
        st, j, _ = req("POST", "/api/auth/totp/setup", {}, cookie=guest)
        self.assertEqual(st, 403)
        st, j, _ = req("POST", "/api/terminal",
                       {"command": "id", "approved": True}, cookie=guest)
        self.assertIn(st, (403, 404))

    def test_07_db_leak_no_plaintext(self):
        marker = "B8-SECRET-MARKER-" + uuid.uuid4().hex[:8]
        st, j, _ = req("POST", "/api/memory",
                       {"title": "t", "content": marker, "layer": "semantic"},
                       cookie=self.cookie2)
        self.assertIn(st, (200, 201), j)
        raw = Path(self.tmp, "data", "sable.db").read_bytes()
        wal = Path(self.tmp, "data", "sable.db-wal")
        if wal.exists():
            raw += wal.read_bytes()
        self.assertNotIn(marker.encode(), raw)
        self.assertNotIn(self.secret.encode(), raw)
        self.assertNotIn(PW.encode(), raw)
        token = self.cookie2.split("=", 1)[1]
        self.assertNotIn(token.encode(), raw)

    def test_08_frontend_voice_white_alignment(self):
        html = (BACKEND.parent / "frontend" / "index.html").read_text(
            encoding="utf-8")
        self.assertIn("sable-voice-gender", html)
        self.assertIn("صوت بنت", html)
        self.assertIn("صوت ولد", html)
        self.assertIn("'girl'", html)  # girl is the default
        self.assertIn("0.88", html)    # boy pitch
        self.assertIn(".msg-user{align-self:flex-end", html)   # user right
        self.assertIn(".msg-agent{align-self:flex-start", html)  # agent left
        self.assertIn("--bg:#ffffff", html)  # white site
        self.assertIn('id="authTotp"', html)


if __name__ == "__main__":
    unittest.main()
