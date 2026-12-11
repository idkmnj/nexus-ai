"""Multi-tenant isolation + companion bridge tests."""
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "companion"))

from companion import Executor  # noqa: E402
from nexus_os.bridge import Bridge, build_tenant_registry  # noqa: E402
from nexus_os.dashboard import make_handler  # noqa: E402
from nexus_os.tenants import TenantStore  # noqa: E402


class TenantsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = TenantStore(self.root)
        self.bridge = Bridge(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_isolation_no_cross_access(self):
        a = self.store.register("alice", "password-a1")
        b = self.store.register("bob", "password-b1")
        a.memory.facts.write("سر أليس")
        (a.workspace / "a.txt").write_text("A")
        self.assertNotIn("سر أليس", b.memory.facts.read())
        self.assertFalse((b.workspace / "a.txt").exists())
        self.assertNotEqual(a.memory.sessions.db_path,
                            b.memory.sessions.db_path)
        # per-user API keys: A's .env never visible to B
        (a.dir / ".env").write_text("LLM_API_KEY=alice-key\n")
        from nexus_os.config import load_env
        a.config.env = load_env(a.dir / ".env")
        self.assertEqual(a.config.env.get("LLM_API_KEY"), "alice-key")
        self.assertNotIn("LLM_API_KEY", b.config.env)
        with self.assertRaises(ValueError):
            self.store.register("alice", "whatever123")
        with self.assertRaises(ValueError):
            self.store.login("alice", "wrong-password")

    def test_session_auth_and_expiry(self):
        self.store.register("carol", "password-c1")
        token = self.store.login("carol", "password-c1")
        self.assertEqual(self.store.authenticate(token).username, "carol")
        self.assertIsNone(self.store.authenticate("bogus"))
        self.store.logout(token)
        self.assertIsNone(self.store.authenticate(token))

    def test_pairing_single_use_and_device_routing(self):
        tenant = self.store.register("dave", "password-d1")
        code = self.bridge.create_pairing_code(tenant)["code"]
        paired = self.bridge.pair_device(code, "dave-laptop")
        with self.assertRaises(ValueError):  # single-use
            self.bridge.pair_device(code, "again")
        token = paired["device_token"]
        self.assertEqual(self.bridge.authenticate_device(token), tenant.user_id)

        # fake companion: poll + execute in its own allowed folder
        device_dir = self.root / "device-home"
        executor = Executor([str(device_dir)], approve=lambda desc: True)
        stop = threading.Event()

        def companion_loop():
            while not stop.is_set():
                cmd = self.bridge.poll(tenant.user_id, wait=2)
                if cmd:
                    try:
                        out, ok = executor.run(cmd), True
                    except Exception as e:
                        out, ok = str(e), False
                    self.bridge.submit_result(tenant.user_id, cmd["id"], ok, out)

        thread = threading.Thread(target=companion_loop, daemon=True)
        thread.start()
        try:
            tenant.set_mode("device")
            reg = build_tenant_registry(tenant, self.bridge)
            result = reg.call("file_write",
                              {"path": "hello.txt", "content": "from device"})
            self.assertIn("Wrote", result)
            self.assertEqual((device_dir / "hello.txt").read_text(),
                             "from device")
            self.assertFalse((tenant.workspace / "hello.txt").exists())
            # whitelist: escape attempt refused on device
            result = reg.call("file_read", {"path": "../../etc/passwd"})
            self.assertIn("ERROR", result)
        finally:
            stop.set()
            thread.join(timeout=5)

    def test_device_mode_offline_honest_error_and_web_sandbox(self):
        tenant = self.store.register("erin", "password-e1")
        reg = build_tenant_registry(tenant, self.bridge)
        tenant.set_mode("device")  # no companion paired/online
        self.assertIn("غير متصل", reg.call("terminal", {"command": "echo hi"}))
        tenant.set_mode("web")
        self.assertIn("hi", reg.call("terminal", {"command": "echo hi"}))
        self.assertIn("Wrote", reg.call(
            "file_write", {"path": "x.txt", "content": "sandbox"}))
        self.assertTrue((tenant.workspace / "x.txt").exists())

    def test_companion_approval_deny(self):
        executor = Executor([str(self.root / "dev")],
                            approve=lambda desc: False)
        out = executor.run({"tool": "file_write", "sensitive": True,
                            "args": {"path": "no.txt", "content": "x"}})
        self.assertIn("DENIED", out)
        self.assertFalse((self.root / "dev" / "no.txt").exists())

    def test_dashboard_http_two_users(self):
        server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            make_handler(None, None, None, tenants=self.store,
                         bridge=self.bridge))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_address[1]}"

        def call(path, data=None, token=None):
            req = urllib.request.Request(
                base + path,
                data=json.dumps(data).encode() if data is not None else None,
                headers={"Content-Type": "application/json",
                         **({"Authorization": f"Bearer {token}"}
                            if token else {})},
                method="POST" if data is not None else "GET")
            try:
                with urllib.request.urlopen(req, timeout=10) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                return e.code, json.loads(e.read())

        try:
            self.assertEqual(call("/api/state")[0], 401)  # login required
            for name in ("user1", "user2"):
                self.assertEqual(call("/api/auth/register",
                                      {"username": name,
                                       "password": "password-123"})[0], 200)
            # login via API returns cookie; use store token for Bearer path
            t1 = self.store.login("user1", "password-123")
            t2 = self.store.login("user2", "password-123")
            call("/api/memory", {"soul": "", "memory": "خاص بالأول",
                                 "user": ""}, token=t1)
            _, s2 = call("/api/state", token=t2)
            self.assertNotIn("خاص بالأول", s2["memory"])
            _, s1 = call("/api/state", token=t1)
            self.assertIn("خاص بالأول", s1["memory"])
            self.assertEqual(s1["device"]["mode"], "web")
            _, paired = call("/api/pair", {}, token=t1)
            self.assertIn("code", paired)
            _, mode = call("/api/mode", {"mode": "device"}, token=t1)
            self.assertEqual(mode["mode"], "device")
            _, s2b = call("/api/state", token=t2)  # other tenant unaffected
            self.assertEqual(s2b["device"]["mode"], "web")
        finally:
            server.shutdown()


if __name__ == "__main__":
    unittest.main()
