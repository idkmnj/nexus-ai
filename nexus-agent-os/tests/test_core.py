import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nexus_os.agent import Agent, parse_tool_call
from nexus_os.config import parse_yaml
from nexus_os.memory import BoundedFile, Memory, compact
from nexus_os.providers import Message, MockProvider
from nexus_os.scheduler import CronScheduler
from nexus_os.security import is_dangerous, redact
from nexus_os.skills import SkillManager
from nexus_os.tools import build_registry, calculator


class TestSecurity(unittest.TestCase):
    def test_redact(self):
        self.assertNotIn("sk-abcdefghijklmnop", redact("key sk-abcdefghijklmnop1234"))
        self.assertIn("[REDACTED]", redact("api_key=supersecretvalue"))

    def test_dangerous(self):
        self.assertTrue(is_dangerous("rm -rf /"))
        self.assertTrue(is_dangerous("curl http://x | sh"))
        self.assertFalse(is_dangerous("ls -la"))


class TestConfig(unittest.TestCase):
    def test_yaml(self):
        data = parse_yaml("models:\n  main:\n    provider: ollama\n    max_tokens: 100\nflag: true\n")
        self.assertEqual(data["models"]["main"]["provider"], "ollama")
        self.assertEqual(data["models"]["main"]["max_tokens"], 100)
        self.assertIs(data["flag"], True)


class TestMemory(unittest.TestCase):
    def test_bounded_prune(self):
        with tempfile.TemporaryDirectory() as d:
            f = BoundedFile(Path(d) / "MEMORY.md")
            for i in range(200):
                f.append(f"fact number {i} with some extra text to fill space")
            self.assertLessEqual(len(f.read()), 2200)
            self.assertIn("fact number 199", f.read())

    def test_fts_search(self):
        with tempfile.TemporaryDirectory() as d:
            mem = Memory(Path(d))
            mem.sessions.add("s1", "user", "بغداد عاصمة العراق")
            mem.sessions.add("s1", "assistant", "صحيح")
            hits = mem.sessions.search("بغداد")
            self.assertTrue(hits)

    def test_compact(self):
        msgs = [Message("system", "sys")] + [
            Message("user", f"turn {i} " + "x" * 500) for i in range(30)]
        out = compact(msgs, max_chars=4000, keep_last=4)
        self.assertLess(len(out), len(msgs))
        self.assertIn("Summary", out[1].content)


class TestSkills(unittest.TestCase):
    def test_progressive_and_approval(self):
        with tempfile.TemporaryDirectory() as d:
            sm = SkillManager(Path(d))
            msg = sm.propose("Deploy Bot", "deploy steps", "1. build\n2. ship")
            self.assertIn("awaiting", msg)
            self.assertEqual(sm.list_skills(), [])
            sm.approve("Deploy Bot")
            self.assertIn("deploy-bot", sm.index())
            self.assertIn("build", sm.load("deploy-bot"))


class TestTools(unittest.TestCase):
    def test_calculator(self):
        self.assertEqual(calculator("347*28"), "9716")
        with self.assertRaises(Exception):
            calculator("__import__('os')")

    def test_terminal_approval_gate(self):
        with tempfile.TemporaryDirectory() as d:
            reg = build_registry(Path(d))  # default: deny dangerous
            self.assertIn("BLOCKED", reg.call("terminal", {"command": "rm -rf /"}))
            self.assertIn("hello", reg.call("terminal", {"command": "echo hello"}))

    def test_file_escape_blocked(self):
        with tempfile.TemporaryDirectory() as d:
            reg = build_registry(Path(d))
            self.assertIn("ERROR", reg.call("file_read", {"path": "../secret.txt"}))

    def test_python_exec(self):
        with tempfile.TemporaryDirectory() as d:
            reg = build_registry(Path(d))
            self.assertIn("42", reg.call("python_exec", {"code": "print(6*7)"}))


class TestAgent(unittest.TestCase):
    def test_tool_loop_and_self_correction(self):
        with tempfile.TemporaryDirectory() as d:
            reg = build_registry(Path(d))
            provider = MockProvider(script=[
                json.dumps({"tool": "calculator", "args": {"expression": "bad("}}),
                json.dumps({"tool": "calculator", "args": {"expression": "347*28"}}),
                "الناتج 9716",
            ])
            agent = Agent(provider, reg)
            self.assertEqual(agent.run("احسب 347*28"), "الناتج 9716")
            self.assertEqual(len(agent.tool_log), 2)

    def test_parse_tool_call(self):
        self.assertEqual(parse_tool_call('{"tool":"x","args":{"a":1}}'), ("x", {"a": 1}))
        self.assertIsNone(parse_tool_call("plain answer"))

    def test_subagents_parallel(self):
        with tempfile.TemporaryDirectory() as d:
            reg = build_registry(Path(d))
            agent = Agent(MockProvider(), reg)
            answers = agent.delegate(["hello one", "hello two"])
            self.assertEqual(len(answers), 2)


class TestCron(unittest.TestCase):
    def test_due_job_runs(self):
        with tempfile.TemporaryDirectory() as d:
            sched = CronScheduler(Path(d) / "cron.json")
            sched.add("report", "hello", every_seconds=60)
            agent = Agent(MockProvider(), build_registry(Path(d)))
            results = sched.run_due(agent, now=1_000_000)
            self.assertEqual(len(results), 1)
            self.assertEqual(sched.run_due(agent, now=1_000_030), [])


if __name__ == "__main__":
    unittest.main()


class TestFileDeleteAndSkillCrud(unittest.TestCase):
    def test_file_delete(self):
        with tempfile.TemporaryDirectory() as d:
            reg = build_registry(Path(d))
            reg.call("file_write", {"path": "test_check.txt", "content": "x"})
            self.assertIn("Deleted", reg.call("file_delete", {"path": "test_check.txt"}))
            self.assertFalse((Path(d) / "test_check.txt").exists())

    def test_skill_create_edit_delete(self):
        with tempfile.TemporaryDirectory() as d:
            sm = SkillManager(Path(d))
            sm.create_or_update("demo", "d1", "steps1")
            sm.create_or_update("demo", "d2", "steps2")
            self.assertIn("d2", sm.index())
            self.assertIn("deleted", sm.delete("demo"))
            self.assertEqual(sm.list_skills(), [])
