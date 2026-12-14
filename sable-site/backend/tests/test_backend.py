"""SABLE AGENT V2 backend tests: real server on ephemeral port, mock model
servers for routing (API -> Colab -> Ollama), MCP stdio test server, Android
companion cycle, 9-agent pipeline with real QA execution.
Run: python3 -m unittest tests.test_backend -v   (from backend/)"""
import json, os, subprocess, sys, tempfile, threading, time, unittest, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent

def free_port():
    import socket
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p

class MockModel(BaseHTTPRequestHandler):
    """OpenAI-compatible + Ollama mock; behavior via class attrs."""
    mode = "ok"; label = "mock"
    def log_message(self, *a): pass
    def _json(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
    def do_GET(self):
        if self.path.endswith("/models"):
            if self.headers.get("Authorization") != "Bearer test-token":
                return self._json(401, {"error": "bad token"})
            return self._json(200, {"data": [{"id": "qwen3:14b"}]})
        if self.path.endswith("/api/tags"):
            return self._json(200, {"models": [{"name": "qwen2.5:1.5b"}, {"name": "qwen2.5-coder:3b"}]})
        return self._json(404, {})
    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0); self.rfile.read(length)
        if type(self).mode == "fail":
            return self._json(500, {"error": "mock failure"})
        if self.path.endswith("/api/chat"):
            return self._json(200, {"message": {"content": f"reply-from-{type(self).label}"},
                                    "prompt_eval_count": 3, "eval_count": 4})
        return self._json(200, {"choices": [{"message": {"content": f"reply-from-{type(self).label}"}}],
                                "usage": {"prompt_tokens": 5, "completion_tokens": 6}})

def start_mock(label, mode="ok"):
    cls = type(f"Mock_{label}", (MockModel,), {"label": label, "mode": mode})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), cls)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"

MCP_SERVER = '''
import json, sys
for line in sys.stdin:
    msg = json.loads(line)
    if "id" not in msg: continue
    if msg["method"] == "initialize":
        result = {"protocolVersion": "2024-11-05", "capabilities": {}, "serverInfo": {"name": "sable-test-mcp", "version": "1.0"}}
    elif msg["method"] == "tools/list":
        result = {"tools": [{"name": "echo", "description": "Echo text", "inputSchema": {"type": "object"}}]}
    elif msg["method"] == "tools/call":
        result = {"content": [{"type": "text", "text": "echo:" + str(msg["params"]["arguments"].get("text", ""))}]}
    else:
        result = {}
    print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}), flush=True)
'''

class BackendTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="sable-v2-test-")
        cls.port = free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.ollama_srv, cls.ollama_url = start_mock("ollama")
        env = {**os.environ, "SABLE_DATA_DIR": f"{cls.tmp}/data", "SABLE_WORKSPACE": f"{cls.tmp}/ws",
               "OLLAMA_HOST": cls.ollama_url, "SABLE_FRONTEND_DIR": f"{cls.tmp}/frontend"}
        Path(env["SABLE_FRONTEND_DIR"]).mkdir(parents=True, exist_ok=True)
        Path(env["SABLE_FRONTEND_DIR"], "index.html").write_text("<h1>Sable</h1>")
        cls.proc = subprocess.Popen([sys.executable, str(BACKEND / "server.py"), "--port", str(cls.port)],
                                    env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        for _ in range(50):
            try:
                cls.req("GET", "/api/health"); break
            except Exception: time.sleep(0.2)
        else:
            raise RuntimeError("server did not start: " + cls.proc.stdout.read())

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate(); cls.proc.wait(timeout=5); cls.ollama_srv.shutdown()

    @classmethod
    def req(cls, method, path, body=None, user="tester", headers=None):
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(cls.base + urllib.request.quote(path, safe="/?=&"), data=data, method=method,
                                   headers={"Content-Type": "application/json", "X-Sable-User": user, **(headers or {})})
        try:
            with urllib.request.urlopen(r, timeout=30) as resp:
                raw = resp.read().decode()
                return resp.status, (json.loads(raw) if raw.strip().startswith(("{", "[")) else raw)
        except urllib.error.HTTPError as e:
            raw = e.read().decode()
            return e.code, (json.loads(raw) if raw.strip().startswith("{") else raw)

    def test_01_health_and_frontend(self):
        code, data = self.req("GET", "/api/health")
        self.assertEqual(code, 200); self.assertTrue(data["ok"]); self.assertEqual(data["service"], "sable-code-full")
        code, html = self.req("GET", "/")
        self.assertIn("Sable", html)
        code, _ = self.req("GET", "/../server.py")
        self.assertIn(code, (403, 404))

    def test_02_agents_seven_and_custom(self):
        code, data = self.req("GET", "/api/agents")
        names = [a["name"] for a in data["agents"]]
        for n in ["Planner", "Python Developer", "Web Researcher", "Code Reviewer",
                  "File Manager", "Android Assistant", "General Assistant"]:
            self.assertIn(n, names)
        code, _ = self.req("POST", "/api/agents", {"name": "My Agent", "role": "helper"})
        self.assertEqual(code, 201)

    def test_03_memory_layers_isolation(self):
        code, item = self.req("POST", "/api/memory", {"content": "العراق قوي بالهندسة", "layer": "semantic"})
        self.assertEqual(code, 201)
        code, data = self.req("GET", "/api/memory?q=العراق")
        self.assertTrue(any("العراق" in i["content"] for i in data["items"]))
        self.assertIn("semantic", data["layers"])
        code, other = self.req("GET", "/api/memory?q=العراق", user="someone-else")
        self.assertEqual(other["items"], [])
        code, upd = self.req("PUT", f"/api/memory/{item['id']}", {"content": "updated fact"})
        self.assertEqual(upd["content"], "updated fact")
        code, _ = self.req("DELETE", f"/api/memory/{item['id']}")
        self.assertEqual(code, 200)

    def test_04_skills_local_external_blocked(self):
        code, skill = self.req("POST", "/api/skills", {"name": "my-skill", "instructions": "be precise"})
        self.assertEqual(code, 201)
        code, imp = self.req("POST", "/api/skills", {"import": {"name": "imported-skill", "description": "x"}})
        self.assertEqual(code, 201)
        code, data = self.req("GET", "/api/skills")
        self.assertTrue(data["external_meta"]["registry_found"], data["external_meta"])
        self.assertGreaterEqual(len(data["external"]), 18)
        self.assertEqual(data["rules"]["max_active_per_task"], 3)
        ext = next(e for e in data["external"] if not e["blocked"])
        code, denied = self.req("POST", "/api/skills/external/activate", {"name": ext["name"], "enabled": True})
        self.assertEqual(code, 403)  # approval required
        code, ok = self.req("POST", "/api/skills/external/activate",
                            {"name": ext["name"], "enabled": True, "approved": True})
        self.assertEqual(code, 200); self.assertTrue(ok["enabled"])
        code, upd = self.req("PUT", f"/api/skills/{skill['id']}", {"enabled": False})
        self.assertFalse(upd["enabled"])
        code, _ = self.req("DELETE", f"/api/skills/{skill['id']}")
        self.assertEqual(code, 200)

    def test_05_files_and_traversal(self):
        code, _ = self.req("POST", "/api/files/write", {"path": "notes/a.txt", "content": "hello sable", "approved": True})
        self.assertEqual(code, 200)
        code, data = self.req("GET", "/api/files?path=notes/a.txt")
        self.assertEqual(data["content"], "hello sable")
        code, _ = self.req("GET", "/api/files?path=../../etc/passwd")
        self.assertEqual(code, 403)
        code, _ = self.req("POST", "/api/files/write", {"path": "../escape.txt", "content": "x"})
        self.assertEqual(code, 403)
        import base64
        code, _ = self.req("POST", "/api/files/upload",
                           {"path": "up.bin", "approved": True, "content_base64": base64.b64encode(b"abc").decode()})
        self.assertEqual(code, 200)
        code, raw = self.req("GET", "/api/files/download?path=up.bin")
        self.assertEqual(raw, "abc")

    def test_06_terminal_approval(self):
        code, denied = self.req("POST", "/api/terminal", {"command": "echo hi", "approved": False})
        self.assertEqual(code, 403); self.assertEqual(denied["error_code"], "approval_required")
        code, ok = self.req("POST", "/api/terminal", {"command": "echo hi-sable", "approved": True})
        self.assertEqual(code, 200); self.assertIn("hi-sable", ok["output"])
        code, blocked = self.req("POST", "/api/terminal", {"command": "cat ../../etc/passwd", "approved": True})
        self.assertEqual(code, 403)
        code, blocked = self.req("POST", "/api/terminal", {"command": "sudo ls", "approved": True})
        self.assertEqual(code, 403)

    def test_07_providers_colab_first_session_only(self):
        code, data = self.req("GET", "/api/providers", user="prov-user")
        self.assertEqual(data["catalog"][0]["type"], "colab")
        self.assertEqual(data["catalog"][0]["example_model"], "qwen3:14b")
        types = [c["type"] for c in data["catalog"]]
        for t in ["ollama", "openai", "anthropic", "gemini", "openrouter", "groq", "deepseek", "mistral", "openai-compatible"]:
            self.assertIn(t, types)
        code, res = self.req("POST", "/api/providers/test", {"type": "openai"}, user="prov-user")
        self.assertFalse(res["ok"]); self.assertEqual(res["error_code"], "no_key")
        code, res = self.req("POST", "/api/providers/test", {"type": "colab"}, user="prov-user")
        self.assertFalse(res["ok"]); self.assertIn("مؤقت", res["error"] + res.get("note", ""))

    def test_08_routing_api_then_colab_then_ollama_fallback(self):
        user = "routing-user"
        api_srv, api_url = start_mock("api", mode="fail")       # API brain fails
        colab_srv, colab_url = start_mock("colab", mode="fail") # Colab dead/failing
        try:
            self.req("POST", "/api/providers", {"type": "openai-compatible", "name": "myapi",
                                                "base_url": api_url + "/v1", "model": "m1", "api_key": "sk-test"}, user=user)
            code, saved = self.req("POST", "/api/providers",
                                   {"type": "colab", "base_url": colab_url, "token": "test-token"}, user=user)
            self.assertTrue(saved["session_only"])
            code, status = self.req("GET", "/api/engine/status", user=user)
            self.assertEqual(status["routing_order"][0], "api (user key)")
            self.assertTrue(status["api"]["configured"]); self.assertTrue(status["ollama"]["running"])
            self.assertIn("qwen2.5-coder:3b", status["ollama"]["models"])
            # chat: API fails -> Colab fails -> Ollama answers, reasons in routing
            code, chat = self.req("POST", "/api/chat", {"message": "hello", "agent": "general-assistant"}, user=user)
            self.assertEqual(code, 200)
            self.assertEqual(chat["reply"], "reply-from-ollama")
            engines = [(r["engine"], r["status"]) for r in chat["routing"]]
            self.assertEqual(engines, [("myapi", "failed"), ("colab", "failed"), ("ollama", "ok")], engines)
            # colab token must not be on disk anywhere in data dir
            for p in Path(self.tmp, "data").rglob("*"):
                if p.is_file():
                    self.assertNotIn(b"test-token", p.read_bytes(), f"colab token leaked to {p}")
        finally:
            api_srv.shutdown(); colab_srv.shutdown()

    def test_09_colab_test_real_probe(self):
        colab_srv, colab_url = start_mock("colab")
        try:
            self.req("POST", "/api/providers", {"type": "colab", "base_url": colab_url, "token": "test-token"}, user="colab-user")
            code, res = self.req("POST", "/api/providers/test", {"type": "colab"}, user="colab-user")
            self.assertTrue(res["ok"], res); self.assertIn("qwen3:14b", res["models"])
            code, status = self.req("GET", "/api/engine/status", user="colab-user")
            self.assertEqual(status["colab"]["state"], "alive")
        finally:
            colab_srv.shutdown()
        # explicit re-probe refreshes the 15s status cache, then status must be honest
        self.req("POST", "/api/providers/test", {"type": "colab"}, user="colab-user")
        code, status = self.req("GET", "/api/engine/status", user="colab-user")
        self.assertEqual(status["colab"]["state"], "dead")  # tunnel died -> honest
        self.assertEqual(status["active_engine"], "ollama")  # instant fallback engine

    def test_10_chat_tools_and_sse(self):
        code, chat = self.req("POST", "/api/chat", {"message": "تذكر أن مشروعنا اسمه Sable"})
        self.assertTrue(any(t["tool"] == "memory_save" for t in chat["tools"]))
        code, chat = self.req("POST", "/api/chat", {"message": "اكتب ملف hello.txt: مرحبا"})
        self.assertTrue(any(t["tool"] == "file_write" for t in chat["tools"]))
        req = urllib.request.Request(self.base + "/api/chat/stream",
                                     data=json.dumps({"message": "hi"}).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "X-Sable-User": "tester"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read().decode()
        self.assertIn("event: plan", body); self.assertIn("event: done", body)

    def test_11_pipeline_nine_agents_real_qa(self):
        code, res = self.req("POST", "/api/pipeline", {"task": "اكتب دالة بايثون factorial لحساب المضروب وراجعها واختبرها"})
        self.assertEqual(code, 200, res)
        self.assertEqual([s["agent"] for s in res["steps"]],
                         ["planner", "researcher", "executor", "programmer", "code_reviewer",
                          "security_auditor", "qa_tester", "memory_skills", "coordinator"])
        self.assertTrue(all(s["review_of_previous"] for s in res["steps"]))
        self.assertEqual(res["qa_status"], "done")
        qa = next(s for s in res["steps"] if s["agent"] == "qa_tester")
        self.assertIn("exit=0", qa["summary"])
        sol = Path(self.tmp, "ws", "tester", res["files_dir"], "solution.py")  # per-user workspace
        self.assertTrue(sol.exists()); self.assertIn("def factorial", sol.read_text())

    def test_12_mcp_discover_and_call_approval(self):
        script = Path(self.tmp, "mcp_test_server.py"); script.write_text(MCP_SERVER)
        code, srv = self.req("POST", "/api/mcp/servers",
                             {"name": "test-mcp", "approved": True, "command": sys.executable, "args": [str(script)]})
        self.assertEqual(code, 201)
        code, disc = self.req("POST", f"/api/mcp/servers/{srv['id']}/discover", {})
        self.assertEqual(code, 200, disc)
        self.assertEqual([t["name"] for t in disc["tools"]], ["echo"])
        code, denied = self.req("POST", f"/api/mcp/servers/{srv['id']}/call",
                                {"tool": "echo", "arguments": {"text": "hi"}, "approved": False})
        self.assertEqual(code, 403)
        code, called = self.req("POST", f"/api/mcp/servers/{srv['id']}/call",
                                {"tool": "echo", "arguments": {"text": "hi"}, "approved": True})
        self.assertEqual(code, 200, called)
        self.assertIn("echo:hi", json.dumps(called))
        code, toggled = self.req("POST", f"/api/mcp/servers/{srv['id']}/toggle", {"enabled": False})
        self.assertFalse(toggled["enabled"])

    def test_13_runtime_tasks_and_schedule(self):
        code, task = self.req("POST", "/api/runtime/tasks", {"type": "echo", "payload": {"message": "ping"}})
        self.assertEqual(code, 201)
        for _ in range(25):
            code, got = self.req("GET", f"/api/runtime/tasks/{task['id']}")
            if got["status"] == "done": break
            time.sleep(0.2)
        self.assertEqual(got["status"], "done"); self.assertEqual(got["result"]["echo"], "ping")
        code, sched = self.req("POST", "/api/runtime/schedules",
                               {"type": "echo", "approved": True, "payload": {"message": "scheduled"}, "interval_seconds": 3600})
        self.assertEqual(code, 201)
        code, lst = self.req("GET", "/api/runtime/schedules")
        self.assertTrue(lst["schedules"])

    def test_14_android_companion_cycle(self):
        user = "android-user"
        code, denied = self.req("POST", "/api/android/command", {"command": "get_battery", "approved": False}, user=user)
        self.assertEqual(code, 403)
        code, reg = self.req("POST", "/api/android/register", {"device_id": "phone-1", "name": "POCO"}, user=user)
        self.assertEqual(code, 201); token = reg["pairing_token"]
        code, cmd = self.req("POST", "/api/android/command",
                             {"command": "get_battery", "reason": "user asked", "device_id": "phone-1", "approved": True}, user=user)
        self.assertEqual(code, 201); self.assertEqual(cmd["status"], "pending")
        code, unauth = self.req("GET", "/api/android/pending?device_id=phone-1", user=user)
        self.assertEqual(code, 401)
        auth = {"Authorization": f"Bearer {token}", "X-Device-Id": "phone-1"}
        code, pending = self.req("GET", "/api/android/pending?device_id=phone-1", user=user, headers=auth)
        self.assertEqual(code, 200)
        self.assertEqual([c["id"] for c in pending["commands"]], [cmd["id"]])
        self.assertIn("expires_at", pending["commands"][0])
        code, result = self.req("POST", "/api/android/result",
                                {"id": cmd["id"], "device_id": "phone-1", "status": "done",
                                 "exit_code": 0, "output": "battery 87%"}, user=user, headers=auth)
        self.assertEqual(code, 200); self.assertEqual(result["status"], "done")
        code, status = self.req("GET", "/api/android/status", user=user)
        self.assertTrue(status["companion_connected"])
        self.assertEqual(status["commands"][0]["output"], "battery 87%")

    def test_15_connectors_no_token_honest_and_webhook(self):
        code, st = self.req("GET", "/api/connectors/telegram")
        self.assertEqual(st["status"], "no_token"); self.assertFalse(st["configured"])
        self.req("POST", "/api/connectors/telegram", {"allowed_ids": ["111"], "approved": True})
        code, denied = self.req("POST", "/api/webhooks/telegram",
                                {"message": {"from": {"id": 999}, "chat": {"id": 999}, "text": "/status"}})
        self.assertTrue(denied.get("ignored"))
        code, ok = self.req("POST", "/api/webhooks/telegram",
                            {"message": {"from": {"id": 111}, "chat": {"id": 111}, "text": "/status"}})
        self.assertTrue(ok["ok"]); self.assertEqual(ok["delivery"], "not_sent_no_token")
        code, ok = self.req("POST", "/api/webhooks/telegram",
                            {"message": {"from": {"id": 111}, "chat": {"id": 111}, "text": "/newtask hello"}})
        self.assertTrue(ok["ok"]); self.assertIn("queued", ok["reply"])
        for name in ("discord", "slack", "whatsapp"):
            code, st = self.req("GET", f"/api/connectors/{name}")
            self.assertEqual(st["status"], "no_token")

    def test_16_settings_approvals_no_secrets(self):
        code, _ = self.req("POST", "/api/settings", {"theme": "dark"})
        self.assertEqual(code, 200)
        code, data = self.req("GET", "/api/settings")
        self.assertEqual(data["settings"]["theme"], "dark")
        code, denied = self.req("POST", "/api/settings", {"api_key": "sk-nope"})
        self.assertEqual(code, 400)
        code, rec = self.req("POST", "/api/approvals", {"action": "test", "detail": "ok", "approved": True})
        self.assertEqual(code, 201)
        code, lst = self.req("GET", "/api/approvals")
        self.assertTrue(lst["approvals"]); self.assertTrue(lst["audit"])

    def test_17_permissions_rules_modes(self):
        user = "perm-user"
        code, denied = self.req("POST", "/api/permissions",
                                {"rules": {"allow": ["Bash(echo *)"], "ask": [], "deny": ["Bash(python3 *)"]}},
                                user=user)
        self.assertEqual(code, 403)  # changing rules needs approval
        code, st = self.req("POST", "/api/permissions",
                            {"approved": True,
                             "rules": {"allow": ["Bash(echo *)"], "ask": [], "deny": ["Bash(python3 *)"]}},
                            user=user)
        self.assertEqual(code, 200, st)
        # allow rule: echo runs without per-call approval
        code, ok = self.req("POST", "/api/terminal", {"command": "echo allowed-by-rule"}, user=user)
        self.assertEqual(code, 200, ok); self.assertIn("allowed-by-rule", ok["output"])
        # deny beats approval
        code, blocked = self.req("POST", "/api/terminal",
                                 {"command": "python3 -c pass", "approved": True}, user=user)
        self.assertEqual(code, 403); self.assertEqual(blocked["error_code"], "permission_denied")
        # plan mode: shell denied even when approved
        code, blocked = self.req("POST", "/api/terminal",
                                 {"command": "echo hi", "approved": True, "mode": "plan"}, user=user)
        self.assertEqual(code, 403)
        # evaluate endpoint: deny > ask > allow
        self.req("POST", "/api/permissions",
                 {"approved": True, "rules": {"allow": ["Bash(echo *)"], "ask": ["Bash(echo hi*)"],
                                               "deny": ["Bash(echo hi sable)"]}}, user=user)
        code, ev = self.req("POST", "/api/permissions/evaluate",
                            {"tool": "Bash", "value": "echo hi sable"}, user=user)
        self.assertEqual(ev["decision"], "deny")
        code, ev = self.req("POST", "/api/permissions/evaluate",
                            {"tool": "Bash", "value": "echo hi there"}, user=user)
        self.assertEqual(ev["decision"], "ask")

    def test_18_hooks_block_and_run(self):
        user = "hook-user"
        code, _ = self.req("POST", "/api/hooks",
                           {"hooks": {"PreToolUse": [{"matcher": "Bash", "command": "false"}]}}, user=user)
        self.assertEqual(code, 403)  # configuring hooks needs approval
        code, res = self.req("POST", "/api/hooks",
                             {"approved": True,
                              "hooks": {"PreToolUse": [{"matcher": "Bash", "command": "false"}]}}, user=user)
        self.assertEqual(code, 200, res)
        code, blocked = self.req("POST", "/api/terminal",
                                 {"command": "echo hi", "approved": True}, user=user)
        self.assertEqual(code, 403); self.assertEqual(blocked["error_code"], "hook_blocked")
        # hook that only matches Write does not block Bash
        self.req("POST", "/api/hooks",
                 {"approved": True,
                  "hooks": {"PreToolUse": [{"matcher": "Write", "command": "false"}],
                            "PostToolUse": [{"matcher": "Bash", "command": "echo hook-ran"}]}}, user=user)
        code, ok = self.req("POST", "/api/terminal", {"command": "echo hi", "approved": True}, user=user)
        self.assertEqual(code, 200, ok)
        self.assertTrue(any("hook-ran" in h.get("output", "") for h in ok["hooks"]))

    def test_19_project_context_checkpoints_diff(self):
        user = "proj-user"
        code, init = self.req("POST", "/api/project/init", {}, user=user)
        self.assertEqual(code, 200, init)
        code, ctx = self.req("GET", "/api/project/context", user=user)
        self.assertIn("SABLE.md", ctx["files"])
        # slash /context and /plan are deterministic and read-only
        code, chat = self.req("POST", "/api/chat", {"message": "/context"}, user=user)
        self.assertIn("SABLE.md", chat["reply"])
        code, chat = self.req("POST", "/api/chat", {"message": "/plan اكتب ملف x.txt: hi"}, user=user)
        self.assertEqual(chat["tools"], []); self.assertIn("قراءة فقط", chat["reply"])
        self.assertFalse(Path(self.tmp, "ws", "x.txt").exists())
        # diff preview writes nothing; write creates checkpoint; restore rewinds
        self.req("POST", "/api/files/write", {"path": "doc.txt", "content": "v1\n", "approved": True}, user=user)
        code, d = self.req("POST", "/api/files/diff", {"path": "doc.txt", "content": "v2\n"}, user=user)
        self.assertEqual((d["added"], d["removed"]), (1, 1))
        code, w = self.req("POST", "/api/files/write", {"path": "doc.txt", "content": "v2\n", "approved": True}, user=user)
        self.assertTrue(w["checkpoint_id"])
        code, lst = self.req("GET", "/api/checkpoints", user=user)
        self.assertTrue(any(c["id"] == w["checkpoint_id"] for c in lst["checkpoints"]))
        code, _ = self.req("POST", "/api/checkpoints/restore", {"id": w["checkpoint_id"]}, user=user)
        self.assertEqual(code, 403)  # restore needs approval
        code, r = self.req("POST", "/api/checkpoints/restore",
                           {"id": w["checkpoint_id"], "approved": True}, user=user)
        self.assertEqual(code, 200, r)
        code, f = self.req("GET", "/api/files?path=doc.txt", user=user)
        self.assertEqual(f["content"], "v1\n")
        # auto memory: remember -> .sable/memory/MEMORY.md + loaded in context
        code, chat = self.req("POST", "/api/chat", {"message": "تذكر أن لون المشروع برتقالي"}, user=user)
        self.assertTrue(any(t.get("auto_memory") for t in chat["tools"]))
        code, ctx = self.req("GET", "/api/project/context", user=user)
        self.assertIn(".sable/memory/MEMORY.md", ctx["files"])
        self.assertIn("برتقالي", ctx["context"])

    def test_20_slash_help_compact_clear(self):
        user = "slash-user"
        code, chat = self.req("POST", "/api/chat", {"message": "/help"}, user=user)
        self.assertIn("/plan", chat["reply"])
        self.req("POST", "/api/chat", {"message": "مرحبا"}, user=user)
        code, chat = self.req("POST", "/api/chat", {"message": "/compact"}, user=user)
        self.assertIn("ضغطت", chat["reply"])
        code, chat = self.req("POST", "/api/chat", {"message": "/clear"}, user=user)
        self.assertIn("موافقة", chat["reply"])  # no approval -> nothing cleared
        code, chat = self.req("POST", "/api/chat", {"message": "/clear", "approved": True}, user=user)
        self.assertIn("مسحت", chat["reply"])

if __name__ == "__main__":
    unittest.main()
