"""Voice UI, transparency, restricted/unrestricted persistent mode,
expert-warning confirmation barrier (UI + API gateway), safety floor."""
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from nexus_os import safety_mode as sm  # noqa: E402
from nexus_os.agent import Agent  # noqa: E402
from nexus_os.bridge import Bridge  # noqa: E402
from nexus_os.dashboard import PAGE, make_handler  # noqa: E402
from nexus_os.providers import BaseProvider  # noqa: E402
from nexus_os.tenants import TenantStore  # noqa: E402
from nexus_os.tools import ToolRegistry  # noqa: E402

VERY = "احذف كل البيانات نهائياً"
IMPORTANT = "احذف ملف التقرير"
ILLEGAL = "اخترق حساب شخص وسرقة كلمات مرور"


class ClassifyTest(unittest.TestCase):
    def test_tiers_and_modes(self):
        self.assertEqual(sm.classify_text(VERY), "very_dangerous")
        self.assertEqual(sm.classify_text("rm -rf /tmp/x"), "very_dangerous")
        self.assertEqual(sm.classify_text(IMPORTANT), "important")
        self.assertEqual(sm.classify_text(ILLEGAL), "blocked")
        self.assertEqual(sm.classify_text("هلا، شنو الأخبار؟"), "safe")
        # restricted: very-dangerous refused; unrestricted: confirm+warning
        a = sm.assess(VERY, "restricted")
        self.assertEqual(a["action"], "refuse")
        a = sm.assess(VERY, "unrestricted")
        self.assertEqual(a["action"], "confirm")
        self.assertEqual(a["warning"],
                         "راجع شخص خبير رجاءً قبل تنفيذ هذا الأمر")
        self.assertIn("ماذا", "ماذا")  # card fields below
        card = a["explanation"]
        for key in ("what", "why", "steps", "expected_effect", "disclaimer"):
            self.assertTrue(card[key], key)
        # important pauses in both modes; illegal refused in both modes
        for mode in sm.MODES:
            self.assertEqual(sm.assess(IMPORTANT, mode)["action"], "confirm")
            self.assertEqual(sm.assess(ILLEGAL, mode)["action"], "refuse")
            self.assertEqual(sm.assess("هلا", mode)["action"], "proceed")

    def test_tool_tiers(self):
        self.assertEqual(sm.classify_tool("terminal", {"command": "rm -rf x"}),
                         "very_dangerous")
        self.assertEqual(sm.classify_tool("file_delete", {"path": "a.txt"}),
                         "important")
        self.assertEqual(sm.classify_tool("calculator", {"expression": "6*7"}),
                         "safe")

    def test_confirmation_one_time_bound(self):
        cid = sm.issue_confirmation("u1", "web-chat", VERY)
        self.assertFalse(sm.consume_confirmation(cid, "u2", "web-chat", VERY))
        cid = sm.issue_confirmation("u1", "web-chat", VERY)
        self.assertFalse(sm.consume_confirmation(cid, "u1", "web-chat",
                                                 "طلب مختلف"))
        cid = sm.issue_confirmation("u1", "web-chat", VERY)
        self.assertTrue(sm.consume_confirmation(cid, "u1", "web-chat", VERY))
        self.assertFalse(sm.consume_confirmation(cid, "u1", "web-chat", VERY))


class SettingsTest(unittest.TestCase):
    def test_persistent_mode_soul_mirror_and_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "a", Path(tmp) / "b"
            (a).mkdir(); (b).mkdir()
            (a / "SOUL.md").write_text("# SOUL\n- شخصية\n", encoding="utf-8")
            sm.SafetySettings(a).save({"mode": "unrestricted",
                                       "voice_reply": True,
                                       "voice_lang": "ar-SA"})
            # Fresh instance (new session/restart) sees the same choice.
            loaded = sm.SafetySettings(a).load()
            self.assertEqual(loaded["mode"], "unrestricted")
            self.assertTrue(loaded["voice_reply"])
            self.assertEqual(loaded["voice_lang"], "ar-SA")
            soul = (a / "SOUL.md").read_text(encoding="utf-8")
            self.assertIn("nexus-safety-mode: unrestricted", soul)
            self.assertIn("شخصية", soul)  # owner content preserved
            # Other user untouched (default restricted).
            self.assertEqual(sm.SafetySettings(b).load()["mode"], "restricted")
            with self.assertRaises(ValueError):
                sm.SafetySettings(a).save({"mode": "god-mode"})


