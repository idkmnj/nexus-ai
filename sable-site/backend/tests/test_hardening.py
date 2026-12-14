"""Hardening batch: SSRF guard, circuit breaker, guest limits, isolation,
context compression, secret stripping, terminal exec-escape blocks.
Run: python3 -m unittest tests.test_hardening -v (from backend/)"""
import os, sys, tempfile, unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("OLLAMA_HOST", "http://127.0.0.1:9")

from modules import db, security, providers, memory, runtime, connectors, android  # noqa: E402
from modules.chat import compress_context, _self_check  # noqa: E402
from modules.terminal import run as term_run, TerminalError  # noqa: E402


class HardeningTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        security.init_secret(cls.tmp)
        db.init(cls.tmp)
        cls.ws = cls.tmp / "ws"
        cls.ws.mkdir()

    def test_ssrf_blocked_in_cloud_mode(self):
        os.environ["SABLE_REQUIRE_AUTH"] = "1"
        try:
            for url in ("http://127.0.0.1:8765/api/health",
                        "http://169.254.169.254/latest/meta-data/",
                        "http://10.0.0.5/v1", "http://[::1]/v1"):
                with self.assertRaises(PermissionError, msg=url):
                    security.assert_public_url(url)
            with self.assertRaises(providers.ProviderError):
                providers.save("u1", {"type": "openai-compatible",
                                      "base_url": "http://127.0.0.1:9999/v1",
                                      "model": "x", "api_key": "k"})
            # server-configured Ollama stays allowed
            providers._validate_base_url("ollama", providers.OLLAMA_BASE)
        finally:
            del os.environ["SABLE_REQUIRE_AUTH"]
        # local mode: user's own loopback endpoint is allowed
        security.assert_public_url("http://127.0.0.1:1234/v1")
        with self.assertRaises(ValueError):
            security.assert_public_url("http://user:pass@example.com/v1")

    def test_circuit_breaker_threshold_and_exponential(self):
        u, e = "breaker-user", "api-x"
        providers._breaker.pop((u, e), None)
        providers._breaker_record(u, e, ok=False)  # soft 1
        self.assertFalse(providers._breaker_open(u, e))
        providers._breaker_record(u, e, ok=False)  # soft 2
        self.assertFalse(providers._breaker_open(u, e))
        providers._breaker_record(u, e, ok=False)  # soft 3 -> open
        self.assertTrue(providers._breaker_open(u, e))
        st = providers.breaker_state(u, e)
        self.assertEqual(st["state"], "open")
        self.assertLessEqual(st["retry_in_seconds"], providers.BREAKER_COOLDOWN)
        providers._breaker_record(u, e, ok=True)  # half-open success resets
        self.assertEqual(providers.breaker_state(u, e)["state"], "closed")
        providers._breaker_record(u, e, ok=False, hard=True)  # hard opens now
        self.assertTrue(providers._breaker_open(u, e))

    def test_context_compression_budget_and_dedupe(self):
        big = "unique instruction line with enough length here\n" * 2000
        out, compressed = compress_context(big, budget=4000)
        self.assertTrue(compressed)
        self.assertLess(len(out), 500)
        lines = [f"distinct line {i} " + "x" * 60 for i in range(500)]
        out, compressed = compress_context("\n".join(lines), budget=4000)
        self.assertTrue(compressed)
        self.assertLessEqual(len(out), 4100)
        small, compressed = compress_context("short", budget=4000)
        self.assertEqual((small, compressed), ("short", False))

    def test_self_check_long_reply_not_truncated(self):
        reply = "word " * 2000  # 10000 chars, previously cut at 2000
        clean, review = _self_check(reply, [])
        self.assertEqual(len(clean), len(reply))
        self.assertTrue(review["non_empty"])
        clean, review = _self_check("key sk-abcdefgh12345678 here", [])
        self.assertNotIn("sk-abcdefgh", clean)
        self.assertTrue(review["secrets_redacted"])

    def test_strip_secrets_and_runtime_payload(self):
        cleaned = security.strip_secrets(
            {"message": "hi", "api_key": "sk-x", "nested": {"token": "t", "a": 1}})
        self.assertEqual(cleaned, {"message": "hi", "nested": {"a": 1}})
        task = runtime.submit("rt-user", {"type": "echo", "payload":
                                          {"message": "hi", "api_key": "sk-secret"}})
        self.assertNotIn("api_key", task["payload"])
        with self.assertRaises(ValueError):
            runtime.submit("rt-user", {"type": "shell", "payload": {}})
        with self.assertRaises(ValueError):
            runtime.create_schedule("rt-user", {"type": "echo",
                                                "interval_seconds": 5})

    def test_terminal_exec_escape_flags_blocked(self):
        for cmd in ("python3 -c pass", "find . -exec cat x +",
                    "grep -f /etc/passwd x"):
            with self.assertRaises(TerminalError, msg=cmd):
                term_run("term-user", self.ws, cmd, approved=True)
        ok = term_run("term-user", self.ws, "echo hi", approved=True)
        self.assertIn("hi", ok["output"])

    def test_webhook_fail_closed_empty_allowlist(self):
        res = connectors.handle_webhook(
            "wh-user", "telegram",
            {"message": {"from": {"id": 1}, "chat": {"id": 1}, "text": "/status"}})
        self.assertTrue(res.get("ignored"))

    def test_android_device_hijack_blocked(self):
        android.register("owner-a", {"device_id": "phone-x"})
        with self.assertRaises(android.AndroidError):
            android.register("attacker-b", {"device_id": "phone-x"})
        again = android.register("owner-a", {"device_id": "phone-x"})
        self.assertIn("pairing_token", again)

    def test_memory_token_search_recall(self):
        memory.create("mem-user", {"content": "مشروع Sable يستخدم Python وذاكرة طبقية",
                                   "layer": "semantic"})
        hits = memory.search("mem-user", "ما لغة مشروع Sable والذاكرة؟", limit=5)
        self.assertTrue(any("Sable" in h["content"] for h in hits))

    def test_run_capped_bounds_output(self):
        rc, out, truncated = security.run_capped(
            [sys.executable, "-c", "print('x' * 500000)"], cap=1000, timeout=10)
        self.assertEqual(rc, 0)
        self.assertLessEqual(len(out), 1000)
        self.assertTrue(truncated)


if __name__ == "__main__":
    unittest.main()
