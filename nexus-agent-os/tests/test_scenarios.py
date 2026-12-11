import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nexus_os.agent import Agent
from nexus_os.gateway import Gateway, WhatsAppAdapter
from nexus_os.memory import Memory
from nexus_os.providers import MockProvider
from nexus_os.scenarios import ScenarioEngine, TaskQueue, split_task
from nexus_os.scheduler import CronScheduler
from nexus_os.skills import SkillManager
from nexus_os.tools import build_registry


def make_engine(d, script=None):
    root = Path(d)
    agent = Agent(MockProvider(script), build_registry(root / "ws"),
                  memory=Memory(root), skills=SkillManager(root / "skills"))
    return ScenarioEngine(agent, root), agent


class TestBackground(unittest.TestCase):
    def test_queue_persists_processes_notifies(self):
        with tempfile.TemporaryDirectory() as d:
            engine, agent = make_engine(d)
            sent = []
            engine.queue.notify = lambda s, c, t: sent.append((s, c, t))
            item = engine.queue.enqueue("calculate 6*7", "telegram", "42")
            # Persistence: a fresh queue object sees the queued item.
            again = TaskQueue(Path(d) / "background_queue.json")
            self.assertEqual(again.items[0]["status"], "queued")
            self.assertTrue(engine.queue.process_next(agent))
            done = engine.queue.list()[0]
            self.assertEqual((done["status"], done["result"]), ("done", "42"))
            self.assertEqual(sent[0][:2], ("telegram", "42"))
            self.assertFalse(engine.queue.process_next(agent))

    def test_cron_delivers_while_away(self):
        with tempfile.TemporaryDirectory() as d:
            engine, agent = make_engine(d)
            sched = CronScheduler(Path(d) / "cron.json")
            sched.add("daily", "calculate 2+3", every_seconds=3600,
                      notify_source="whatsapp", notify_chat_id="964")
            sent = []
            results = sched.run_due(agent, notify=lambda s, c, t:
                                    sent.append((s, c, t)))
            self.assertEqual(results[0]["answer"], "5")
            self.assertIn("daily", sent[0][2])

    def test_whatsapp_webhook_parse_and_queue(self):
        with tempfile.TemporaryDirectory() as d:
            engine, agent = make_engine(d)
            wa = WhatsAppAdapter(Gateway(agent, queue=engine.queue),
                                 queue=engine.queue)
            self.assertIn("not configured", wa.status())
            payload = {"entry": [{"changes": [{"value": {"messages": [
                {"from": "964700", "text": {"body": "calculate 3*3"}}]}}]}]}
            out = wa.handle_webhook(payload, background=True)
            self.assertIn("queued", out[0])
            engine.queue.process_next(agent)
            self.assertEqual(engine.queue.list()[0]["result"], "9")


class TestRolesTeamLearning(unittest.TestCase):
    def test_split_and_parallel_roles_progress(self):
        self.assertEqual(len(split_task("ابحث وحلل وقارن واكتب تقريرا "
                                        "كاملا عن مشروع تطبيق موقع")), 4)
        with tempfile.TemporaryDirectory() as d:
            engine, _ = make_engine(d)
            results = engine.delegate_roles("مهمة", roles=["researcher",
                                                           "tester"])
            self.assertEqual([r["status"] for r in results], ["done"] * 2)
            kinds = [e["kind"] for e in engine.progress]
            self.assertEqual(kinds.count("role_done"), 2)

    def test_team_interaction_and_alert_repair(self):
        with tempfile.TemporaryDirectory() as d:
            # Scripted brains: plan, execute, checker alerts, repair.
            engine, agent = make_engine(
                d, script=["خطة", "نفذت", "⚠️ خطأ مكتشف", "أصلحت وتحقق"])
            agent.subagent_provider = agent.provider
            agent.fast_provider = agent.provider
            out = engine.team_run("ابنِ شيئا")
            self.assertEqual(len(out["log"]), 4)  # + repair turn
            self.assertIn("أصلحت", out["final"])
            self.assertTrue(any(e["kind"] == "team_alert"
                                for e in engine.progress))

    def test_learning_and_one_touch_rerun(self):
        with tempfile.TemporaryDirectory() as d:
            engine, agent = make_engine(d)
            log = [{"tool": "calculator", "args": {"expression": "2+2"}}]
            out = engine.learn_from_run("أفضل الردود القصيرة دائما",
                                        "تم", tool_log=log)
            self.assertTrue(out["memory"] and out["user"] and out["skill"])
            self.assertIn("نجحت مهمة", agent.memory.facts.read())
            self.assertIn("تفضيل", agent.memory.user.read())
            # Approve proposed skill, then rerun it in one touch.
            agent.skills.approve("أفضل الردود القصيرة دائما")
            answer = engine.rerun_skill(agent.skills.list_skills()[0].name)
            self.assertTrue(answer)


class TestDataModels(unittest.TestCase):
    def test_verified_dataset_and_training_pack_isolated(self):
        with tempfile.TemporaryDirectory() as d:
            engine, _ = make_engine(d)
            result = engine.generate_examples("حساب", count=10, kind="math")
            lines = Path(result["file"]).read_text(
                encoding="utf-8").strip().splitlines()
            self.assertEqual(len(lines), 10)
            first = json.loads(lines[0])
            self.assertEqual(first["answer"], str(17 * 3))  # computed
            self.assertTrue(str(Path(result["file"])).startswith(d))
            pack = engine.training_pack(result["file"])
            self.assertTrue(Path(pack["script"]).exists())
            report = engine.token_report()
            self.assertIn("estimated_tokens_stored", report)


if __name__ == "__main__":
    unittest.main()
