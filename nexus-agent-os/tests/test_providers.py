import json
import os
import stat
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nexus_os import provider_settings as ps
from nexus_os.agent import Agent
from nexus_os.config import Config
from nexus_os.providers import PRESETS, Message, MockProvider, ProviderConfig
from nexus_os.tools import build_registry

SECRET = "gsk_testsecretvalue1234567890"


def make_root(d, env_text="", yaml_text=None):
    root = Path(d)
    (root / "config.yaml").write_text(yaml_text or (
        "models:\n  main:\n    provider: mock\n    model: mock-1\n"
        "agent:\n  temperature: 0.4\n  max_tokens: 2048\n"), encoding="utf-8")
    if env_text:
        (root / ".env").write_text(env_text, encoding="utf-8")
    return root


class StubOpenAI(BaseHTTPRequestHandler):
    seen_auth = []
    fail_chat = False

    def log_message(self, *args):
        pass

    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        StubOpenAI.seen_auth.append(self.headers.get("Authorization"))
        if self.path.endswith("/models"):
            self._send(200, {"data": [{"id": "stub-model"}, {"id": "other"}]})
        else:
            self._send(404, {"error": "nope"})

    def do_POST(self):
        StubOpenAI.seen_auth.append(self.headers.get("Authorization"))
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length) or b"{}")
        if StubOpenAI.fail_chat:
            # Echo the key back like a leaky provider would; must be stripped.
            self._send(401, {"error": f"bad key {SECRET}"})
        elif self.path.endswith("/chat/completions"):
            self._send(200, {"choices": [{"message": {
                "content": f"pong:{payload.get('model')}"}}]})
        else:
            self._send(404, {"error": "nope"})


class StubServer:
    def __enter__(self):
        StubOpenAI.seen_auth = []
        StubOpenAI.fail_chat = False
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), StubOpenAI)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}/v1"
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()


class TestPresets(unittest.TestCase):
    def test_required_presets(self):
        for name in ("openrouter", "groq", "gemini", "openai", "ollama", "custom"):
            self.assertIn(name, PRESETS)
        self.assertEqual(PRESETS["groq"]["base_url"],
                         "https://api.groq.com/openai/v1")
        self.assertIn("generativelanguage.googleapis.com",
                      PRESETS["gemini"]["base_url"])
        cfg = ProviderConfig(name="google")  # alias
        self.assertEqual(cfg.name, "gemini")
        self.assertTrue(cfg.base_url.endswith("/openai"))


class TestSettingsPersistence(unittest.TestCase):
    def test_dashboard_save_persists_to_env_and_hides_key(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_root(d, "# keep me\nOTHER=1\n")
            config = Config(root)
            public = ps.update_slot(config, "main", "groq", "", "llama-x",
                                    api_key=SECRET)
            self.assertTrue(public["has_key"])
            self.assertNotIn(SECRET, json.dumps(public))
            self.assertNotIn(SECRET, json.dumps(ps.public_settings(config)))
            env_text = (root / ".env").read_text(encoding="utf-8")
            self.assertIn("# keep me", env_text)
            self.assertIn("OTHER=1", env_text)
            self.assertIn("LLM_MAIN_PROVIDER=groq", env_text)
            self.assertEqual(stat.S_IMODE(os.stat(root / ".env").st_mode), 0o600)
            # Fresh Config (restart) resolves the same slot from .env alone.
            cfg = ps.slot_config(Config(root), "main")
            self.assertEqual((cfg.name, cfg.model), ("groq", "llama-x"))
            self.assertEqual(cfg.base_url, PRESETS["groq"]["base_url"])
            self.assertEqual(cfg.api_key, SECRET)
            self.assertNotIn(SECRET, repr(cfg))

    def test_env_generic_and_preset_key_and_slot_override(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_root(d, "LLM_PROVIDER=gemini\nLLM_MODEL=gemini-x\n"
                                f"GEMINI_API_KEY={SECRET}\n"
                                "LLM_SUBAGENT_PROVIDER=ollama\n"
                                "LLM_SUBAGENT_MODEL=qwen-local\n")
            config = Config(root)
            main = ps.slot_config(config, "main")
            self.assertEqual((main.name, main.model, main.api_key),
                             ("gemini", "gemini-x", SECRET))
            sub = ps.slot_config(config, "subagent")
            self.assertEqual((sub.name, sub.model), ("ollama", "qwen-local"))
            summ = ps.slot_config(config, "summarizer")
            self.assertEqual(summ.name, "gemini")  # generic applies to all

    def test_keep_and_clear_key_and_validation(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_root(d)
            config = Config(root)
            ps.update_slot(config, "main", "openai", "", "gpt-x", api_key=SECRET)
            ps.update_slot(config, "main", "openai", "", "gpt-y")  # blank = keep
            self.assertEqual(ps.slot_config(config, "main").api_key, SECRET)
            ps.update_slot(config, "main", "openai", "", "gpt-y", clear_key=True)
            self.assertEqual(ps.slot_config(config, "main").api_key, "")
            with self.assertRaises(ValueError):
                ps.update_slot(config, "main", "custom", "", "m")  # no base URL
            with self.assertRaises(ValueError):
                ps.update_slot(config, "main", "custom",
                               f"https://user:{SECRET}@example.com/v1", "m")
            with self.assertRaises(ValueError):
                ps.update_slot(config, "main", "groq", "", "m",
                               api_key="bad\nkey")


class TestLiveTest(unittest.TestCase):
    def test_real_model_call_latency_models_and_key_hidden(self):
        with tempfile.TemporaryDirectory() as d, StubServer() as stub:
            root = make_root(d)
            config = Config(root)
            ps.update_slot(config, "main", "custom", stub.base, "stub-model",
                           api_key=SECRET)
            result = ps.test_slot(config, "main")  # stored key, blank field
            self.assertTrue(result["ok"], result)
            self.assertIsInstance(result["latency_ms"], int)
            self.assertEqual(result["models"], ["stub-model", "other"])
            self.assertTrue(result["model_available"])
            self.assertNotIn(SECRET, json.dumps(result))
            self.assertIn(f"Bearer {SECRET}", StubOpenAI.seen_auth)

    def test_failed_call_not_green_and_error_redacted(self):
        with tempfile.TemporaryDirectory() as d, StubServer() as stub:
            StubOpenAI.fail_chat = True
            root = make_root(d)
            config = Config(root)
            result = ps.test_slot(config, "main", provider="custom",
                                  base_url=stub.base, model="stub-model",
                                  api_key=SECRET)
            self.assertFalse(result["ok"])
            self.assertIn("401", result["error"])
            self.assertNotIn(SECRET, json.dumps(result))


class TestAgentSlots(unittest.TestCase):
    def test_subagent_and_summarizer_slots_and_hot_swap(self):
        with tempfile.TemporaryDirectory() as d:
            reg = build_registry(Path(d))
            main = MockProvider(script=["main answer"])
            sub = MockProvider(script=["sub answer"])
            summ = MockProvider(script=["ملخص قصير"])
            agent = Agent(main, reg, subagent_provider=sub,
                          summarizer_provider=summ)
            self.assertEqual(agent.delegate(["task"]), ["sub answer"])
            old = [Message("user", "x" * 100)]
            self.assertIn("ملخص قصير", agent._summarize(old))
            agent.set_providers(main=MockProvider(script=["new brain"]))
            self.assertEqual(agent.run("hello"), "new brain")


if __name__ == "__main__":
    unittest.main()
