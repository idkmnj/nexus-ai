"""Audit fixes batch: webhook signatures + device/webhook auth separation,
server-bound approvals, body-before-auth limits, https-only provider URLs,
MCP discover approval/cwd, checkpoint byte cap, guest DB quotas, skills
pagination. Run: python3 -m unittest tests.test_audit_fixes -v"""
import hashlib, hmac, json, os, socket, subprocess, sys, tempfile, time
import unittest, urllib.error, urllib.request
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("OLLAMA_HOST", "http://127.0.0.1:9")

from modules import (agents, checkpoints, connectors, db, mcp_client,  # noqa: E402
                     memory, providers, runtime, security, skills)

FIXTURE_SECRET = "fixture-webhook-secret"  # test-only value, not a real key


class ModuleFixesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        security.init_secret(cls.tmp)
        db.init(cls.tmp)

    # --- webhook signature verification ---
    def test_webhook_signatures_all_platforms(self):
        user = "wh-sig-user"
        connectors.save(user, "telegram",
                        {"allowed_ids": ["111"], "webhook_secret": FIXTURE_SECRET})
        body = {"message": {"from": {"id": 111}, "chat": {"id": 111},
                            "text": "/status"}}
        raw = json.dumps(body).encode()
        bad = connectors.handle_webhook(user, "telegram", body, raw=raw)
        self.assertTrue(bad.get("ignored"))
        self.assertIn("signature", bad["reason"])
        ok = connectors.handle_webhook(
            user, "telegram", body, raw=raw,
            headers={"X-Telegram-Bot-Api-Secret-Token": FIXTURE_SECRET})
        self.assertTrue(ok["ok"], ok)
        # status never leaks the secret
        self.assertTrue(connectors.status(user, "telegram")["has_webhook_secret"])
        self.assertNotIn(FIXTURE_SECRET,
                         json.dumps(connectors.status(user, "telegram")))

        connectors.save(user, "slack",
                        {"allowed_ids": ["U1"], "webhook_secret": FIXTURE_SECRET})
        raw = json.dumps({"type": "url_verification", "challenge": "abc"}).encode()
        ts = str(int(time.time()))
        sig = "v0=" + hmac.new(FIXTURE_SECRET.encode(),
                               b"v0:" + ts.encode() + b":" + raw,
                               hashlib.sha256).hexdigest()
        out = connectors.handle_webhook(
            user, "slack", json.loads(raw), raw=raw,
            headers={"X-Slack-Request-Timestamp": ts, "X-Slack-Signature": sig})
        self.assertEqual(out.get("challenge"), "abc")
        stale = connectors.handle_webhook(
            user, "slack", json.loads(raw), raw=raw,
            headers={"X-Slack-Request-Timestamp": str(int(time.time()) - 3600),
                     "X-Slack-Signature": sig})
        self.assertTrue(stale.get("ignored"))

        connectors.save(user, "whatsapp",
                        {"allowed_ids": ["123"], "webhook_secret": FIXTURE_SECRET})
        raw = b'{"from":"123","text":"/status"}'
        sig = "sha256=" + hmac.new(FIXTURE_SECRET.encode(), raw,
                                   hashlib.sha256).hexdigest()
        ok, configured, _ = connectors.verify_signature(
            user, "whatsapp", {"X-Hub-Signature-256": sig}, raw)
        self.assertTrue(ok and configured)
        ok, _, _ = connectors.verify_signature(
            user, "whatsapp", {"X-Hub-Signature-256": "sha256=00"}, raw)
        self.assertFalse(ok)

    def test_webhook_cloud_mode_requires_secret(self):
        os.environ["SABLE_REQUIRE_AUTH"] = "1"
        try:
            res = connectors.handle_webhook(
                "wh-cloud-user", "telegram",
                {"message": {"from": {"id": 1}, "chat": {"id": 1},
                             "text": "/status"}})
            self.assertTrue(res.get("ignored"))
            self.assertIn("webhook_secret required", res["reason"])
        finally:
            del os.environ["SABLE_REQUIRE_AUTH"]

    # --- server-bound approvals ---
    def test_bound_approval_token_single_use_and_bound(self):
        body = {"command": "echo hi", "approved": True}
        detail = security.approval_detail(body)
        issued = security.issue_approval("u1", "POST /api/terminal", detail)
        token = issued["approval_token"]
        self.assertFalse(security.consume_approval(
            "u2", "POST /api/terminal", detail, token))          # wrong user
        self.assertFalse(security.consume_approval(
            "u1", "POST /api/files/write", detail, token))       # wrong action
        self.assertFalse(security.consume_approval(
            "u1", "POST /api/terminal", "0" * 64, token))        # wrong detail
        self.assertTrue(security.consume_approval(
            "u1", "POST /api/terminal", detail, token))
        self.assertFalse(security.consume_approval(
            "u1", "POST /api/terminal", detail, token))          # replay

    def test_schedule_payload_never_persists_approval(self):
        sched = runtime.create_schedule(
            "sched-user", {"type": "terminal", "interval_seconds": 3600,
                           "payload": {"command": "echo hi", "approved": True,
                                       "network_approved": True}})
        payload = sched["payload"]  # decrypted for the owner
        self.assertNotIn("approved", payload)
        self.assertNotIn("network_approved", payload)
        raw = db.query_one("SELECT payload FROM schedules WHERE id=?",
                           (sched["id"],))
        self.assertTrue(raw["payload"].startswith("sable2."))  # sealed at rest

    # --- https-only provider / MCP URLs ---
    def test_https_only_provider_urls(self):
        with self.assertRaises(providers.ProviderError) as ctx:
            providers.save("https-user",
                           {"type": "openai-compatible",
                            "base_url": "http://api.example.com/v1",
                            "model": "x", "api_key": "k"})
        self.assertEqual(ctx.exception.code, "https_required")
        # local endpoint over http stays allowed in local mode
        saved = providers.save("https-user",
                               {"type": "openai-compatible", "name": "local",
                                "base_url": "http://127.0.0.1:1234/v1",
                                "model": "x"})
        self.assertEqual(saved["base_url"], "http://127.0.0.1:1234/v1")
        saved = providers.save("https-user",
                               {"type": "openai-compatible", "name": "cloud",
                                "base_url": "https://api.example.com/v1",
                                "model": "x"})
        self.assertTrue(saved["base_url"].startswith("https://"))
        # remote MCP over public http rejected; loopback stub allowed
        with self.assertRaises(ValueError):
            mcp_client.add_server("https-user",
                                  {"name": "bad-mcp",
                                   "command": "http://mcp.example.com/mcp"})
        ok = mcp_client.add_server("https-user",
                                   {"name": "local-mcp",
                                    "command": "http://127.0.0.1:9999/mcp"})
        self.assertEqual(ok["name"], "local-mcp")

    def test_https_downgrade_redirect_refused(self):
        req = urllib.request.Request("https://api.example.com/v1")
        with self.assertRaises(PermissionError):
            security._GuardedRedirect().redirect_request(
                req, None, 302, "Found", {}, "http://api.example.com/v1")

    # --- MCP discover approval + cwd ---
    def test_mcp_discover_cwd_and_strict_approval(self):
        ws = self.tmp / "mcp-ws"; ws.mkdir(exist_ok=True)
        marker = self.tmp / "mcp-cwd.txt"
        script = self.tmp / "mcp_cwd_server.py"
        script.write_text(
            "import json, os, sys\n"
            f"open({str(marker)!r}, 'w').write(os.getcwd())\n"
            "for line in sys.stdin:\n"
            "    msg = json.loads(line)\n"
            "    if 'id' not in msg: continue\n"
            "    result = ({'serverInfo': {'name': 'cwd-stub'}}\n"
            "              if msg['method'] == 'initialize'\n"
            "              else {'tools': [{'name': 'ping'}]})\n"
            "    print(json.dumps({'jsonrpc': '2.0', 'id': msg['id'],\n"
            "                      'result': result}), flush=True)\n")
        srv = mcp_client.add_server(
            "mcp-user", {"name": "cwd-mcp", "command": sys.executable,
                         "args": [str(script)]})
        os.environ["SABLE_REQUIRE_BOUND_APPROVALS"] = "1"
        try:
            with self.assertRaises(mcp_client.MCPError):
                mcp_client.discover("mcp-user", srv["id"], workspace=ws)
        finally:
            del os.environ["SABLE_REQUIRE_BOUND_APPROVALS"]
        out = mcp_client.discover("mcp-user", srv["id"], approved=True,
                                  workspace=ws)
        self.assertEqual([t["name"] for t in out["tools"]], ["ping"])
        self.assertEqual(Path(marker.read_text()).resolve(), ws.resolve())

    # --- checkpoint byte cap ---
    def test_checkpoint_total_byte_cap(self):
        ws = self.tmp / "cp-ws"; ws.mkdir(exist_ok=True)
        old_cap = checkpoints.MAX_TOTAL_BYTES
        checkpoints.MAX_TOTAL_BYTES = 3000
        try:
            for i in range(6):
                (ws / "f.txt").write_text(f"{i}" * 1000)
                checkpoints.snapshot("cp-user", ws, "f.txt")
            snaps = list((ws / ".sable" / "checkpoints").glob("*.json"))
            total = sum(p.stat().st_size for p in snaps)
            self.assertLessEqual(total, 3000)
            self.assertGreaterEqual(len(snaps), 1)  # newest kept
        finally:
            checkpoints.MAX_TOTAL_BYTES = old_cap

    # --- guest DB quotas ---
    def test_guest_quotas(self):
        g = "g_quota-test"
        db.execute_many(
            "INSERT INTO memory_items(user_id,title,content,tags,layer,"
            "importance,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
            [(g, "", f"fact {i}", "", "semantic", 1, db.now(), db.now())
             for i in range(db.GUEST_LIMITS["memory"])])
        with self.assertRaises(PermissionError):
            memory.create(g, {"content": "one too many", "layer": "semantic"})
        # working memory (chat) is exempt and pruned separately
        memory.create(g, {"content": "chat line", "layer": "working"})
        # registered users are not quota-limited
        memory.create("u_quota-test", {"content": "fine", "layer": "semantic"})

        db.execute_many(
            "INSERT INTO skills(user_id,name,description,instructions,tools,"
            "enabled,source,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
            [(g, f"guest-skill-{i}", "", "", "[]", 1, "created",
              db.now(), db.now()) for i in range(db.GUEST_LIMITS["skills"])])
        with self.assertRaises(PermissionError):
            skills.create(g, {"name": "guest-skill-overflow"})
        skills.create(g, {"name": "guest-skill-0", "description": "upsert ok"})

        db.execute_many(
            "INSERT INTO custom_agents(user_id,name,role,system_prompt,tools,"
            "created_at) VALUES(?,?,?,?,?,?)",
            [(g, f"agent-{i}", "", "", "[]", db.now())
             for i in range(db.GUEST_LIMITS["agents"])])
        with self.assertRaises(PermissionError):
            agents.create_agent(g, {"name": "agent-overflow"})

    # --- skills pagination ---
    def test_skills_pagination(self):
        full = skills.list_skills("page-user")
        total = full["pagination"]["total_external"]
        page1 = skills.list_skills("page-user", limit=2, offset=0)
        self.assertEqual(page1["pagination"]["returned_external"],
                         min(2, total))
        self.assertEqual(len(page1["external"]),
                         page1["pagination"]["returned_external"])
        self.assertTrue(page1["local"])  # local always in full
        if total > 2:
            self.assertTrue(page1["pagination"]["has_more"])
            self.assertEqual(page1["pagination"]["next_offset"], 2)
            page2 = skills.list_skills("page-user", limit=2, offset=2)
            names1 = {e["name"] for e in page1["external"]}
            names2 = {e["name"] for e in page2["external"]}
            self.assertFalse(names1 & names2)
            needle = page1["external"][0]["name"].split("-")[0].lower()
            found = skills.list_skills("page-user", limit=5, q=needle)
            self.assertGreaterEqual(found["pagination"]["total_external"], 1)
            self.assertLessEqual(found["pagination"]["returned_external"], 5)
        none = skills.list_skills("page-user", limit=0)
        self.assertEqual(none["external"], [])


