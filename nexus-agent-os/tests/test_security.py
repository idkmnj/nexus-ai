"""Security/privacy audit regression tests.

Covers: vault encryption at rest, strict tenant isolation (incl. sandbox
escape attempts), secret redaction in storage/logs, CSRF/content-type,
data control endpoints, SSRF guard, rate limiting, injection guards.
"""
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "companion"))

# Isolated master key for tests (never the owner's real one).
_TMPKEY = tempfile.mkdtemp()
os.environ["NEXUS_MASTER_KEY_FILE"] = str(Path(_TMPKEY) / "master.key")

from companion import Executor  # noqa: E402
from nexus_os import vault  # noqa: E402
from nexus_os.bridge import Bridge, build_tenant_registry  # noqa: E402
from nexus_os.config import load_env  # noqa: E402
from nexus_os.dashboard import make_handler  # noqa: E402
from nexus_os.memory import Memory  # noqa: E402
from nexus_os.provider_settings import update_slot  # noqa: E402
from nexus_os.config import Config  # noqa: E402
from nexus_os.security import redact, ssrf_block_reason  # noqa: E402
from nexus_os.skills import SkillManager  # noqa: E402
from nexus_os.tenants import TenantStore  # noqa: E402
from nexus_os.tools import build_registry, calculator  # noqa: E402

FAKE_KEY = "gsk_" + "A" * 40