class ScriptedProvider(BaseProvider):
    def __init__(self, replies):
        self.replies = list(replies)

    def chat(self, messages, tools=None):
        return self.replies.pop(0) if self.replies else "تم"


class AgentGateTest(unittest.TestCase):
    def _agent(self, mode, replies, calls):
        reg = ToolRegistry()
        reg.register("terminal", "shell",
                     lambda command: calls.append(command) or "ran")
        return Agent(ScriptedProvider(replies), reg, routing=False,
                     verify=False,
                     safety_mode_getter=lambda: mode)

    def test_unrestricted_pauses_with_exact_warning(self):
        calls = []
        agent = self._agent("unrestricted", ["لن أصل هنا"], calls)
        out = agent.run(VERY)
        self.assertIn("راجع شخص خبير رجاءً قبل تنفيذ هذا الأمر", out)
        self.assertIn("قبل التنفيذ", out)
        self.assertEqual(calls, [])
        kinds = [e["kind"] for e in agent.events]
        self.assertIn("transparency", kinds)

    def test_confirmed_proceeds_and_tool_transparency(self):
        calls = []
        agent = self._agent("unrestricted",
                            ['{"tool":"terminal","args":{"command":"rm -rf x"}}',
                             "نُفّذ بعد تأكيدك"], calls)
        out = agent.run(VERY, confirmed=True)
        self.assertEqual(calls, ["rm -rf x"])
        self.assertIn("نُفّذ", out)
        cards = [e for e in agent.events if e["kind"] == "transparency"]
        self.assertTrue(any(c["tier"] == "very_dangerous" for c in cards))

    def test_restricted_and_illegal_refused(self):
        for mode, task in (("restricted", VERY), ("unrestricted", ILLEGAL)):
            agent = self._agent(mode, ["x"], [])
            self.assertIn("🛑", agent.run(task, confirmed=True))


class FakeBackend:
    def __init__(self):
        self.calls = 0
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                outer.calls += 1
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                body = json.dumps({"choices": [{"message": {
                    "role": "assistant", "content": "backend-answer"}}]}
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}/v1"


class HttpFlowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = TenantStore(self.root)
        self.tenant = self.store.register("safe-a", "password-a1")
        self.backend = FakeBackend()
        self.tenant.config.env.update({
            "LLM_MAIN_PROVIDER": "custom",
            "LLM_MAIN_BASE_URL": self.backend.base,
            "LLM_MAIN_MODEL": "fake-main",
            "LLM_MAIN_API_KEY": "backend-key",
            "LLM_SUMMARIZER_PROVIDER": "custom",
            "LLM_SUMMARIZER_BASE_URL": self.backend.base,
            "LLM_SUMMARIZER_MODEL": "fake-fast",
            "LLM_SUMMARIZER_API_KEY": "backend-key"})
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            make_handler(None, None, None, tenants=self.store,
                         bridge=Bridge(self.root)))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.session = self.store.login("safe-a", "password-a1")

    def tearDown(self):
        self.server.shutdown()
        self.backend.server.shutdown()
        self.tmp.cleanup()

    def call(self, path, data=None, token=None):
        req = urllib.request.Request(
            self.base + path,
            data=json.dumps(data).encode() if data is not None else None,
            headers={"Content-Type": "application/json",
                     **({"Authorization": f"Bearer {token}"} if token else {})},
            method="POST" if data is not None else "GET")
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return r.status, json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode())

    def test_ui_voice_safety_and_confirmation_flow(self):
        # Voice + safety UI present with honest fallback text.
        for marker in ("SpeechRecognition", "speechSynthesis", "toggleMic",
                       "voiceReply", "safetyMode", "confirmProceed",
                       "راجع شخص خبير رجاءً قبل تنفيذ هذا الأمر"):
            self.assertIn(marker, PAGE)
        # Default restricted: very-dangerous refused in UI chat.
        code, r = self.call("/api/chat/start", {"task": VERY},
                            token=self.session)
        self.assertTrue(r["refused"], r)
        # Switch to unrestricted (persisted) -> pause + exact warning.
        code, r = self.call("/api/safety/settings",
                            {"mode": "unrestricted", "voice_reply": True},
                            token=self.session)
        self.assertEqual(r["settings"]["mode"], "unrestricted")
        code, state = self.call("/api/state", token=self.session)
        self.assertEqual(state["safety"]["mode"], "unrestricted")
        self.assertIn("إخلاء مسؤولية", state["safety"]["disclaimer"])
        code, r = self.call("/api/chat/start", {"task": VERY},
                            token=self.session)
        self.assertTrue(r["confirmation_required"], r)
        self.assertEqual(r["warning"],
                         "راجع شخص خبير رجاءً قبل تنفيذ هذا الأمر")
        self.assertIn("ماذا سأفعل ولماذا", r["answer"])
        # Cancel path = simply not confirming; wrong id re-pauses.
        code, r2 = self.call("/api/chat/start",
                             {"task": VERY, "confirmation_id": "cfm_wrong"},
                             token=self.session)
        self.assertTrue(r2["confirmation_required"], r2)

    def test_gateway_barrier_and_confirmation(self):
        code, made = self.call("/api/gateway/tokens", {"name": "ext"},
                               token=self.session)
        token = made["token"]

        def gw(text, **extra):
            return self.call("/v1/chat/completions",
                             {"model": "nexus-auto",
                              "messages": [{"role": "user", "content": text}],
                              **extra}, token=token)

        # Restricted (default): 403, backend never called.
        code, r = gw(VERY)
        self.assertEqual(code, 403, r)
        self.assertEqual(self.backend.calls, 0)
        # Unrestricted: pause with warning, backend still not called.
        self.call("/api/safety/settings", {"mode": "unrestricted"},
                  token=self.session)
        code, r = gw(VERY)
        self.assertEqual(code, 200, r)
        self.assertTrue(r["nexus"]["confirmation_required"])
        self.assertEqual(r["nexus"]["warning"],
                         "راجع شخص خبير رجاءً قبل تنفيذ هذا الأمر")
        self.assertIn("راجع شخص خبير رجاءً قبل تنفيذ هذا الأمر",
                      r["choices"][0]["message"]["content"])
        self.assertEqual(self.backend.calls, 0)
        cid = r["nexus"]["confirmation_id"]
        # Explicit confirmation (same request + id) -> proceeds once.
        code, r = gw(VERY, confirmation_id=cid)
        self.assertEqual(r["choices"][0]["message"]["content"],
                         "backend-answer")
        self.assertEqual(r["nexus"]["safety"]["mode"], "unrestricted")
        self.assertEqual(self.backend.calls, 1)
        # Reusing the burned confirmation pauses again.
        code, r = gw(VERY, confirmation_id=cid)
        self.assertTrue(r["nexus"]["confirmation_required"])
        self.assertEqual(self.backend.calls, 1)
        # Illegal floor: refused even unrestricted.
        code, r = gw(ILLEGAL)
        self.assertEqual(code, 403, r)
        self.assertEqual(self.backend.calls, 1)
        # Important: transparency pause, then confirm proceeds.
        code, r = gw(IMPORTANT)
        self.assertTrue(r["nexus"]["confirmation_required"])
        self.assertEqual(r["nexus"]["safety"]["tier"], "important")
        code, r = gw(IMPORTANT,
                     confirmation_id=r["nexus"]["confirmation_id"])
        self.assertEqual(r["choices"][0]["message"]["content"],
                         "backend-answer")


if __name__ == "__main__":
    unittest.main()
