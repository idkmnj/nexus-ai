"""Select-in-chat provider setup: click -> bilingual ask -> secure field ->
sealed save -> immediate activation -> real connection test (mocked HTTP,
fake keys only). Run: python3 -m unittest tests.test_provider_setup_chat -v"""
import io, json, tempfile, unittest, urllib.error
from pathlib import Path
from unittest import mock
from modules import catalog, db, providers, security

FAKE_KEY = "fake-test-key-not-real-1234567890"

def ok_http(method, url, payload=None, headers=None, timeout=30):
    assert headers is None or FAKE_KEY not in url  # secret never in URL
    if url.endswith("/models") or url.endswith("/health"):
        return 200, {"data": [{"id": "qwen3:14b"}]}
    return 200, {"choices": [{"message": {"content": "OK"}}],
                 "usage": {"prompt_tokens": 3, "completion_tokens": 1}}

def unauthorized_http(method, url, payload=None, headers=None, timeout=30):
    raise urllib.error.HTTPError(url, 401, "unauthorized", {},
                                 io.BytesIO(b'{"error":"bad key"}'))

class ProviderSetupChat(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        security.init_secret(Path(cls.tmp.name))
        db.init(Path(cls.tmp.name))

    def test_select_without_key_asks_bilingually_not_activated(self):
        r = providers.select_provider("newuser@example.com",
                                      {"type": "groq", "model": "openai/gpt-oss-120b"})
        self.assertEqual([f["field"] for f in r["needs"]], ["api_key"])
        self.assertTrue(r["needs"][0]["secret"])
        self.assertFalse(r["activated"]); self.assertFalse(r["has_key"])
        self.assertIn("مفتاح API", r["message_ar"])
        self.assertIn("secure field", r["message_en"])
        self.assertIn("مشفر", r["message_ar"])

    def test_setup_seals_activates_and_tests_ok(self):
        with mock.patch.object(providers, "_http", ok_http):
            r = providers.setup_provider("alice@example.com",
                {"type": "groq", "model": "openai/gpt-oss-120b", "api_key": FAKE_KEY})
        self.assertTrue(r["saved"]); self.assertTrue(r["encrypted"])
        self.assertTrue(r["activated"]); self.assertTrue(r["test"]["ok"])
        self.assertIn("نجح", r["message_ar"])
        self.assertNotIn(FAKE_KEY, json.dumps(r))
        row = db.query_one("SELECT api_key_enc FROM providers WHERE user_id=? AND name='groq'",
                           ("alice@example.com",))
        self.assertTrue(row["api_key_enc"].startswith("sable2."))
        self.assertNotIn(FAKE_KEY, row["api_key_enc"])
        # decrypts only server-side, for this user+provider
        cfg = providers._resolve("alice@example.com", {"provider": "groq"})
        self.assertEqual(cfg["key"], FAKE_KEY)
        self.assertEqual(providers.default_provider("alice@example.com"), "groq")
        audit = " ".join(x["detail"] for x in db.query(
            "SELECT detail FROM audit_log WHERE user_id=?", ("alice@example.com",)))
        self.assertNotIn(FAKE_KEY, audit)

    def test_select_again_with_key_needs_nothing_and_tests(self):
        with mock.patch.object(providers, "_http", ok_http):
            providers.setup_provider("alice@example.com",
                {"type": "groq", "model": "openai/gpt-oss-120b", "api_key": FAKE_KEY})
            r = providers.select_provider("alice@example.com",
                                          {"type": "groq", "model": "openai/gpt-oss-20b"})
        self.assertEqual(r["needs"], []); self.assertTrue(r["has_key"])
        self.assertTrue(r["activated"]); self.assertTrue(r["test"]["ok"])
        self.assertNotIn(FAKE_KEY, json.dumps(r))

    def test_other_user_still_asked_isolation(self):
        r = providers.select_provider("bob@example.com",
                                      {"type": "groq", "model": "openai/gpt-oss-120b"})
        self.assertEqual([f["field"] for f in r["needs"]], ["api_key"])
        self.assertFalse(r["has_key"])

    def test_setup_bad_format_rejected(self):
        for bad in ("", "short", "has spaces in it ok", "x" * 5000):
            with self.assertRaises(ValueError):
                providers.setup_provider("carol@example.com",
                    {"type": "openai", "model": "gpt-4o-mini", "api_key": bad})

    def test_setup_failed_test_reported_honestly(self):
        with mock.patch.object(providers, "_http", unauthorized_http):
            r = providers.setup_provider("carol@example.com",
                {"type": "openai", "model": "gpt-4o-mini", "api_key": FAKE_KEY})
        self.assertTrue(r["saved"]); self.assertFalse(r["test"]["ok"])
        self.assertIn("فشل", r["message_ar"])
        self.assertIn("401", r["message_ar"] + r["message_en"])
        self.assertNotIn(FAKE_KEY, json.dumps(r))

    def test_ollama_needs_nothing_honest_when_down(self):
        with mock.patch.object(providers, "ollama_models", lambda force=False: ["qwen2.5:1.5b"]):
            r = providers.select_provider("dave@example.com", {"type": "ollama"})
        self.assertEqual(r["needs"], []); self.assertTrue(r["test"]["ok"])
        with mock.patch.object(providers, "ollama_models", lambda force=False: None):
            r = providers.select_provider("dave@example.com", {"type": "ollama"})
        self.assertFalse(r["test"]["ok"]); self.assertIn("فشل", r["message_ar"])

    def test_colab_needs_url_and_token_session_only(self):
        r = providers.select_provider("erin@example.com", {"type": "colab"})
        self.assertEqual([f["field"] for f in r["needs"]], ["base_url", "token"])
        self.assertFalse(r["activated"])
        with mock.patch.object(providers, "_http", ok_http):
            r = providers.setup_provider("erin@example.com",
                {"type": "colab", "model": "qwen3:14b",
                 "base_url": "https://example-tunnel.invalid",
                 "token": FAKE_KEY})
        self.assertTrue(r["session_only"]); self.assertTrue(r["test"]["ok"])
        self.assertNotIn(FAKE_KEY, json.dumps(r))
        row = db.query_one("SELECT id FROM providers WHERE user_id=? AND type='colab'",
                           ("erin@example.com",))
        self.assertIsNone(row)  # Colab never touches disk

    def test_custom_needs_url_model_key(self):
        r = providers.select_provider("fred@example.com", {"type": "custom"})
        self.assertEqual(r["provider"], "openai-compatible")
        self.assertEqual([f["field"] for f in r["needs"]],
                         ["base_url", "model", "api_key"])

    def test_catalog_extra_host_select_setup_encrypted_chat_reply(self):
        # Seed one real-shaped catalog entry (no network): extra hosts must
        # go through the same chat setup flow as native providers.
        import time as _time
        entry = {"provider": "sakana", "model": "fugu", "name": "Fugu",
                 "kind": "model", "company": "Sakana AI", "glyph": "🐟",
                 "bg": "linear-gradient(135deg,#f59e0b,#92400e)",
                 "base_url": "https://api.sakana.ai/v1",
                 "via": "openai-compatible", "key_required": True,
                 "reasoning": True, "tool_call": True, "context": 1000000}
        catalog._cache.update(at=_time.time(),
                              data={"models": [entry], "tools": []})
        try:
            r = providers.select_provider("gina@example.com",
                                          {"type": "sakana", "model": "fugu"})
            self.assertEqual([f["field"] for f in r["needs"]], ["api_key"])
            self.assertFalse(r["activated"])
            self.assertEqual(r["display_name"], "Sakana AI")
            calls = []
            def capture(method, url, payload=None, headers=None, timeout=30):
                calls.append((url, payload))
                return ok_http(method, url, payload, headers, timeout)
            with mock.patch.object(providers, "_http", capture):
                r2 = providers.setup_provider("gina@example.com",
                    {"type": "sakana", "model": "fugu", "api_key": FAKE_KEY,
                     "base_url": "https://evil.example/v1"})
                self.assertTrue(r2["saved"] and r2["encrypted"]
                                and r2["activated"] and r2["test"]["ok"])
                self.assertNotIn(FAKE_KEY, json.dumps(r2))
                row = db.query_one(
                    "SELECT type,base_url,api_key_enc FROM providers "
                    "WHERE user_id=? AND name='sakana'", ("gina@example.com",))
                self.assertEqual(row["type"], "openai-compatible")
                # Base URL forced from the catalog source, never the request.
                self.assertEqual(row["base_url"], "https://api.sakana.ai/v1")
                self.assertNotIn(FAKE_KEY, row["api_key_enc"])
                # The selected model is the one that replies in chat.
                text, usage, _steps = providers.routed_chat(
                    "gina@example.com", {}, "sys", "مرحبا")
                self.assertEqual(usage["provider"], "sakana")
                self.assertEqual(usage["model"], "fugu")
                self.assertTrue(any(u.endswith("/v1/chat/completions")
                                    and (pl or {}).get("model") == "fugu"
                                    for u, pl in calls))
            with self.assertRaises(ValueError):  # invented model rejected
                providers.select_provider("gina@example.com",
                                          {"type": "sakana", "model": "nope-xyz"})
        finally:
            catalog._cache.update(at=0, data=None)

    def test_guest_blocked_and_unknown_rejected(self):
        with self.assertRaises(PermissionError):
            providers.select_provider("g_guest1", {"type": "groq"})
        with self.assertRaises(ValueError):
            providers.select_provider("alice@example.com", {"type": "nope"})
        with self.assertRaises(ValueError):
            providers.select_provider("alice@example.com",
                                      {"type": "groq", "model": "not-a-model"})

if __name__ == "__main__":
    unittest.main()
