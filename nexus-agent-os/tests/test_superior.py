import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nexus_os.agent import Agent
from nexus_os.memory import Memory
from nexus_os.plugins import load_plugins
from nexus_os.providers import MockProvider
from nexus_os.routing import SmartRouter, classify_task
from nexus_os.security import classify_command
from nexus_os.tools import SnapshotStore, build_registry
from nexus_os.verify import VerificationGate, deterministic_issues


class TestRouting(unittest.TestCase):
    def test_simple_fast_complex_reasoning(self):
        self.assertEqual(classify_task("لخص هذا النص")["tier"], "fast")
        self.assertEqual(classify_task("مرحبا")["tier"], "fast")
        self.assertEqual(
            classify_task("debug this code and fix the error ```x```")["tier"],
            "reasoning")
        self.assertEqual(
            classify_task("صمم معمارية مشروع وحلل قاعدة البيانات")["tier"],
            "reasoning")

    def test_router_picks_brains(self):
        strong, fast = MockProvider(), MockProvider()
        router = SmartRouter(strong, fast)
        self.assertIs(router.pick("ترجم hello")[0], fast)
        self.assertIs(router.pick("implement and debug the api code")[0], strong)
        off = SmartRouter(strong, fast, enabled=False)
        self.assertIs(off.pick("ترجم hello")[0], strong)


class TestVerificationGate(unittest.TestCase):
    def test_unacknowledged_tool_failure(self):
        log = [{"tool": "file_write", "args": {}, "result": "ERROR: disk full"}]
        issues = deterministic_issues("write file", "تم بنجاح!", log)
        self.assertTrue(issues)
        self.assertFalse(deterministic_issues(
            "write file", "فشل بسبب خطأ بالقرص", log))

    def test_claimed_file_without_write(self):
        log = [{"tool": "calculator", "args": {}, "result": "42"}]
        self.assertTrue(deterministic_issues("x", "أنشأت الملف بنجاح", log))

    def test_agent_repairs_after_gate_rejection(self):
        with tempfile.TemporaryDirectory() as d:
            reg = build_registry(Path(d))
            provider = MockProvider(script=[
                json.dumps({"tool": "calculator",
                            "args": {"expression": "bad("}}),
                "تم بنجاح",                       # gate rejects (unacked error)
                "تعذر الحساب بسبب خطأ بالصيغة",  # repaired answer
            ])
            agent = Agent(provider, reg, routing=False)
            out = agent.run("calculate")
            self.assertIn("خطأ", out)
            self.assertTrue(any(e["kind"] == "verification"
                                for e in agent.events))

    def test_model_critic(self):
        critic = MockProvider(script=['{"pass": false, "issues": ["incomplete"]}'])
        gate = VerificationGate(critic_provider=critic)
        verdict = gate.check("task", "done",
                             [{"tool": "calculator", "args": {}, "result": "1"}])
        self.assertFalse(verdict["ok"])
        self.assertEqual(verdict["critic"], "model")


class TestHybridSearch(unittest.TestCase):
    def test_semantic_synonym_and_normalization(self):
        with tempfile.TemporaryDirectory() as d:
            mem = Memory(Path(d))
            mem.sessions.add("s1", "user", "اشتريت حاسوب جديد للبرمجة")
            mem.sessions.add("s1", "user", "الجو حار اليوم في بغداد")
            hits = mem.sessions.hybrid_search("كمبيوتر")  # synonym, not exact
            self.assertTrue(hits)
            self.assertIn("حاسوب", hits[0]["content"])
            self.assertIn(hits[0]["source"], ("semantic", "both"))
            hits2 = mem.sessions.hybrid_search("بغداد")
            self.assertTrue(hits2)


class TestSnapshotsAndTiers(unittest.TestCase):
    def test_snapshot_rollback_write_and_delete(self):
        with tempfile.TemporaryDirectory() as d:
            reg = build_registry(Path(d))
            reg.call("file_write", {"path": "a.txt", "content": "v1"})
            reg.call("file_write", {"path": "a.txt", "content": "v2"})
            snaps = reg.snapshots.list()
            self.assertGreaterEqual(len(snaps), 2)
            # newest snapshot holds v1 (state before second write)
            reg.call("snapshot_rollback", {"snapshot_id": snaps[0]["id"]})
            self.assertEqual((Path(d) / "a.txt").read_text(), "v1")
            reg.call("file_delete", {"path": "a.txt"})
            self.assertFalse((Path(d) / "a.txt").exists())
            newest = reg.snapshots.list()[0]
            reg.call("snapshot_rollback", {"snapshot_id": newest["id"]})
            self.assertEqual((Path(d) / "a.txt").read_text(), "v1")

    def test_command_tiers(self):
        self.assertEqual(classify_command("ls -la"), "safe")
        self.assertEqual(classify_command("rm old.txt"), "sensitive")
        self.assertEqual(classify_command("sudo apt install x"), "sensitive")
        self.assertEqual(classify_command("rm -rf /"), "dangerous")
        with tempfile.TemporaryDirectory() as d:
            reg = build_registry(Path(d))  # default deny non-safe
            self.assertIn("BLOCKED", reg.call(
                "terminal", {"command": "rm old.txt"}))
            self.assertIn("hello", reg.call(
                "terminal", {"command": "echo hello"}))


class TestStopSteerPlugins(unittest.TestCase):
    def test_stop_and_steer_events(self):
        with tempfile.TemporaryDirectory() as d:
            reg = build_registry(Path(d))
            agent = Agent(MockProvider(script=["جواب"]), reg, routing=False)
            agent.steer("ركز على العراق")
            out = agent.run("سؤال")
            self.assertEqual(out, "جواب")
            self.assertTrue(any(e["kind"] == "steer" for e in agent.events))
            self.assertTrue(any(e["kind"] == "route" for e in agent.events))

    def test_plugins_load_and_isolate_errors(self):
        with tempfile.TemporaryDirectory() as d:
            plugins = Path(d) / "plugins"
            plugins.mkdir()
            (plugins / "echoer.py").write_text(
                "def register(reg):\n"
                "    reg.register('echo_tool', 'echo', lambda text: 'E:'+text)\n")
            (plugins / "broken.py").write_text("raise RuntimeError('boom')\n")
            reg = build_registry(Path(d) / "ws")
            result = load_plugins(reg, plugins)
            self.assertEqual(result["loaded"], ["echoer"])
            self.assertIn("broken", result["errors"])
            self.assertEqual(reg.call("echo_tool", {"text": "hi"}), "E:hi")


if __name__ == "__main__":
    unittest.main()