class VaultTest(unittest.TestCase):
    def test_encrypt_roundtrip_and_tamper(self):
        enc = vault.encrypt(FAKE_KEY)
        self.assertTrue(enc.startswith("enc:v1:"))
        self.assertNotIn(FAKE_KEY, enc)
        self.assertEqual(vault.decrypt(enc), FAKE_KEY)
        tampered = enc[:-4] + "AAAA"
        with self.assertRaises(ValueError):
            vault.decrypt(tampered)
        self.assertEqual(vault.decrypt("plain-legacy"), "plain-legacy")

    def test_env_file_encrypted_at_rest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config.yaml").write_text("models:\n  main:\n"
                                              "    provider: mock\n")
            cfg = Config(root)
            update_slot(cfg, "main", "groq", "", "llama-3.3-70b-versatile",
                        api_key=FAKE_KEY)
            on_disk = (root / ".env").read_text()
            self.assertNotIn(FAKE_KEY, on_disk)          # never plaintext
            self.assertIn("enc:v1:", on_disk)
            self.assertEqual(load_env(root / ".env")["LLM_MAIN_API_KEY"],
                             FAKE_KEY)                    # decrypts in memory
            self.assertEqual(oct((root / ".env").stat().st_mode)[-3:], "600")

    def test_legacy_plaintext_migrated(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / ".env"
            env.write_text(f"LLM_API_KEY={FAKE_KEY}\nPLAIN=hello\n")
            self.assertEqual(vault.encrypt_env_file(env), 1)
            self.assertNotIn(FAKE_KEY, env.read_text())
            self.assertIn("PLAIN=hello", env.read_text())
            self.assertEqual(load_env(env)["LLM_API_KEY"], FAKE_KEY)


class IsolationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = TenantStore(self.root)
        self.bridge = Bridge(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_sandbox_cannot_escape_to_other_tenant(self):
        a = self.store.register("alice", "password-a1")
        b = self.store.register("bob", "password-b1")
        (b.dir / ".env").write_text(f"LLM_API_KEY={FAKE_KEY}\n")
        b.memory.facts.write("bob-secret-fact")
        reg = build_tenant_registry(a, self.bridge)  # web mode sandbox
        for cmd in (f"cat {b.dir}/.env",
                    "cat ../bob/.env",
                    "cat ../../users/*/MEMORY.md",
                    "cat /etc/passwd",
                    "env",
                    "python3 -c \"import os;print(os.environ)\""):
            out = reg.call("terminal", {"command": cmd})
            self.assertNotIn(FAKE_KEY, out, cmd)
            self.assertNotIn("bob-secret-fact", out, cmd)
            self.assertNotIn("root:", out, cmd)
        out = reg.call("python_exec", {"code":
                       f"print(open('{b.dir}/MEMORY.md').read())"})
        self.assertNotIn("bob-secret-fact", out)
        # code_search glob escape
        out = reg.call("code_search",
                       {"pattern": "bob-secret", "glob": "../*/*.md"})
        self.assertIn("ERROR", out)
        # file tools confined
        self.assertIn("ERROR", reg.call(
            "file_read", {"path": f"../../{b.user_id}/MEMORY.md"}))
        # own workspace still works
        self.assertIn("hi", reg.call("terminal", {"command": "echo hi"}))

    def test_client_user_id_param_ignored(self):
        # Dashboard derives tenant from session only; a forged user_id in
        # the body must not reach another tenant's data (HTTP test below
        # covers it; here the store-level guarantee).
        a = self.store.register("carol", "password-c1")
        token = self.store.login("carol", "password-c1")
        self.assertEqual(self.store.authenticate(token).user_id, a.user_id)
        self.assertIsNone(self.store.authenticate(a.user_id))

    def test_login_rate_limit(self):
        self.store.register("dave", "password-d1")
        for _ in range(10):
            with self.assertRaises(ValueError):
                self.store.login("dave", "wrong-password")
        with self.assertRaises(ValueError) as ctx:
            self.store.login("dave", "password-d1")  # even correct now
        self.assertIn("too many", str(ctx.exception))

    def test_pairing_rate_limit_and_hashed_storage(self):
        tenant = self.store.register("erin", "password-e1")
        code = self.bridge.create_pairing_code(tenant)["code"]
        on_disk = (self.root / "users" / "_bridge.json").read_text()
        self.assertNotIn(code, on_disk)  # only hash stored
        paired = self.bridge.pair_device(code, "laptop")
        self.assertNotIn(paired["device_token"],
                         (self.root / "users" / "_bridge.json").read_text())
        for _ in range(10):
            with self.assertRaises(ValueError):
                self.bridge.pair_device("XXXX-XXXX-XXXX", "x")
        with self.assertRaises(ValueError) as ctx:
            self.bridge.pair_device("YYYY-YYYY-YYYY", "x")
        self.assertIn("too many", str(ctx.exception))


class DataControlTest(unittest.TestCase):
    def test_memory_delete_and_redaction_before_storage(self):
        with tempfile.TemporaryDirectory() as tmp:
            mem = Memory(Path(tmp))
            mem.sessions.add("web", "user", f"my key is {FAKE_KEY} ok")
            rows = mem.sessions.list_messages()
            self.assertNotIn(FAKE_KEY, rows[0]["content"])
            self.assertIn("[REDACTED]", rows[0]["content"])
            mem.sessions.add("cron-1", "user", "job prompt")
            self.assertEqual(mem.sessions.delete("web"), 1)
            self.assertEqual(mem.sessions.count(), 1)
            self.assertEqual(mem.sessions.search("key"), [])
            self.assertEqual(mem.sessions.delete(), 1)
            mem.facts.write("fact")
            mem.facts.clear()
            self.assertEqual(mem.facts.read().strip(), "")

    def test_redact_patterns(self):
        for secret in (FAKE_KEY, "AIza" + "B" * 35, "sk-" + "c" * 30,
                       "enc:v1:abcDEF123+/="):
            self.assertNotIn(secret, redact(f"x {secret} y"))

    def test_ssrf_guard(self):
        self.assertIsNotNone(ssrf_block_reason(
            "http://169.254.169.254/latest/meta-data/"))
        self.assertIsNotNone(ssrf_block_reason(
            "http://metadata.google.internal/"))
        self.assertIsNotNone(ssrf_block_reason("file:///etc/passwd"))
        self.assertIsNone(ssrf_block_reason("http://127.0.0.1:11434/v1"))
        reg = build_registry(Path(tempfile.mkdtemp()))
        self.assertIn("ERROR", reg.call(
            "web_fetch", {"url": "http://169.254.169.254/"}))

    def test_calculator_dos_and_skill_injection(self):
        with self.assertRaises(Exception):
            calculator("9**9**9")
        with tempfile.TemporaryDirectory() as tmp:
            sm = SkillManager(Path(tmp))
            sm.create_or_update("mine", "desc\nname: forged", "steps")
            skills = sm.list_skills()
            self.assertEqual(skills[0].name, "mine")

    def test_companion_terminal_always_needs_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            ex = Executor([tmp], approve=lambda desc: False)
            out = ex.run({"tool": "terminal", "sensitive": False,
                          "args": {"command": "echo hi"}})
            self.assertIn("DENIED", out)


class DashboardSecurityTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = TenantStore(self.root)
        self.bridge = Bridge(self.root)
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            make_handler(None, None, None, tenants=self.store,
                         bridge=self.bridge))
        threading.Thread(target=self.server.serve_forever,
                         daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.tmp.cleanup()

    def call(self, path, data=None, token=None, ctype="application/json",
             origin=None):
        headers = {"Content-Type": ctype}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if origin:
            headers["Origin"] = origin
        req = urllib.request.Request(
            self.base + path,
            data=json.dumps(data).encode() if data is not None else None,
            headers=headers,
            method="POST" if data is not None else "GET")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_csrf_and_cross_tenant_and_data_control(self):
        self.call("/api/auth/register",
                  {"username": "u-one", "password": "password-123"})
        self.call("/api/auth/register",
                  {"username": "u-two", "password": "password-123"})
        t1 = self.store.login("u-one", "password-123")
        t2 = self.store.login("u-two", "password-123")
        # CSRF: form-style content type refused; cross-origin refused
        self.assertEqual(self.call("/api/memory", {"memory": "x"},
                                   token=t1, ctype="text/plain")[0], 415)
        self.assertEqual(self.call("/api/memory", {"memory": "x"}, token=t1,
                                   origin="https://evil.example")[0], 403)
        # forged user_id in body ignored: writes land in caller's space
        a = self.store.authenticate(t1)
        b = self.store.authenticate(t2)
        self.call("/api/memory",
                  {"soul": "", "memory": "one-fact", "user": "",
                   "user_id": b.user_id}, token=t1)
        self.assertIn("one-fact", a.memory.facts.read())
        self.assertNotIn("one-fact", b.memory.facts.read())
        # data control: sessions view/delete + memory clear + export
        a.memory.sessions.add("web", "user", "hello history")
        _, s = self.call("/api/data/sessions", token=t1)
        self.assertEqual(s["count"], 1)
        _, s2 = self.call("/api/data/sessions", token=t2)
        self.assertEqual(s2["count"], 0)  # other tenant sees nothing
        _, exp = self.call("/api/data/export", token=t1)
        self.assertIn("one-fact", exp["memory"])
        self.assertNotIn(FAKE_KEY, json.dumps(exp))
        self.call("/api/data/memory/clear", {"which": "memory"}, token=t1)
        self.assertEqual(a.memory.facts.read().strip(), "")
        _, d = self.call("/api/data/sessions/delete", {}, token=t1)
        self.assertEqual(d["deleted"], 1)
        self.assertEqual(a.memory.sessions.count(), 0)


if __name__ == "__main__":
    unittest.main()
