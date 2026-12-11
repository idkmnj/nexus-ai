"""Free ready models (no key/account) + unified picker + fallback E2E.

Multiple models exercised: free Pollinations aliases, own-key custom,
local Ollama slot; pressure (503), quota (402/429) and hard failure
must switch automatically with a clear Arabic notice, session/secrets
intact, isolation preserved. Network is stubbed at make_provider /
_fetch_url_image so the chain logic itself is what is proven."""
import json
import sys
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from nexus_os import api_gateway as gw  # noqa: E402
from nexus_os import free_models as fm  # noqa: E402
from nexus_os import images as img  # noqa: E402
from nexus_os import provider_settings as ps  # noqa: E402
from nexus_os import video as vid  # noqa: E402
from nexus_os.bridge import Bridge  # noqa: E402
from nexus_os.dashboard import PAGE, make_handler  # noqa: E402
from nexus_os.providers import BaseProvider, Message, ProviderError  # noqa: E402
from nexus_os.tenants import TenantStore  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


class Stub(BaseProvider):
    """Behaviour keyed by (provider, model): ok text or ProviderError."""

    behaviour = {}

    def __init__(self, cfg):
        self.cfg = cfg

    def chat(self, messages, tools=None):
        action = self.behaviour.get((self.cfg.name, self.cfg.model), "ok")
        if action != "ok":
            raise ProviderError(action)
        return f"answer:{self.cfg.name}/{self.cfg.model}"


def fake_make_provider(cfg, config=None):
    return Stub(cfg)


class FreeModelsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = TenantStore(self.root)
        self.a = self.store.register("free-a", "password-a1")
        self.b = self.store.register("free-b", "password-b1")
        Stub.behaviour = {}
        patcher = mock.patch.object(fm, "make_provider", fake_make_provider)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)

    def token(self, tenant):
        return gw.TokenStore(tenant.dir).create(
            "t", ["chat", "models", "memory", "images"])

    def gateway_chat(self, tenant, model, text="هلا"):
        rec = self.token(tenant)
        return gw.chat_completion(
            tenant, tenant.config, rec,
            {"model": model,
             "messages": [{"role": "user", "content": text}]})

    def test_catalog_unified_picker_categories(self):
        picker = ps.public_settings(self.a.config)["picker"]
        self.assertTrue(picker["free"][0]["keyless"])
        self.assertTrue(any(m["provider"] == "groq"
                            for m in picker["own_key"]))
        self.assertTrue(any(m["provider"] == "ollama"
                            for m in picker["local"]))
        self.assertIn("45", picker["free"][0]["limits"])
        self.assertIn("ستوري", picker["video_note"])
        for needle in ("unifiedModel", "🆓 مجاني جاهز", "🔑 مفتاحك الخاص",
                       "💻 محلي", "applyFreeAll", "freeFallback"):
            self.assertIn(needle, PAGE)

    def test_apply_free_persists_and_keeps_own_key(self):
        ps.update_slot(self.a.config, "main", "groq", "", "",
                       api_key="own-secret-key-123")
        ps.apply_free_model(self.a.config, "openai-fast",
                            ("main", "subagent", "summarizer"))
        for slot in ps.SLOTS:
            cfg = ps.slot_config(self.a.config, slot)
            self.assertEqual(cfg.name, "pollinations")
            self.assertEqual(cfg.model, "openai-fast")
        env = (self.a.dir / ".env").read_text(encoding="utf-8")
        self.assertNotIn("own-secret-key-123", env)  # encrypted at rest
        self.assertIn("LLM_MAIN_API_KEY", env)       # key not deleted
        # Instant switch back: own key still resolvable server-side.
        ps.update_slot(self.a.config, "main", "groq", "", "")
        self.assertEqual(ps.slot_config(self.a.config, "main").api_key,
                         "own-secret-key-123")
        # Isolation: B untouched.
        self.assertNotEqual(ps.slot_config(self.b.config, "main").name,
                            "pollinations")

    def test_gateway_free_model_no_key_and_listed(self):
        out = self.gateway_chat(self.a, "nexus-free")
        self.assertIn("answer:pollinations/openai-fast",
                      out["choices"][0]["message"]["content"])
        self.assertEqual(out["nexus"]["route"]["category"], "free")
        ids = [m["id"] for m in gw.list_models(self.a.config)]
        for mid in ("nexus-free", "nexus-free-alt", "nexus-free-image"):
            self.assertIn(mid, ids)

    def test_fallback_quota_free_to_configured_local(self):
        # Free exhausted (402) + alias pressured (503) -> local Ollama slot.
        Stub.behaviour = {
            ("pollinations", "openai-fast"): "HTTP 402: allowance exhausted",
            ("pollinations", "gpt-oss-20b"): "HTTP 503: overloaded",
        }
        self.a.config.env.update({
            "LLM_MAIN_PROVIDER": "ollama", "LLM_MAIN_MODEL": "qwen3.5:4b",
            "LLM_MAIN_BASE_URL": "http://127.0.0.1:11434/v1"})
        out = self.gateway_chat(self.a, "nexus-free")
        content = out["choices"][0]["message"]["content"]
        self.assertIn("answer:ollama/qwen3.5:4b", content)
        self.assertIn("بدّلت تلقائياً", content)          # clear message
        self.assertIn("منتقي النماذج الموحّد", content)   # switch options
        attempts = out["nexus"]["route"]["attempts"]
        self.assertEqual([x["ok"] for x in attempts], [False, False, True])
        self.assertEqual(attempts[0]["kind"], "quota")
        self.assertEqual(attempts[1]["kind"], "pressure")
        # Session intact: turn stored, next call continues.
        self.assertGreaterEqual(self.a.memory.sessions.count(), 2)

    def test_own_key_failure_free_fallback_only_when_opted_in(self):
        self.a.config.env.update({
            "LLM_MAIN_PROVIDER": "custom",
            "LLM_MAIN_BASE_URL": "https://example.invalid/v1",
            "LLM_MAIN_MODEL": "own-model",
            "LLM_MAIN_API_KEY": "own-secret-key-123"})
        Stub.behaviour = {("custom", "own-model"): "HTTP 429 rate limit"}
        # Default off (privacy): clear error with switch options, no free.
        with self.assertRaises(gw.GatewayError) as ctx:
            self.gateway_chat(self.a, "nexus-main")
        self.assertEqual(ctx.exception.code, "model_unavailable")
        self.assertIn("🆓", str(ctx.exception))
        self.assertNotIn("own-secret-key-123", str(ctx.exception))
        # Opt in (persisted): own-key 429 -> free answers, notice shown.
        ps.set_free_fallback(self.a.config, True)
        self.assertTrue(ps.public_settings(self.a.config)
                        ["picker"]["free_fallback_enabled"])
        out = self.gateway_chat(self.a, "nexus-main")
        self.assertIn("answer:pollinations/openai-fast",
                      out["choices"][0]["message"]["content"])
        self.assertIn("بدّلت تلقائياً",
                      out["choices"][0]["message"]["content"])

    def test_agent_slot_chain_multiple_models(self):
        # Tools/skills/tasks/team/remote ride slot providers: same chain.
        ps.apply_free_model(self.a.config, "openai-fast", ("main",))
        Stub.behaviour = {
            ("pollinations", "openai-fast"): "HTTP 429 too many"}
        provider = ps.provider_for_slot(self.a.config, "main")
        answer = provider.chat([Message("user", "هلا")])
        self.assertIn("gpt-oss-20b", answer)  # free alternative answered
        self.assertIn("بدّلت تلقائياً", provider.notice)

    def test_free_prompt_cap(self):
        msgs = [Message("system", "S" * 100)] + [
            Message("user", "x" * 5000) for _ in range(6)]
        capped, trimmed = fm.cap_free_messages(msgs)
        self.assertTrue(trimmed)
        self.assertLessEqual(sum(len(m.content) for m in capped),
                             fm.FREE_PROMPT_CHAR_CAP)

    def test_free_image_and_storyboard_isolated(self):
        with mock.patch.object(img, "_fetch_url_image",
                               return_value=PNG) as fetch:
            out = img.generate(self.a, self.a.config,
                               {"prompt": "مدينة ليلية",
                                "model": "nexus-free-image"})
            self.assertEqual(out["nexus"]["provider_kind"],
                             "free-pollinations")
            self.assertIn("image.pollinations.ai", fetch.call_args[0][0])
            board = vid.storyboard(self.a, self.a.config,
                                   {"prompt": "بغداد", "frames": 3})
        self.assertEqual(len(board["data"]), 3)
        self.assertEqual(board["nexus"]["kind"], "storyboard-slideshow")
        self.assertIn("لا يوجد مسار فيديو", board["nexus"]["note"])
        # Isolation: B has no images/storyboards from A.
        self.assertEqual(img.ImageStore(self.b.dir).list(), [])
        self.assertFalse((self.b.dir / "workspace" / "storyboards")
                         .exists())

    def test_dashboard_free_apply_endpoint_e2e(self):
        server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            make_handler(None, None, None, tenants=self.store,
                         bridge=Bridge(self.root)))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_address[1]}"

        def call(path, data, cookie=""):
            req = urllib.request.Request(
                base + path, data=json.dumps(data).encode(),
                headers={"Content-Type": "application/json",
                         **({"Cookie": cookie} if cookie else {})},
                method="POST")
            with urllib.request.urlopen(req, timeout=15) as r:
                return json.loads(r.read()), r.headers.get("Set-Cookie", "")

        _, cookie = call("/api/auth/login",
                         {"username": "free-a", "password": "password-a1"})
        cookie = cookie.split(";")[0]
        out, _ = call("/api/provider/free",
                      {"model": "openai-fast",
                       "slots": ["main", "subagent", "summarizer"]}, cookie)
        self.assertTrue(out["ok"])
        self.assertEqual(out["settings"]["slots"]["main"]["provider"],
                         "pollinations")
        self.assertTrue(out["settings"]["picker"]["free"][0]["keyless"])
        out, _ = call("/api/provider/fallback", {"enabled": True}, cookie)
        self.assertTrue(out["settings"]["picker"]
                        ["free_fallback_enabled"])


if __name__ == "__main__":
    unittest.main()
