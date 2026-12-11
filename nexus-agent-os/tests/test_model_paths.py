"""API-only vs Local-only path choice: catalog, no mixing, fallback.

Catalog names are the owner's initial updatable list; availability is
honest (free-named entries need a genuinely keyless endpoint or the
user's own key/Base URL). Fallback must stay inside the chosen path.
Network stubbed at free_models.make_provider like test_free_models."""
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
from nexus_os import model_paths as mp  # noqa: E402
from nexus_os import provider_settings as ps  # noqa: E402
from nexus_os.bridge import Bridge  # noqa: E402
from nexus_os.dashboard import PAGE, make_handler  # noqa: E402
from nexus_os.providers import BaseProvider, Message, ProviderError  # noqa: E402
from nexus_os.tenants import TenantStore  # noqa: E402


class Stub(BaseProvider):
    behaviour = {}
    seen = []

    def __init__(self, cfg):
        self.cfg = cfg

    def chat(self, messages, tools=None):
        Stub.seen.append((self.cfg.name, self.cfg.model,
                          [m.content for m in messages]))
        action = self.behaviour.get((self.cfg.name, self.cfg.model), "ok")
        if action != "ok":
            raise ProviderError(action)
        return f"answer:{self.cfg.name}/{self.cfg.model}"


class ModelPathsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = TenantStore(self.root)
        self.a = self.store.register("path-a", "password-a1")
        self.b = self.store.register("path-b", "password-b1")
        Stub.behaviour = {}
        Stub.seen = []
        patcher = mock.patch.object(
            fm, "make_provider", lambda cfg, config=None: Stub(cfg))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)

    def gateway_chat(self, tenant, model, text="هلا", **extra):
        rec = gw.TokenStore(tenant.dir).create(
            "t", ["chat", "models", "memory"])
        return gw.chat_completion(
            tenant, tenant.config, rec,
            {"model": model,
             "messages": [{"role": "user", "content": text}], **extra})

    def test_catalog_names_and_honest_availability(self):
        api_labels = " | ".join(e["label"] for e in mp.API_CATALOG)
        for name in ("X Preview F Free", "Hy3 Free", "Laguna S 2.1 Free",
                     "Nemotron 3 Ultra Free", "Nemotron 3.5 Lightning Free",
                     "Muse Spark 1.2 Contributor Free", "DeepSeek V4",
                     "DeepSeek V4.1 Flash", "GLM-5.3", "GLM-5.3 Flash",
                     "MiniMax M3", "Kimi K3", "Gemma 4", "Claude", "GPT",
                     "Gemini", "Grok"):
            self.assertIn(name, api_labels)
        local_labels = " | ".join(e["label"] for e in mp.LOCAL_CATALOG)
        for name in ("Gemma 4 E2B", "Gemma 4 12B", "Gemma 4 31B",
                     "Qwen", "Nemotron 3.5 Lightning", "Ollama",
                     "LM Studio", "llama.cpp"):
            self.assertIn(name, local_labels)
        # Only Pollinations is claimed genuinely keyless on API path.
        keyless = [e["id"] for e in mp.API_CATALOG if e["keyless"]]
        self.assertEqual(keyless, ["api-pollinations-free"])
        picker = ps.public_settings(self.a.config)["picker"]
        self.assertEqual(picker["paths"]["path"], "")
        self.assertIn("لا خلط", picker["paths"]["path_note"])
        for needle in ("🌐 API فقط", "💻 محلي فقط", "catalogModel",
                       "applyCatalog", "choosePath"):
            self.assertIn(needle, PAGE)

    def test_apply_paths_persist_isolated(self):
        out = ps.apply_catalog_entry(self.a.config, "local-ollama-gemma4-12b")
        self.assertFalse(out["needs_config"])
        self.assertEqual(ps.public_settings(self.a.config)["path"], "local")
        cfg = ps.slot_config(self.a.config, "main")
        self.assertEqual((cfg.name, cfg.model), ("ollama", "gemma4:12b"))
        self.assertIn("LLM_PATH=local",
                      (self.a.dir / ".env").read_text(encoding="utf-8"))
        # Isolation: B has no path choice from A.
        self.assertEqual(ps.public_settings(self.b.config)["path"], "")
        out = ps.apply_catalog_entry(self.a.config, "api-deepseek-v4",
                                     api_key="own-deepseek-key-1")
        self.assertEqual(ps.public_settings(self.a.config)["path"], "api")
        cfg = ps.slot_config(self.a.config, "main")
        self.assertEqual((cfg.name, cfg.model), ("deepseek", "deepseek-v4"))
        env = (self.a.dir / ".env").read_text(encoding="utf-8")
        self.assertNotIn("own-deepseek-key-1", env)  # encrypted at rest

    def test_free_named_entry_needs_config_not_faked(self):
        out = ps.apply_catalog_entry(self.a.config, "api-hy3-free")
        self.assertTrue(out["needs_config"])
        self.assertEqual(ps.public_settings(self.a.config)["path"], "api")
        with self.assertRaises(gw.GatewayError) as ctx:
            self.gateway_chat(self.a, "api-hy3-free")
        self.assertEqual(ctx.exception.code, "catalog_needs_config")

    def test_api_path_fallback_never_goes_local(self):
        # Local slot configured too, but API-only must not use it.
        self.a.config.env.update({
            "LLM_SUBAGENT_PROVIDER": "ollama",
            "LLM_SUBAGENT_MODEL": "qwen3.5:4b",
            "LLM_SUBAGENT_BASE_URL": "http://127.0.0.1:11434/v1"})
        ps.apply_free_model(self.a.config, "openai-fast", ("main",))
        self.assertEqual(mp.current_path(self.a.config), "api")
        Stub.behaviour = {
            ("pollinations", "openai-fast"): "HTTP 402 allowance exhausted",
            ("pollinations", "gpt-oss-20b"): "HTTP 503 overloaded"}
        provider = ps.provider_for_slot(self.a.config, "main")
        with self.assertRaises(ProviderError) as ctx:
            provider.chat([Message("user", "هلا")])
        self.assertNotIn("ollama", str(ctx.exception))
        self.assertTrue(all("ollama" not in x["label"]
                            for x in provider.attempts))

    def test_local_path_fallback_same_runtime_never_api(self):
        ps.apply_catalog_entry(self.a.config, "local-ollama-gemma4-12b")
        Stub.behaviour = {("ollama", "gemma4:12b"): "HTTP 503 loading"}
        provider = ps.provider_for_slot(self.a.config, "main")
        answer = provider.chat([Message("user", "هلا")])
        self.assertIn("answer:ollama/", answer)      # local alternative
        self.assertIn("بدّلت تلقائياً", provider.notice)
        self.assertTrue(all("pollinations" not in x["label"]
                            and "مجاني" not in x["label"]
                            for x in provider.attempts))
        # Gateway: free API model refused under local-only, catalog ok.
        with self.assertRaises(gw.GatewayError) as ctx:
            self.gateway_chat(self.a, "nexus-free")
        self.assertEqual(ctx.exception.code, "path_mismatch")
        out = self.gateway_chat(self.a, "local-ollama-qwen-tools")
        self.assertIn("answer:ollama/qwen3.5:4b",
                      out["choices"][0]["message"]["content"])
        self.assertEqual(out["nexus"]["route"]["path"], "local")

    def test_gateway_catalog_listed_and_api_entry_runs(self):
        ps.set_path(self.a.config, "api")
        ids = {m["id"]: m for m in gw.list_models(self.a.config)}
        self.assertEqual(ids["api-grok"]["path"], "api")
        self.assertEqual(ids["local-ollama-gemma4-e2b"]["path"], "local")
        out = self.gateway_chat(self.a, "api-pollinations-free")
        self.assertIn("answer:pollinations/openai-fast",
                      out["choices"][0]["message"]["content"])
        with self.assertRaises(gw.GatewayError) as ctx:
            self.gateway_chat(self.a, "local-ollama-qwen-tools")
        self.assertEqual(ctx.exception.code, "path_mismatch")

    def test_quota_switch_restore_prompt_confirm_and_decline(self):
        from nexus_os.api_sessions import RESTORE_PROMPT, ApiSessionStore
        ps.set_path(self.a.config, "api")
        # 1) Own-key API config bound to A's own conversation record.
        self.a.config.env.update({
            "LLM_MAIN_PROVIDER": "groq", "LLM_MAIN_MODEL": "llama-x",
            "LLM_MAIN_BASE_URL": "https://api.groq.com/openai/v1",
            "LLM_MAIN_API_KEY": "groq-secret-key-777",
            "LLM_MAIN_KEY_PROVIDER": "groq",
            "LLM_MAIN_KEY_HOST": "api.groq.com"})
        out = self.gateway_chat(self.a, "nexus-main",
                                text="مشروعي اسمه صقر بغداد")
        self.assertIn("answer:groq/llama-x",
                      out["choices"][0]["message"]["content"])
        binding = out["nexus"]["route"]["api_binding"]
        self.assertEqual(binding["provider"], "groq")
        store_file = (self.a.dir / "api_sessions.json").read_text(
            encoding="utf-8")
        self.assertNotIn("groq-secret-key-777", store_file)  # hash only
        # 2) Quota ends on that config.
        Stub.behaviour = {("groq", "llama-x"): "HTTP 429 quota exhausted"}
        with self.assertRaises(gw.GatewayError) as ctx:
            self.gateway_chat(self.a, "nexus-main", text="كمل")
        self.assertIn(RESTORE_PROMPT, str(ctx.exception))
        self.assertIsNotNone(ApiSessionStore(self.a.dir).pending_restore())
        # Isolation: B has no pending restore / binding from A.
        self.assertIsNone(ApiSessionStore(self.b.dir).pending_restore())
        # 3) Switch model -> restore prompt BEFORE backend call.
        Stub.behaviour = {}
        seen_before = len(Stub.seen)
        out = self.gateway_chat(self.a, "api-pollinations-free",
                                text="وين وصلنا؟")
        self.assertEqual(len(Stub.seen), seen_before)  # no backend yet
        prompt = out["nexus"]["restore_prompt"]
        self.assertEqual(prompt["question"], RESTORE_PROMPT)
        self.assertIn(RESTORE_PROMPT,
                      out["choices"][0]["message"]["content"])
        self.assertGreaterEqual(prompt["stored_messages"], 2)
        # 4) Confirm restore -> same isolated context injected.
        out = self.gateway_chat(self.a, "api-pollinations-free",
                                text="وين وصلنا؟", restore_context=True)
        self.assertTrue(out["nexus"]["restore"]["restored"])
        sent = Stub.seen[-1][2]
        self.assertTrue(any("صقر بغداد" in c for c in sent))
        self.assertIsNone(ApiSessionStore(self.a.dir).pending_restore())
        # 5) Quota again -> switch -> decline -> fresh session, no history.
        Stub.behaviour = {
            ("pollinations", "openai-fast"): "HTTP 402 allowance exhausted",
            ("pollinations", "gpt-oss-20b"): "HTTP 402 allowance exhausted"}
        # In-path fallback (own-key Groq slot) answers + restore prompt.
        out = self.gateway_chat(self.a, "api-pollinations-free", text="كمل")
        self.assertEqual(out["nexus"]["route"]["restore_prompt"]
                         ["question"], RESTORE_PROMPT)
        Stub.behaviour = {}
        out = self.gateway_chat(self.a, "nexus-main", text="ابدأ من جديد",
                                restore_context=False)
        self.assertFalse(out["nexus"]["restore"]["restored"])
        sent = Stub.seen[-1][2]
        self.assertFalse(any("صقر بغداد" in c for c in sent))

    def test_dashboard_catalog_endpoint_e2e(self):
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
                         {"username": "path-a", "password": "password-a1"})
        cookie = cookie.split(";")[0]
        out, _ = call("/api/provider/catalog",
                      {"entry_id": "local-lmstudio-gemma4-12b",
                       "slots": ["main"]}, cookie)
        self.assertTrue(out["ok"])
        self.assertEqual(out["settings"]["path"], "local")
        self.assertEqual(out["settings"]["slots"]["main"]["provider"],
                         "lmstudio")
        out, _ = call("/api/provider/path", {"path": "api"}, cookie)
        self.assertEqual(out["settings"]["path"], "api")


if __name__ == "__main__":
    unittest.main()
