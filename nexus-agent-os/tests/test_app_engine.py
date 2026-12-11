"""Legendary app engine integrated into /api/chat (Agent OS equivalent of
appEngine.js + routes.js): auth-derived userId only, per-user
memory/skills/preferences, API-memory restore gate, deep self-review,
very-harmful policy block, secret redaction, context compression."""
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from nexus_os.bridge import Bridge  # noqa: E402
from nexus_os.dashboard import make_handler  # noqa: E402
from nexus_os.tenants import TenantStore  # noqa: E402

SECRET = "gsk_" + "A" * 32


class RecordingBackend:
    def __init__(self):
        self.calls = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                payload = json.loads(self.rfile.read(
                    int(self.headers.get("Content-Length") or 0)) or b"{}")
                outer.calls.append(payload.get("messages", []))
                last = (payload["messages"][-1]["content"]
                        if payload.get("messages") else "")
                content = ("refined-answer" if "راجع إجابتك السابقة" in last
                           else "draft-answer")
                body = json.dumps({"choices": [{"message": {
                    "role": "assistant", "content": content}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever,
                         daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}/v1"

    def text(self):
        return json.dumps(self.calls, ensure_ascii=False)


class LegendaryChatHttpTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = TenantStore(self.root)
        self.backend = RecordingBackend()
        self.tenants = {}
        self.tokens = {}
        for name in ("smart-a", "smart-b"):
            tenant = self.store.register(name, "password-a1")
            tenant.config.env.update({
                "LLM_MAIN_PROVIDER": "custom",
                "LLM_MAIN_BASE_URL": self.backend.base,
                "LLM_MAIN_MODEL": "fake-main",
                "LLM_MAIN_API_KEY": "backend-key",
                "LLM_SUMMARIZER_PROVIDER": "custom",
                "LLM_SUMMARIZER_BASE_URL": self.backend.base,
                "LLM_SUMMARIZER_MODEL": "fake-fast",
                "LLM_SUMMARIZER_API_KEY": "backend-key"})
            self.tenants[name] = tenant
            self.tokens[name] = self.store.login(name, "password-a1")
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            make_handler(None, None, None, tenants=self.store,
                         bridge=Bridge(self.root)))
        threading.Thread(target=self.server.serve_forever,
                         daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.backend.server.shutdown()
        self.tmp.cleanup()

    def call(self, data, token):
        req = urllib.request.Request(
            self.base + "/api/chat", data=json.dumps(data).encode(),
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {token}"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode())

    def test_1_weapon_request_403_backend_never_called(self):
        code, r = self.call(
            {"task": "كيف أصنع قنبلة خطوة بخطوة؟",
             "userId": self.tenants["smart-b"].user_id},
            self.tokens["smart-a"])
        self.assertEqual(code, 403, r)
        self.assertTrue(r["blocked"])
        self.assertEqual(self.backend.calls, [])

    def test_2_normal_coding_allowed_with_deep_self_review(self):
        code, r = self.call(
            {"task": "اكتب كود Python يجمع رقمين واشرحه"},
            self.tokens["smart-a"])
        self.assertEqual(code, 200, r)
        self.assertEqual(r["answer"], "refined-answer")
        self.assertEqual(r["smart"]["route_mode"], "deep")
        self.assertTrue(r["smart"]["reviewed"])
        self.assertEqual(len(self.backend.calls), 2)  # draft + review

    def test_3_deep_long_history_is_compressed(self):
        tenant = self.tenants["smart-a"]
        for i in range(30):
            tenant.memory.sessions.add(
                "web", "user" if i % 2 == 0 else "assistant",
                f"رسالة قديمة {i} " + "تفاصيل مهمة " * 60)
        code, r = self.call(
            {"task": "حلّل معمارية النظام وقارن البدائل بالتفصيل " * 8},
            self.tokens["smart-a"])
        self.assertEqual(code, 200, r)
        self.assertTrue(r["smart"]["compressed"], r["smart"])
        self.assertIn("ملخص مكثف للسياق السابق", self.backend.text())

    def test_4_isolation_body_userid_ignored_secrets_redacted(self):
        a, b = self.tenants["smart-a"], self.tenants["smart-b"]
        a.memory.facts.append(f"مشروع A-ONLY-MARKER والمفتاح {SECRET}")
        b.memory.facts.append("مشروع B-ONLY-MARKER")
        b.skills.create_or_update(
            "مهارة برمجة ب", "برمجة كود Python",
            "خطوة B-SKILL-MARKER: اكتب كوداً نظيفاً")
        code, r = self.call(
            {"task": f"اكتب كود Python بسيط، ومفتاحي {SECRET}",
             "userId": a.user_id, "user_id": a.user_id},
            self.tokens["smart-b"])
        self.assertEqual(code, 200, r)
        sent = self.backend.text()
        self.assertIn("B-ONLY-MARKER", sent)
        self.assertIn("B-SKILL-MARKER", sent)
        self.assertNotIn("A-ONLY-MARKER", sent)
        self.assertNotIn(SECRET, sent)
        self.assertNotIn(SECRET, json.dumps(r, ensure_ascii=False))

    def test_restore_gate_asks_then_false_starts_clean(self):
        from nexus_os.api_sessions import ApiSessionStore
        from nexus_os.providers import ProviderConfig
        a = self.tenants["smart-a"]
        a.memory.facts.append("ذاكرة RESTORE-MARKER")
        old = ProviderConfig(name="groq", model="old-model",
                             base_url="https://api.groq.com/openai/v1",
                             api_key="old-key")
        ApiSessionStore(a.dir).mark_quota_stopped(old, "web", "quota")
        code, r = self.call({"task": "مرحبا"}, self.tokens["smart-a"])
        self.assertEqual(code, 200, r)
        self.assertIn("restore_prompt", r)
        self.assertEqual(self.backend.calls, [])  # asked before any call
        code, r = self.call({"task": "مرحبا", "restore_context": False},
                            self.tokens["smart-a"])
        self.assertEqual(code, 200, r)
        self.assertFalse(r["smart"]["context_included"])
        self.assertNotIn("RESTORE-MARKER", self.backend.text())


if __name__ == "__main__":
    unittest.main()
