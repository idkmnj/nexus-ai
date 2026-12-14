"""Groq catalog + per-user model selection isolation tests.
Run: python3 -m unittest tests.test_groq_models -v  (from backend/)"""
import tempfile, unittest
from pathlib import Path
from modules import db, providers, prefs, security

class GroqModels(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        db.init(Path(cls.tmp.name))

    def test_catalog_count_and_categories(self):
        self.assertEqual(len(providers.GROQ_MODELS), 14)
        self.assertEqual(providers.CATALOG["groq"]["model_count"], 14)
        chat = [m for m in providers.GROQ_MODELS if m["category"] == "chat"]
        self.assertEqual(len(chat), 7)
        ids = [m["id"] for m in providers.GROQ_MODELS]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn("openai/gpt-oss-120b", ids)
        self.assertIn("canopylabs/orpheus-arabic-saudi", ids)

    def test_selection_saved_isolated_per_user(self):
        providers.save("alice@example.com", {"type": "groq", "name": "groq",
                                             "model": "qwen/qwen3.8-27b"})
        providers.save("bob@example.com", {"type": "groq", "name": "groq",
                                           "model": "openai/gpt-oss-20b"})
        prefs.save("alice@example.com", {"approved": True, "prefs": {
            "default_provider": "groq", "default_model": "qwen/qwen3.8-27b"}})
        a = providers.list_providers("alice@example.com")["configured"]
        b = providers.list_providers("bob@example.com")["configured"]
        self.assertEqual([x["model"] for x in a], ["qwen/qwen3.8-27b"])
        self.assertEqual([x["model"] for x in b], ["openai/gpt-oss-20b"])
        self.assertEqual(prefs.get("alice@example.com")["default_model"], "qwen/qwen3.8-27b")
        self.assertNotEqual(prefs.get("bob@example.com")["default_model"], "qwen/qwen3.8-27b")
        # no key was supplied or stored by selection alone
        self.assertFalse(a[0]["has_key"])

    def test_unknown_groq_model_rejected(self):
        with self.assertRaises(ValueError):
            providers.save("alice@example.com", {"type": "groq", "name": "groq",
                                                 "model": "not-a-real-model"})

if __name__ == "__main__":
    unittest.main()

class GroqInvokeAllCategories(unittest.TestCase):
    """All 14 Groq models dispatch by category (mocked HTTP, fake key)."""
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        security.init_secret(Path(cls.tmp.name))  # session keys are encrypted
        db.init(Path(cls.tmp.name))
        providers.save("carol@example.com", {"type": "groq", "name": "groq",
            "model": "openai/gpt-oss-120b", "api_key": "test-key-not-real",
            "session_only": True})

    def test_every_model_has_endpoint_and_capability(self):
        for m in providers.GROQ_MODELS:
            self.assertTrue(m["endpoint"].startswith("/"), m)
            self.assertTrue(m["capability"], m)

    def test_dispatch_chat_safety_prompt_stt_tts(self):
        import base64
        calls = []
        orig_http, orig_mp, orig_bytes = providers._http, providers._http_multipart, providers._http_bytes
        providers._http = lambda method, url, payload=None, headers=None, timeout=30: (
            calls.append(url) or (200, {"choices": [{"message": {"content": "ok"}}], "usage": {}}))
        providers._http_multipart = lambda url, fields, fn, data, headers, timeout=60: (
            calls.append(url) or (200, {"text": "مرحبا"}))
        providers._http_bytes = lambda url, payload, headers, timeout=60: (
            calls.append(url) or (200, "audio/wav", b"RIFFfake"))
        try:
            for m in providers.GROQ_MODELS:
                body = {"model": m["id"], "input": "hello",
                        "audio_base64": base64.b64encode(b"fake-audio").decode()}
                out = providers.invoke_groq("carol@example.com", body)
                self.assertTrue(out["ok"], m)
                self.assertEqual(out["category"], m["category"])
                self.assertTrue(calls[-1].endswith(m["endpoint"]), (m, calls[-1]))
        finally:
            providers._http, providers._http_multipart, providers._http_bytes = orig_http, orig_mp, orig_bytes
        self.assertEqual(len(calls), 14)

    def test_non_chat_model_blocked_from_chat(self):
        with self.assertRaises(providers.ProviderError) as cm:
            providers.chat("carol@example.com",
                           {"type": "groq", "model": "whisper-large-v3"}, "s", "hi")
        self.assertEqual(cm.exception.code, "wrong_capability")

    def test_invoke_without_key_rejected(self):
        with self.assertRaises(providers.ProviderError):
            providers.invoke_groq("nobody@example.com",
                                  {"model": "openai/gpt-oss-120b", "input": "hi"})
