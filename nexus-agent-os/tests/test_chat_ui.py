"""Supplied chat UI integrated securely: HttpOnly cookie session only,
no token in page storage, no userId sent, auth/me + preferences +
memory/add derive identity from session, isolation + redaction."""
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from nexus_os.bridge import Bridge  # noqa: E402
from nexus_os.dashboard import make_handler  # noqa: E402
from nexus_os.tenants import TenantStore  # noqa: E402

SECRET = "sk-" + "b" * 24


class ChatUiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = TenantStore(self.root)
        self.tenants, self.tokens = {}, {}
        for name in ("ui-a", "ui-b"):
            self.tenants[name] = self.store.register(name, "password-a1")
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
        self.tmp.cleanup()

    def req(self, path, data=None, token=None):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Cookie"] = f"nexus_session={token}"
        r = urllib.request.Request(
            self.base + path,
            data=json.dumps(data).encode() if data is not None else None,
            headers=headers, method="POST" if data is not None else "GET")
        try:
            with urllib.request.urlopen(r, timeout=20) as resp:
                body = resp.read().decode()
                return resp.status, body
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    def test_page_secure_and_complete(self):
        code, page = self.req("/chat")
        self.assertEqual(code, 200)
        for bad in ("localStorage", "session_token", "userId", "user_id",
                    "Authorization"):
            self.assertNotIn(bad, page)
        self.assertIn("credentials:'same-origin'", page)
        self.assertIn("finally{", page)  # truncated script completed
        self.assertIn("/api/auth/me", page)
        self.assertIn("/api/memory/add", page)
        self.assertIn("/api/preferences", page)
        self.assertTrue(page.rstrip().endswith("</html>"))

    def test_me_preferences_memory_isolation_redaction(self):
        a, b = self.tokens["ui-a"], self.tokens["ui-b"]
        code, body = self.req("/api/auth/me", token=a)
        self.assertEqual(code, 200, body)
        self.assertEqual(json.loads(body)["user"]["username"], "ui-a")
        self.assertEqual(self.req("/api/auth/me")[0], 401)

        code, body = self.req(
            "/api/preferences",
            {"preferences": {"shortStyle": True},
             "userId": self.tenants["ui-b"].user_id}, a)
        self.assertEqual(code, 200, body)
        self.assertTrue(json.loads(body)["user"]["preferences"]["shortStyle"])
        _, body_b = self.req("/api/auth/me", token=b)
        self.assertFalse(
            json.loads(body_b)["user"]["preferences"]["shortStyle"])

        code, body = self.req(
            "/api/memory/add",
            {"layer": "MEMORY", "content": f"A-MARKER {SECRET}",
             "userId": self.tenants["ui-b"].user_id}, a)
        self.assertEqual(code, 200, body)
        mem_a = self.tenants["ui-a"].memory.facts.read()
        mem_b = self.tenants["ui-b"].memory.facts.read()
        self.assertIn("A-MARKER", mem_a)
        self.assertNotIn(SECRET, mem_a)
        self.assertNotIn("A-MARKER", mem_b)
        self.assertEqual(self.req("/api/memory/add",
                                  {"layer": "MEMORY", "content": "x"})[0],
                         401)

    def test_conversations_and_feedback_own_only(self):
        a, b = self.tokens["ui-a"], self.tokens["ui-b"]
        self.tenants["ui-a"].memory.sessions.add("web", "user", "سؤال أ")
        self.tenants["ui-a"].memory.sessions.add("web", "assistant", "جواب أ")
        mid = self.tenants["ui-a"].memory.sessions.list_messages(1)[0]["id"]
        code, body = self.req("/api/conversations", token=a)
        self.assertEqual(code, 200, body)
        self.assertIn("سؤال أ", body)
        code, body = self.req("/api/conversations/messages?session=web",
                              token=b)
        self.assertNotIn("جواب أ", body)
        code, body = self.req("/api/feedback",
                              {"message_id": mid, "rating": 1}, a)
        self.assertEqual(code, 200, body)
        code, _ = self.req("/api/feedback",
                           {"message_id": mid, "rating": 1}, b)
        self.assertEqual(code, 400)


if __name__ == "__main__":
    unittest.main()
