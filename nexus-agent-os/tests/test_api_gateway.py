"""Smart API Gateway: system tokens (hashed/scoped/revocable), memory +
last-conversation injection, multi-model routing, tenant isolation,
OpenAI-compatible /v1 endpoints — verified against a recording fake
backend so injection is proven in the actual backend request."""
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from nexus_os import api_gateway as gw  # noqa: E402
from nexus_os.bridge import Bridge  # noqa: E402
from nexus_os.dashboard import make_handler  # noqa: E402
from nexus_os.tenants import TenantStore  # noqa: E402


class FakeBackend:
    """OpenAI-compatible recorder: echoes which markers it received."""

    def __init__(self):
        self.requests = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(
                    int(self.headers.get("Content-Length") or 0)) or b"{}")
                outer.requests.append({
                    "path": self.path, "body": body,
                    "auth": self.headers.get("Authorization")})
                text = json.dumps(body, ensure_ascii=False)
                answer = "backend-answer"
                for marker in ("SECRET-A-FACT", "SECRET-B-FACT",
                               "STYLE-A-MARKER", "LAST-TURN-MARKER"):
                    if marker in text:
                        answer += f" saw:{marker}"
                payload = json.dumps({"choices": [{"message": {
                    "role": "assistant", "content": answer}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(payload)

            def do_GET(self):
                payload = json.dumps({"data": [{"id": "fake-main"},
                                               {"id": "fake-fast"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(payload)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}/v1"

    def stop(self):
        self.server.shutdown()


class ApiGatewayTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = TenantStore(self.root)
        self.bridge = Bridge(self.root)
        self.a = self.store.register("gw-a", "password-a1")
        self.b = self.store.register("gw-b", "password-b1")
        self.backend = FakeBackend()
        for tenant, fact in ((self.a, "SECRET-A-FACT"),
                             (self.b, "SECRET-B-FACT")):
            tenant.memory.facts.write(f"- {fact}: معلومة خاصة")
            tenant.memory.user.write("- يفضل الرد القصير")
            tenant.config.env.update({
                "LLM_MAIN_PROVIDER": "custom",
                "LLM_MAIN_BASE_URL": self.backend.base,
                "LLM_MAIN_MODEL": "fake-main",
                "LLM_MAIN_API_KEY": "backend-key-never-shown",
                "LLM_SUMMARIZER_PROVIDER": "custom",
                "LLM_SUMMARIZER_BASE_URL": self.backend.base,
                "LLM_SUMMARIZER_MODEL": "fake-fast",
                "LLM_SUMMARIZER_API_KEY": "backend-key-never-shown",
            })
        # Last conversation point for A (must be auto-injected).
        self.a.memory.sessions.add("web", "user", "LAST-TURN-MARKER سؤال سابق")
        self.a.memory.sessions.add("web", "assistant", "جواب سابق")
        gw.GatewaySettings(self.a.dir).save(
            {"style": "STYLE-A-MARKER رد بالعراقي"})
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            make_handler(None, None, None, tenants=self.store,
                         bridge=self.bridge))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.backend.stop()
        self.tmp.cleanup()

    def call(self, path, data=None, token=None, raw=False):
        req = urllib.request.Request(
            self.base + path,
            data=json.dumps(data).encode() if data is not None else None,
            headers={"Content-Type": "application/json",
                     **({"Authorization": f"Bearer {token}"}
                        if token else {})},
            method="POST" if data is not None else "GET")
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                body = r.read().decode()
                return r.status, body if raw else json.loads(body)
        except urllib.error.HTTPError as e:
            body = e.read().decode()
            return e.code, body if raw else json.loads(body)

    def make_token(self, username="gw-a", password="password-a1", **kw):
        session = self.store.login(username, password)
        code, made = self.call("/api/gateway/tokens",
                               {"name": "ext-app", **kw}, token=session)
        self.assertEqual(code, 200, made)
        return session, made

    def test_token_hashed_scoped_and_shown_once(self):
        _, made = self.make_token()
        self.assertTrue(made["token"].startswith("nx_live_"))
        self.assertEqual(made["scopes"], ["chat", "models", "memory"])
        at_rest = (self.a.dir / "api_tokens.json").read_text()
        self.assertNotIn(made["token"], at_rest)
        audit = (self.a.dir / "audit.jsonl").read_text()
        self.assertNotIn(made["token"], audit)
        session = self.store.login("gw-a", "password-a1")
        _, listing = self.call("/api/gateway", token=session)
        self.assertNotIn(made["token"], json.dumps(listing))
        self.assertEqual(listing["tokens"][0]["state"], "active")
        # B sees none of A's tokens.
        session_b = self.store.login("gw-b", "password-b1")
        _, listing_b = self.call("/api/gateway", token=session_b)
        self.assertEqual(listing_b["tokens"], [])

    def test_gateway_call_injects_memory_style_and_last_turn(self):
        _, made = self.make_token()
        code, out = self.call("/v1/chat/completions", {
            "model": "nexus-main",
            "messages": [{"role": "user", "content": "شنو تتذكر عني؟"}]},
            token=made["token"])
        self.assertEqual(code, 200, out)
        answer = out["choices"][0]["message"]["content"]
        # Backend actually received A's memory + style + last turn.
        self.assertIn("saw:SECRET-A-FACT", answer)
        self.assertIn("saw:STYLE-A-MARKER", answer)
        self.assertIn("saw:LAST-TURN-MARKER", answer)
        self.assertNotIn("SECRET-B-FACT", answer)
        self.assertGreater(out["nexus"]["injected_memory_chars"], 0)
        self.assertGreaterEqual(out["nexus"]["injected_history"], 2)
        self.assertEqual(out["model"], "fake-main")
        # Provider key went to backend server-side, never to the client.
        self.assertEqual(self.backend.requests[-1]["auth"],
                         "Bearer backend-key-never-shown")
        self.assertNotIn("backend-key-never-shown", json.dumps(out))
        self.assertNotIn(made["token"], json.dumps(out))
        # Turn stored: next call continues from this point.
        history = self.a.memory.sessions.history("web", limit=10)
        self.assertTrue(any("شنو تتذكر" in c for _, c in history))

    def test_cross_user_isolation_and_models(self):
        _, made_a = self.make_token()
        _, made_b = self.make_token("gw-b", "password-b1")
        code, out = self.call("/v1/chat/completions", {
            "model": "nexus-main",
            "messages": [{"role": "user", "content": "ذاكرتي؟"}]},
            token=made_b["token"])
        self.assertEqual(code, 200, out)
        answer = out["choices"][0]["message"]["content"]
        self.assertIn("saw:SECRET-B-FACT", answer)
        self.assertNotIn("SECRET-A-FACT", answer)
        self.assertNotIn("STYLE-A-MARKER", answer)
        # Models list: virtual + configured, scope enforced.
        code, models = self.call("/v1/models", token=made_a["token"])
        self.assertEqual(code, 200)
        ids = [m["id"] for m in models["data"]]
        for expected in ("nexus-auto", "nexus-main", "nexus-fast",
                         "fake-main", "fake-fast"):
            self.assertIn(expected, ids)
        _, chat_only = self.make_token(scopes=["chat"])
        code, err = self.call("/v1/models", token=chat_only["token"])
        self.assertEqual(code, 403)
        self.assertEqual(err["error"]["code"], "insufficient_scope")
        # No memory scope -> no injection.
        code, out = self.call("/v1/chat/completions", {
            "model": "nexus-main",
            "messages": [{"role": "user", "content": "هلا"}]},
            token=chat_only["token"])
        self.assertEqual(code, 200, out)
        self.assertNotIn("SECRET-A-FACT",
                         out["choices"][0]["message"]["content"])
        self.assertEqual(out["nexus"]["injected_memory_chars"], 0)

    def test_routing_auto_and_explicit_model(self):
        _, made = self.make_token()
        # Simple -> fast slot; complex -> main slot; explicit -> swapped.
        _, simple = self.call("/v1/chat/completions", {
            "model": "nexus-auto",
            "messages": [{"role": "user", "content": "مرحبا"}]},
            token=made["token"])
        self.assertEqual(simple["model"], "fake-fast")
        self.assertEqual(simple["nexus"]["route"]["tier"], "fast")
        _, complex_ = self.call("/v1/chat/completions", {
            "model": "nexus-auto",
            "messages": [{"role": "user", "content":
                          "صمم معمارية مشروع برمجة وراجع الكود وحلل الأخطاء"}]},
            token=made["token"])
        self.assertEqual(complex_["model"], "fake-main")
        _, explicit = self.call("/v1/chat/completions", {
            "model": "some-other-model",
            "messages": [{"role": "user", "content": "هلا"}]},
            token=made["token"])
        self.assertEqual(explicit["model"], "some-other-model")
        self.assertEqual(self.backend.requests[-1]["body"]["model"],
                         "some-other-model")

    def test_revoked_expired_and_bad_tokens_rejected(self):
        session, made = self.make_token()
        # B cannot revoke A's token even knowing its id.
        session_b = self.store.login("gw-b", "password-b1")
        _, out = self.call("/api/gateway/tokens/revoke",
                           {"id": made["id"]}, token=session_b)
        self.assertEqual(out["revoked"], 0)
        code, _ = self.call("/v1/models", token=made["token"])
        self.assertEqual(code, 200)
        # Owner revokes -> immediately dead everywhere.
        _, out = self.call("/api/gateway/tokens/revoke",
                           {"id": made["id"]}, token=session)
        self.assertEqual(out["revoked"], 1)
        code, err = self.call("/v1/chat/completions", {
            "messages": [{"role": "user", "content": "هلا"}]},
            token=made["token"])
        self.assertEqual(code, 401)
        self.assertEqual(err["error"]["code"], "invalid_api_key")
        code, _ = self.call("/v1/models", token="nx_live_bogus-token-value")
        self.assertEqual(code, 401)
        code, _ = self.call("/v1/models")  # no token at all
        self.assertEqual(code, 401)
        # Expired token refused.
        store = gw.TokenStore(self.a.dir)
        exp = store.create("short", expires_days=1)
        data = json.loads((self.a.dir / "api_tokens.json").read_text())
        for rec in data["tokens"]:
            if rec["id"] == exp["id"]:
                rec["expires"] = time.time() - 1
        (self.a.dir / "api_tokens.json").write_text(json.dumps(data))
        self.assertIsNone(store.authenticate(exp["token"]))
        self.assertEqual(store.list()[-1]["state"], "expired")

    def test_settings_programmable_and_stream(self):
        session, made = self.make_token()
        code, saved = self.call("/api/gateway/settings", {
            "style": "STYLE-A-MARKER أسلوب جديد", "routing": "main",
            "inject_history": False}, token=session)
        self.assertEqual(code, 200, saved)
        self.assertFalse(saved["settings"]["inject_history"])
        # Settings persist on disk in the user's own dir.
        on_disk = json.loads((self.a.dir / "gateway.json").read_text())
        self.assertIn("أسلوب جديد", on_disk["style"])
        code, body = self.call("/v1/chat/completions", {
            "stream": True,
            "messages": [{"role": "user", "content": "هلا"}]},
            token=made["token"], raw=True)
        self.assertEqual(code, 200)
        self.assertIn("chat.completion.chunk", body)
        self.assertIn("[DONE]", body)
        # History injection off -> last turn not sent this time.
        sent = json.dumps(self.backend.requests[-1]["body"],
                          ensure_ascii=False)
        self.assertNotIn("LAST-TURN-MARKER", sent)
        self.assertIn("SECRET-A-FACT", sent)  # memory still injected

    def test_agent_scope_gate(self):
        _, made = self.make_token()  # no agent scope
        code, err = self.call("/v1/chat/completions", {
            "model": "nexus-agent",
            "messages": [{"role": "user", "content": "احسب 6*7"}]},
            token=made["token"])
        self.assertEqual(code, 403)
        self.assertEqual(err["error"]["code"], "insufficient_scope")


if __name__ == "__main__":
    unittest.main()
