"""Voice call: API-first routing (not local-only), encrypted session keys,
no key leakage to UI/logs, Iraqi playful personality, approval-gated tools.

No real keys: a fake key + monkeypatched provider transport only.
Run: python3 -m unittest tests.test_voice_call -v   (from backend/)
"""
import json, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from modules import chat as chat_mod
from modules import db, prefs, providers, security

FAKE_KEY = "sk-fake-voice-test-0000000000"
USER = "voice-user@example.com"


def setUpModule():
    d = Path(tempfile.mkdtemp())
    security.init_secret(d)
    db.init(d)


class VoiceCallTests(unittest.TestCase):
    def setUp(self):
        providers._session_keys.clear()
        providers._session_providers.clear()
        providers._breaker.clear()
        self.attempts = []
        self._real_chat = providers.chat

    def tearDown(self):
        providers.chat = self._real_chat

    def _save_api(self):
        return providers.save(USER, {
            "type": "openai", "name": "openai", "model": "gpt-4o-mini",
            "api_key": FAKE_KEY, "session_only": True})

    def _mock_transport(self, fail=()):
        def fake(user, body, system, message, timeout=60):
            label = body.get("provider") or body.get("type")
            self.attempts.append(label)
            self.last_system = system
            if label in fail:
                raise providers.ProviderError("unreachable", f"{label} down")
            return ("هلا بيك يا بطل، نفذت طلبك!", {
                "prompt_tokens": 1, "completion_tokens": 1,
                "provider": label, "type": label, "model": "mock"})
        providers.chat = fake

    # -- routing: voice call uses API first, even from a stale local client
    def test_voice_uses_api_first_not_local_only(self):
        self._save_api()
        self._mock_transport()
        text, usage, steps = providers.routed_chat(
            USER, {"voice_call": True, "provider": "ollama",
                   "local_only": True, "no_api": True}, "sys", "هلا")
        self.assertEqual(self.attempts, ["openai"])
        self.assertEqual(usage["provider"], "openai")
        self.assertIn("API", steps[0]["routing_reason"])

    def test_voice_falls_back_api_colab_ollama(self):
        self._save_api()
        providers.save(USER, {"type": "colab", "name": "colab",
                              "base_url": "https://example.com",
                              "model": "qwen3:14b", "token": "fake-colab-token"})
        self._mock_transport(fail=("openai", "colab"))
        _, usage, steps = providers.routed_chat(
            USER, {"voice_call": True}, "sys", "نفذ")
        self.assertEqual(self.attempts, ["openai", "colab", "ollama"])
        self.assertEqual(usage["provider"], "ollama")
        self.assertEqual([s["status"] for s in steps],
                         ["failed", "failed", "ok"])

    def test_voice_all_engines_down_raises_for_rules_fallback(self):
        self._mock_transport(fail=("ollama",))
        with self.assertRaises(providers.ProviderError):
            providers.routed_chat(USER, {"voice_call": True}, "sys", "هلا")

    def test_user_local_only_preference_still_respected(self):
        self._save_api()
        prefs.save(USER, {"approved": True,
                          "prefs": {"routing": "local_only"}})
        try:
            self._mock_transport()
            providers.routed_chat(USER, {"voice_call": True}, "sys", "هلا")
            self.assertEqual(self.attempts, ["ollama"])
        finally:
            prefs.save(USER, {"approved": True,
                              "prefs": {"routing": "api_first"}})

    # -- key secrecy: encrypted in RAM, never returned, never audited
    def test_session_key_encrypted_and_never_exposed(self):
        saved = self._save_api()
        stored = providers._session_keys[(USER, "openai")]
        self.assertNotIn(FAKE_KEY, stored)
        self.assertEqual(security.decrypt(USER, "session-key", stored, "openai"), FAKE_KEY)
        self.assertNotIn(FAKE_KEY, json.dumps(saved))
        self.assertNotIn(FAKE_KEY, json.dumps(providers.list_providers(USER)))
        audit = json.dumps(db.query(
            "SELECT * FROM audit_log WHERE user_id=?", (USER,)))
        self.assertNotIn(FAKE_KEY, audit)
        # resolved only server-side, at call time
        cfg = providers._resolve(USER, {"provider": "openai"})
        self.assertEqual(cfg["key"], FAKE_KEY)

    def test_colab_token_encrypted_in_session(self):
        providers.save(USER, {"type": "colab", "name": "colab",
                              "base_url": "https://example.com",
                              "model": "qwen3:14b", "token": "fake-colab-token"})
        raw = providers._session_providers[(USER, "colab")]["key"]
        self.assertNotIn("fake-colab-token", raw)
        cfg = providers._resolve(USER, {"provider": "colab"})
        self.assertEqual(cfg["key"], "fake-colab-token")
        self.assertNotIn("fake-colab-token",
                         json.dumps(providers.list_providers(USER)))

    # -- personality + same chat engine/approvals
    def test_voice_personality_prompt_playful_jealous_iraqi(self):
        self._save_api()
        self._mock_transport()
        ws = Path(tempfile.mkdtemp())
        out = chat_mod.chat(USER, ws, {
            "message": "ساعدني أرتب مهامي اليوم", "voice_call": True})
        self.assertEqual(out["usage"]["provider"], "openai")
        for needle in ("Iraqi Arabic", "تهزيء خفيف", "غيرة لطيفة",
                       "مزح عراقي", "Never be abusive"):
            self.assertIn(needle, self.last_system)

    def test_voice_call_arabic_only_foreign_locale_ignored(self):
        # Foreign-language support in the CALL is cancelled: even with a
        # foreign UI/body locale, the call reply locale is pinned ar-IQ.
        # Text chat keeps the UI locale (interface unchanged).
        self._save_api()
        self._mock_transport()
        ws = Path(tempfile.mkdtemp())
        out = chat_mod.chat(USER, ws, {"message": "hola, ayudame",
                                 "voice_call": True, "locale": "es-ES",
                                 "language": "es-ES",
                                 "reply_language": "es-ES"})
        self.assertEqual(out["locale"], "ar-IQ")
        self.assertIn("never in any foreign language", self.last_system)
        self.assertIn("Reply language/locale: ar-IQ", self.last_system)
        self.assertNotIn("Reply language/locale: es", self.last_system)
        chat_mod.chat(USER, ws, {"message": "hello, help me plan",
                                 "locale": "en-US"})
        self.assertIn("Reply language/locale: en-US", self.last_system)

    def test_call_frontend_arabic_only_ui_switcher_kept(self):
        html = (Path(__file__).resolve().parents[2]
                / "frontend" / "index.html").read_text(encoding="utf-8")
        # call pinned to ar-IQ: recognition + TTS, both layers
        self.assertGreaterEqual(html.count("rec.lang='ar-IQ'"), 2)
        self.assertGreaterEqual(html.count("u.lang='ar-IQ'"), 2)
        self.assertIn("المكالمة عربي فقط", html)
        self.assertIn("window.__sableLang='ar-IQ'", html)
        # no foreign call languages / detection tables left
        for gone in ("es-ES", "fr-FR", "de-DE", "tr-TR", "ru-RU", "zh-CN",
                     "llorando", "i love you|great job"):
            self.assertNotIn(gone, html)
        # no foreign-voice fallback, girl default + boy option kept
        self.assertNotIn("vs.find(fem)||vs.find(v=>!male(v))||vs[0]", html)
        self.assertIn("sable-voice-gender", html)
        self.assertIn("صوت بنت", html)
        self.assertIn("صوت ولد", html)
        # UI language switcher untouched (interface ar/en stays)
        self.assertIn("langBtn", html)
        self.assertIn("panelLang", html)
        self.assertIn("lang=lang==='ar'?'en':'ar'", html)

    def test_voice_tool_needs_visible_approval_then_executes(self):
        self._save_api()
        self._mock_transport()
        ws = Path(tempfile.mkdtemp())
        msg = "اكتب ملف note.txt: مرحبا من المكالمة"
        out = chat_mod.chat(USER, ws, {"message": msg, "voice_call": True})
        self.assertTrue(any(t.get("status") == "approval_required"
                            for t in out["tools"]))
        self.assertFalse((ws / "note.txt").exists())
        out = chat_mod.chat(USER, ws, {"message": msg, "voice_call": True,
                                       "approved": True})
        self.assertTrue((ws / "note.txt").exists())

    def test_voice_rules_fallback_when_no_engine(self):
        self._mock_transport(fail=("ollama",))
        ws = Path(tempfile.mkdtemp())
        out = chat_mod.chat(USER, ws, {
            "message": "شنو خطتك لباجر؟", "voice_call": True})
        self.assertIn("محركاتي واقفة", out["reply"])
        self.assertNotIn(FAKE_KEY, json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    setUpModule()
    unittest.main()
