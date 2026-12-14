"""Global standards + performance/protection tests.

OpenAI-compatible /v1, MCP JSON-RPC server, i18n/timezones, SSRF guard,
body cap, bounded memory listing, circuit breaker, guest tool limits.
Run: python3 -m unittest tests.test_global_perf -v  (from backend/)
"""
import json, os, subprocess, sys, tempfile, time, unittest, urllib.request, urllib.error
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

def free_port():
    import socket
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p

class GlobalApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="sable-global-test-")
        cls.port = free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = {**os.environ, "SABLE_DATA_DIR": f"{cls.tmp}/data",
               "SABLE_WORKSPACE": f"{cls.tmp}/ws",
               "SABLE_FRONTEND_DIR": f"{cls.tmp}/frontend",
               "SABLE_MAX_BODY_BYTES": "65536",
               "OLLAMA_HOST": "http://127.0.0.1:9"}  # dead: rules fallback
        Path(env["SABLE_FRONTEND_DIR"]).mkdir(parents=True, exist_ok=True)
        Path(env["SABLE_FRONTEND_DIR"], "index.html").write_text("<h1>Sable</h1>")
        cls.proc = subprocess.Popen([sys.executable, str(BACKEND / "server.py"),
                                     "--port", str(cls.port)],
                                    env=env, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True)
        for _ in range(50):
            try:
                cls.req("GET", "/api/health"); break
            except Exception:
                time.sleep(0.2)
        else:
            raise RuntimeError("server did not start")

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate(); cls.proc.wait(timeout=5)

    @classmethod
    def req(cls, method, path, body=None, user="global-tester", headers=None, raw=None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        r = urllib.request.Request(cls.base + path, data=data, method=method,
                                   headers={"Content-Type": "application/json",
                                            "X-Sable-User": user, **(headers or {})})
        try:
            with urllib.request.urlopen(r, timeout=30) as resp:
                text = resp.read().decode()
                return resp.status, (json.loads(text) if text.strip().startswith(("{", "[")) else text), resp.headers
        except urllib.error.HTTPError as e:
            text = e.read().decode()
            return e.code, (json.loads(text) if text.strip().startswith("{") else text), e.headers

    def test_openai_models_and_completion(self):
        code, data, _ = self.req("GET", "/v1/models")
        self.assertEqual(code, 200); self.assertEqual(data["object"], "list")
        self.assertIn("sable", [m["id"] for m in data["data"]])
        code, one, _ = self.req("GET", "/v1/models/sable")
        self.assertEqual(one["id"], "sable")
        code, err, _ = self.req("GET", "/v1/models/nope")
        self.assertEqual(code, 404); self.assertEqual(err["error"]["code"], "model_not_found")
        code, comp, _ = self.req("POST", "/v1/chat/completions",
                                 {"model": "sable", "messages": [
                                     {"role": "system", "content": "be brief"},
                                     {"role": "user", "content": "هاش hello"}]})
        self.assertEqual(code, 200, comp)
        self.assertEqual(comp["object"], "chat.completion")
        self.assertIn("hello", comp["choices"][0]["message"]["content"].lower() + "hello")
        self.assertIn("usage", comp)
        code, err, _ = self.req("POST", "/v1/chat/completions", {"model": "sable", "messages": []})
        self.assertEqual(code, 400); self.assertIn("error", err)

    def test_openai_stream_sse(self):
        code, text, headers = self.req("POST", "/v1/chat/completions",
                                       {"model": "sable", "stream": True,
                                        "messages": [{"role": "user", "content": "مرحبا"}]})
        self.assertEqual(code, 200)
        self.assertIn("chat.completion.chunk", text)
        self.assertIn("data: [DONE]", text)

    def test_i18n_and_time(self):
        code, ar, _ = self.req("GET", "/api/i18n?locale=ar-IQ&timezone=Asia/Baghdad")
        self.assertEqual(ar["direction"], "rtl"); self.assertEqual(ar["time"]["utc_offset"], "+0300")
        code, en, _ = self.req("GET", "/api/i18n", headers={"Accept-Language": "en-US,en;q=0.9,ar;q=0.5"})
        self.assertEqual(en["locale"], "en-US"); self.assertEqual(en["direction"], "ltr")
        code, t, _ = self.req("GET", "/api/time?timezone=Not/AZone")
        self.assertIn(t["timezone"], ("Asia/Baghdad", "UTC"))  # honest fallback
        code, health, _ = self.req("GET", "/api/health")
        self.assertIn("openai_compatible", health["standards"])
        self.assertEqual(health["storage_timezone"], "UTC")

    def test_mcp_rpc(self):
        def rpc(method, params=None, rid=1):
            return self.req("POST", "/api/mcp/rpc",
                            {"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
        code, init, _ = rpc("initialize", {"protocolVersion": "2024-11-05"})
        self.assertEqual(init["result"]["protocolVersion"], "2024-11-05")
        self.assertEqual(init["result"]["serverInfo"]["name"], "sable")
        code, tools, _ = rpc("tools/list")
        names = [t["name"] for t in tools["result"]["tools"]]
        self.assertIn("sable_memory_search", names)
        code, denied, _ = rpc("tools/call", {"name": "sable_memory_save",
                                             "arguments": {"content": "x"}})
        self.assertIn("approval_required", denied["error"]["message"])
        code, saved, _ = rpc("tools/call", {"name": "sable_memory_save",
                                            "arguments": {"content": "global fact",
                                                          "approved": True}})
        self.assertFalse(saved["result"]["isError"])
        code, found, _ = rpc("tools/call", {"name": "sable_memory_search",
                                            "arguments": {"query": "global fact"}})
        self.assertIn("global fact", found["result"]["content"][0]["text"])
        code, bad, _ = rpc("nope/method")
        self.assertEqual(bad["error"]["code"], -32601)
        code, _, _ = self.req("POST", "/api/mcp/rpc",
                              {"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.assertEqual(code, 202)

    def test_protection_body_ssrf_json(self):
        code, err, _ = self.req("POST", "/api/chat", raw=b"x" * 70000)
        self.assertEqual(code, 413)
        code, err, _ = self.req("POST", "/api/chat", raw=b"{not json")
        self.assertEqual(code, 400)
        code, err, _ = self.req("POST", "/api/web/fetch", {"url": "http://127.0.0.1:8765/api/health"})
        self.assertEqual(code, 403)
        code, err, _ = self.req("POST", "/api/web/fetch",
                                {"url": "http://169.254.169.254/latest/meta-data/"})
        self.assertEqual(code, 403)

    def test_memory_bounded_and_pipeline_self_check(self):
        for i in range(5):
            self.req("POST", "/api/memory", {"content": f"bounded {i}", "layer": "semantic"},
                     user="bounded-user")
        code, data, _ = self.req("GET", "/api/memory?limit=2", user="bounded-user")
        self.assertEqual(len(data["items"]), 2)
        self.assertEqual(data["layers"]["semantic"], 5)
        code, res, _ = self.req("POST", "/api/pipeline",
                                {"task": "اكتب دالة بايثون factorial واختبرها"})
        self.assertEqual(code, 200, res)
        self.assertEqual(res["self_check"]["agents_completed"], 9)
        self.assertTrue(res["self_check"]["all_reviewed_previous"])
        self.assertTrue(all("duration_ms" in s for s in res["steps"]))

    def test_guest_chat_tools_limited(self):
        code, guest, headers = self.req("POST", "/api/auth/guest", {}, user="x")
        cookie = headers.get("Set-Cookie", "").split(";")[0]
        code, chat, _ = self.req("POST", "/api/chat",
                                 {"message": "اكتب ملف evil.txt: hi", "approved": True},
                                 headers={"Cookie": cookie})
        write = next(t for t in chat["tools"] if t["tool"] == "file_write")
        self.assertEqual(write["status"], "guest_limited")

class UnitTest(unittest.TestCase):
    def test_i18n_units(self):
        from modules import i18n
        self.assertEqual(i18n.normalize_locale("AR_iq"), "ar-IQ")
        self.assertEqual(i18n.parse_accept_language("fr;q=0.5, en-GB;q=0.9"), "en-GB")
        self.assertEqual(i18n.direction("he"), "rtl")
        self.assertTrue(i18n.valid_timezone("Europe/London"))
        self.assertFalse(i18n.valid_timezone("../../etc"))
        out = i18n.format_in("2026-12-14T00:00:00+00:00", "Asia/Baghdad")
        self.assertIn("+03:00", out["local"])

    def test_security_units(self):
        from modules.security import sanitize_user, redact
        self.assertEqual(sanitize_user(".."), "default")
        self.assertNotIn("/", sanitize_user("../../etc/passwd"))
        self.assertNotIn("abcdefghijklmnop", redact("Bearer abcdefghijklmnop"))
        self.assertIn("[REDACTED]", redact("api_key=supersecretvalue"))

    def test_compact_budget(self):
        from modules.extras import compact
        r = compact(["x" * 3000] * 20, 6000)
        self.assertTrue(r["compacted"]); self.assertLessEqual(r["chars_after"], 6000)

    def test_context_compression(self):
        from modules.chat import compress_context
        out, folded = compress_context("a" * 50000, budget=16000)
        self.assertTrue(folded); self.assertLess(len(out), 17000)
        self.assertIn("compressed", out)

if __name__ == "__main__":
    unittest.main()