def _start_server(port, extra_env):
    tmp = tempfile.mkdtemp()
    env = {**os.environ, "SABLE_DATA_DIR": f"{tmp}/data",
           "SABLE_WORKSPACE": f"{tmp}/ws",
           "SABLE_FRONTEND_DIR": str(BACKEND.parent / "frontend"),
           "OLLAMA_HOST": "http://127.0.0.1:9", **extra_env}
    proc = subprocess.Popen(
        [sys.executable, str(BACKEND / "server.py"), "--port", str(port)],
        env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for _ in range(60):
        try:
            req(port, "GET", "/api/health"); return proc
        except Exception:
            time.sleep(0.2)
    raise RuntimeError(f"server on {port} did not start")


def req(port, method, path, body=None, headers=None):
    r = urllib.request.Request(
        f"http://127.0.0.1:{port}" + path, method=method,
        headers={"Content-Type": "application/json", **(headers or {})},
        data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(r, timeout=20) as resp:
            return resp.status, json.loads(resp.read() or b"{}"), resp.headers
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}"), e.headers


class LiveCloudSeparationTest(unittest.TestCase):
    """Require-auth server: webhooks/devices authenticate on their own,
    bodies are not read before auth, guests cannot approve."""
    PORT = 8893

    @classmethod
    def setUpClass(cls):
        cls.proc = _start_server(cls.PORT, {"SABLE_REQUIRE_AUTH": "1"})
        code, reg, headers = req(
            cls.PORT, "POST", "/api/auth/register",
            {"email": "audit@example.com", "password": "audit-pass-12345"})
        assert code == 201, reg
        cls.uid = reg["user_id"]
        cls.cookie = {"Cookie": headers["Set-Cookie"].split(";")[0]}

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate(); cls.proc.wait(timeout=5)

    def test_webhook_without_session_needs_signature(self):
        code, _, _ = req(self.PORT, "POST", "/api/connectors/telegram",
                         {"allowed_ids": ["111"], "approved": True,
                          "webhook_secret": FIXTURE_SECRET},
                         headers=self.cookie)
        self.assertEqual(code, 200)
        body = {"message": {"from": {"id": 111}, "chat": {"id": 111},
                            "text": "/status"}}
        path = f"/api/webhooks/telegram?user={self.uid}"
        code, denied, _ = req(self.PORT, "POST", path, body)  # no session/sig
        self.assertTrue(denied.get("ignored"), denied)
        code, ok, _ = req(self.PORT, "POST", path, body, headers={
            "X-Telegram-Bot-Api-Secret-Token": FIXTURE_SECRET})
        self.assertTrue(ok["ok"], ok)
        # connector without a secret fails closed in cloud mode
        code, denied, _ = req(
            self.PORT, "POST", f"/api/webhooks/discord?user={self.uid}",
            {"author": {"id": "1"}, "channel_id": "2", "content": "/status"})
        self.assertTrue(denied.get("ignored"), denied)

    def test_device_token_separate_from_session(self):
        code, reg, _ = req(self.PORT, "POST", "/api/android/register",
                           {"device_id": "audit-phone"}, headers=self.cookie)
        self.assertEqual(code, 201, reg)
        token = reg["pairing_token"]
        # device execution in auth mode needs a server-bound approval token;
        # a bare approved=true claim is refused first
        cmd_body = {"command": "get_battery", "device_id": "audit-phone",
                    "approved": True}
        code, denied, _ = req(self.PORT, "POST", "/api/android/command",
                              cmd_body, headers=self.cookie)
        self.assertEqual(code, 403, denied)
        code, appr, _ = req(self.PORT, "POST", "/api/approvals",
                            {"action": "POST /api/android/command",
                             "detail": security.approval_detail(cmd_body),
                             "approved": True}, headers=self.cookie)
        self.assertEqual(code, 201, appr)
        code, cmd, _ = req(self.PORT, "POST", "/api/android/command",
                           {**cmd_body,
                            "approval_token": appr["approval_token"]},
                           headers=self.cookie)
        self.assertEqual(code, 201, cmd)
        device = {"Authorization": f"Bearer {token}",
                  "X-Device-Id": "audit-phone"}
        # device token alone (no session cookie) can poll
        code, pending, _ = req(self.PORT, "GET",
                               "/api/android/pending?device_id=audit-phone",
                               headers=device)
        self.assertEqual(code, 200, pending)
        self.assertEqual([c["id"] for c in pending["commands"]], [cmd["id"]])
        # session alone cannot poll as the device
        code, _, _ = req(self.PORT, "GET",
                         "/api/android/pending?device_id=audit-phone",
                         headers=self.cookie)
        self.assertEqual(code, 401)
        # device token is not a login session
        code, _, _ = req(self.PORT, "GET", "/api/auth/me",
                         headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(code, 401)

    def test_body_not_read_before_auth_and_route_caps(self):
        # Declare a 10MB body, send almost none: server must answer 401
        # immediately instead of buffering the body first.
        with socket.create_connection(("127.0.0.1", self.PORT), timeout=5) as s:
            s.sendall(b"POST /api/chat HTTP/1.1\r\nHost: x\r\n"
                      b"Content-Type: application/json\r\n"
                      b"Content-Length: 10000000\r\n\r\n{\"message\":")
            s.settimeout(5)
            resp = s.recv(4096).decode("latin1")
        self.assertIn("401", resp.splitlines()[0])
        # auth route body cap (16KB) even though it is pre-auth reachable
        code, err, _ = req(self.PORT, "POST", "/api/auth/login",
                           {"email": "a@example.com", "password": "x" * 30000})
        self.assertEqual(code, 413, err)
        # webhook body cap (256KB)
        code, err, _ = req(self.PORT, "POST",
                           f"/api/webhooks/telegram?user={self.uid}",
                           {"message": {"text": "x" * 300000}})
        self.assertEqual(code, 413, err)

    def test_guest_cannot_approve_and_skills_paginated(self):
        code, guest, headers = req(self.PORT, "POST", "/api/auth/guest", {})
        self.assertEqual(code, 200, guest)
        gcookie = {"Cookie": headers["Set-Cookie"].split(";")[0]}
        code, err, _ = req(self.PORT, "POST", "/api/approvals",
                           {"action": "x", "approved": True}, headers=gcookie)
        self.assertEqual(code, 403, err)
        code, data, _ = req(self.PORT, "GET", "/api/skills?limit=3&offset=0",
                            headers=self.cookie)
        self.assertEqual(code, 200)
        self.assertLessEqual(len(data["external"]), 3)
        self.assertIn("pagination", data)
        code, data, _ = req(self.PORT, "GET", "/api/skills",
                            headers=self.cookie)
        self.assertLessEqual(len(data["external"]), 200)  # default page


class LiveBoundApprovalTest(unittest.TestCase):
    """Strict mode local server: approved=true alone is not enough."""
    PORT = 8894

    @classmethod
    def setUpClass(cls):
        cls.proc = _start_server(
            cls.PORT, {"SABLE_REQUIRE_BOUND_APPROVALS": "1"})

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate(); cls.proc.wait(timeout=5)

    def test_terminal_needs_bound_token(self):
        body = {"command": "echo bound-ok", "approved": True}
        code, err, _ = req(self.PORT, "POST", "/api/terminal", body)
        self.assertEqual(code, 403, err)
        code, issued, _ = req(
            self.PORT, "POST", "/api/approvals",
            {"action": "POST /api/terminal",
             "detail": security.approval_detail(body), "approved": True})
        self.assertEqual(code, 201, issued)
        token = issued["approval_token"]
        code, ok, _ = req(self.PORT, "POST", "/api/terminal",
                          {**body, "approval_token": token})
        self.assertEqual(code, 200, ok)
        self.assertIn("bound-ok", ok["output"])
        code, err, _ = req(self.PORT, "POST", "/api/terminal",
                           {**body, "approval_token": token})  # replay
        self.assertEqual(code, 403, err)


if __name__ == "__main__":
    unittest.main()
