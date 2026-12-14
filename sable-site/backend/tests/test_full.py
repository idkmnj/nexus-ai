"""Sable Code Full additions: auto mode, git, compaction, worktree, MCP HTTP, isolation."""
import json, os, subprocess, sys, tempfile, threading, time, unittest, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
BACKEND = Path(__file__).resolve().parent.parent

class MCPStub(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if "id" not in body:
            self.send_response(202); self.send_header("Content-Length", "0"); self.end_headers(); return
        method = body.get("method")
        result = ({"serverInfo": {"name": "stub"}} if method == "initialize" else
                  {"tools": [{"name": "ping"}]} if method == "tools/list" else
                  {"content": [{"type": "text", "text": "pong"}]})
        data = json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": result}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)

class FullTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.stub = ThreadingHTTPServer(("127.0.0.1", 0), MCPStub)
        threading.Thread(target=cls.stub.serve_forever, daemon=True).start()
        cls.stub_url = f"http://127.0.0.1:{cls.stub.server_address[1]}/mcp"
        env = {**os.environ, "SABLE_DATA_DIR": f"{cls.tmp}/data", "SABLE_WORKSPACE": f"{cls.tmp}/ws",
               "SABLE_FRONTEND_DIR": str(BACKEND.parent / "frontend")}
        cls.proc = subprocess.Popen([sys.executable, str(BACKEND / "server.py"), "--port", "8877"],
                                    env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        for _ in range(50):
            try:
                cls.req("GET", "/api/health"); break
            except Exception: time.sleep(0.2)

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate(); cls.stub.shutdown()

    @classmethod
    def req(cls, method, path, body=None, user="default"):
        r = urllib.request.Request("http://127.0.0.1:8877" + path, method=method,
            headers={"Content-Type": "application/json", "X-Sable-User": user},
            data=json.dumps(body).encode() if body is not None else None)
        try:
            with urllib.request.urlopen(r, timeout=20) as resp:
                return resp.status, json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def test_health_and_frontend(self):
        code, j = self.req("GET", "/api/health"); self.assertEqual(j["service"], "sable-code-full")
        with urllib.request.urlopen("http://127.0.0.1:8877/") as r:
            body = r.read().decode()
        # Code UI locally, standalone Agent UI in the deploy package.
        self.assertTrue("Sable Code" in body or "Sable Agent" in body)

    def test_auto_mode(self):
        code, j = self.req("POST", "/api/permissions/evaluate", {"tool": "Write", "value": "a.py", "mode": "auto"})
        self.assertEqual(j["decision"], "allow")
        code, j = self.req("POST", "/api/permissions/evaluate", {"tool": "Bash", "value": "rm x", "mode": "auto"})
        self.assertEqual(j["decision"], "ask")

    def test_git_flow_and_pr_honest(self):
        self.req("POST", "/api/files/write", {"path": "hello.txt", "content": "hi", "mode": "acceptEdits"})
        code, j = self.req("POST", "/api/git/init", {"approved": True}); self.assertTrue(j["ok"])
        code, j = self.req("POST", "/api/git/commit", {"message": "init", "approved": True}); self.assertTrue(j["ok"], j)
        code, j = self.req("GET", "/api/git/status"); self.assertTrue(j["ok"])
        code, j = self.req("POST", "/api/git/pr", {}); self.assertEqual(j["status"], "needs_user_credential")

    def test_compact(self):
        msgs = [{"content": "x" * 500} for _ in range(30)]
        code, j = self.req("POST", "/api/context/compact", {"messages": msgs})
        self.assertTrue(j["compacted"]); self.assertLess(j["chars_after"], j["chars_before"])

    def test_worktree_and_isolation(self):
        code, j = self.req("POST", "/api/subagents/worktree", {"name": "sub1"})
        self.assertTrue(j["ok"]); self.assertTrue(Path(j["path"]).exists())
        self.req("POST", "/api/files/write", {"path": "mine.txt", "content": "A", "mode": "acceptEdits"}, user="alice")
        code, j = self.req("GET", "/api/files?path=mine.txt", user="bob")
        self.assertNotEqual(j.get("content"), "A")

    def test_mcp_http(self):
        code, j = self.req("POST", "/api/mcp/servers", {"name": "remote", "approved": True, "command": self.stub_url})
        sid = j["id"]
        code, j = self.req("POST", f"/api/mcp/servers/{sid}/discover", {})
        self.assertEqual(j["transport"], "http"); self.assertEqual(j["tools"][0]["name"], "ping")
        code, j = self.req("POST", f"/api/mcp/servers/{sid}/call", {"tool": "ping", "approved": True})
        self.assertIn("pong", json.dumps(j))

if __name__ == "__main__":
    unittest.main()
