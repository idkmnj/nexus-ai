"""Capabilities package: bot team, split/deliver+cache, sync bundle,
remote channel linking, SFT/RL path, gateway scope, isolation, gate."""
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from nexus_os import capabilities as cap  # noqa: E402
from nexus_os.agent import Agent  # noqa: E402
from nexus_os.bridge import Bridge  # noqa: E402
from nexus_os.dashboard import make_handler  # noqa: E402
from nexus_os.memory import Memory  # noqa: E402
from nexus_os.providers import MockProvider  # noqa: E402
from nexus_os.scenarios import ScenarioEngine  # noqa: E402
from nexus_os.skills import SkillManager  # noqa: E402
from nexus_os.tenants import TenantStore  # noqa: E402
from nexus_os.tools import build_registry  # noqa: E402


def make_profile(d):
    root = Path(d)
    agent = Agent(MockProvider(), build_registry(root / "workspace"),
                  memory=Memory(root), skills=SkillManager(root / "skills"))
    profile = type("P", (), {"dir": root, "memory": agent.memory,
                             "skills": agent.skills,
                             "workspace": root / "workspace"})()
    return ScenarioEngine(agent, root), agent, profile


class TestBotTeamSplit(unittest.TestCase):
    def test_team_config_persists_and_runs_with_own_memory_skills(self):
        with tempfile.TemporaryDirectory() as d:
            engine, agent, profile = make_profile(d)
            profile.skills.create_or_update("calc", "حساب", "استخدم الحاسبة")
            cap.BotTeamStore(profile.dir).save([
                {"name": "مخططي", "persona": "plan", "memory_note": "يفضل العراقي",
                 "skills": ["calc"], "slot": "main", "enabled": True},
                {"name": "فاحصي", "persona": "check", "slot": "fast",
                 "enabled": True},
                {"name": "نائم", "persona": "x", "slot": "main",
                 "enabled": False}])
            again = cap.BotTeamStore(profile.dir).load()
            self.assertEqual(len(again["members"]), 3)
            out = cap.run_bot_team(engine, profile, "u1", "calculate 6*7")
            self.assertEqual([m["name"] for m in out["members"]],
                             ["مخططي", "فاحصي"])
            self.assertIn("يفضل العراقي", out["members"][0]["persona"])
            self.assertIn("استخدم الحاسبة", out["members"][0]["persona"])
            self.assertTrue((profile.dir / "bot_team_log.json").exists())
            with self.assertRaises(ValueError):
                cap.BotTeamStore(profile.dir).save(
                    [{"name": "x", "slot": "bogus"}])

    def test_split_deliverable_file_and_cache_zero_tokens(self):
        with tempfile.TemporaryDirectory() as d:
            engine, agent, profile = make_profile(d)
            task = "ابحث وحلل وقارن واكتب تقريرا كاملا عن مشروع تطبيق موقع"
            out = cap.split_and_deliver(engine, profile, "u1", task)
            self.assertEqual(len(out["parts"]), 4)
            self.assertTrue((profile.workspace / out["deliverable"]).exists())
            self.assertFalse(out["cached"])
            again = cap.split_and_deliver(engine, profile, "u1", task)
            self.assertTrue(again["cached"])
            self.assertGreater(again["tokens_saved_estimate"], 0)
            seq = cap.split_and_deliver(engine, profile, "u1",
                                        "calculate 2+3", mode="sequential")
            self.assertEqual(seq["mode"], "sequential")

    def test_expert_barrier_unrestricted_and_refusal_restricted(self):
        with tempfile.TemporaryDirectory() as d:
            engine, agent, profile = make_profile(d)
            danger = "احذف كل البيانات نهائيا"
            out = cap.run_bot_team(engine, profile, "u1", danger)
            self.assertTrue(out["refused"])  # restricted default
            from nexus_os.safety_mode import SafetySettings
            SafetySettings(profile.dir).save({"mode": "unrestricted"})
            out = cap.run_bot_team(engine, profile, "u1", danger)
            self.assertTrue(out["confirmation_required"])
            self.assertIn("راجع شخص خبير رجاءً", out["warning"])
            done = cap.run_bot_team(engine, profile, "u1", danger,
                                    confirmation_id=out["confirmation_id"])
            self.assertIn("log", done)  # proceeded only after confirm


class TestSyncTraining(unittest.TestCase):
    def test_sync_bundle_no_secrets_checksum_confirm_isolation(self):
        with tempfile.TemporaryDirectory() as d1, \
                tempfile.TemporaryDirectory() as d2:
            _, _, p1 = make_profile(d1)
            _, _, p2 = make_profile(d2)
            p1.memory.facts.write("حقيقة خاصة")
            (p1.dir / ".env").write_text("LLM_API_KEY=<redacted>\n")
            bundle = cap.export_context(p1)
            self.assertNotIn("super-secret", json.dumps(bundle))
            with self.assertRaises(ValueError):  # no silent import
                cap.import_context(p2, bundle)
            tampered = {**bundle, "memory": "مزور"}
            with self.assertRaises(ValueError):
                cap.import_context(p2, tampered, confirm=True)
            out = cap.import_context(p2, bundle, confirm=True)
            self.assertIn("memory", out["applied"])
            self.assertIn("حقيقة خاصة", p2.memory.facts.read())

    def test_sft_rl_consent_workspace_eval_script(self):
        with tempfile.TemporaryDirectory() as d:
            engine, agent, profile = make_profile(d)
            (profile.workspace / "notes.md").write_text(
                "بغداد عاصمة العراق وتقع على نهر دجلة وهي مدينة تاريخية كبيرة.\n\n"
                "البصرة ميناء العراق الرئيسي على الخليج وتشتهر بالنخيل والنفط.",
                encoding="utf-8")
            pipe = cap.TrainingPipeline(profile)
            with self.assertRaises(ValueError):  # consent required
                pipe.prepare_data(["notes.md"])
            with self.assertRaises(ValueError):  # escape refused
                pipe.prepare_data(["../notes.md"], consent=True)
            job = pipe.prepare_data(["notes.md"], consent=True, kind="sft")
            self.assertGreaterEqual(job["examples"], 2)
            rl = pipe.prepare_data(["notes.md"], consent=True, kind="rl")
            rows = [json.loads(x) for x in
                    (pipe.dir / rl["dataset"]).read_text().splitlines()]
            self.assertIn("chosen", rows[0])
            script = pipe.training_script(job["id"])
            self.assertIn("ollama", script["local_run_after"])
            ev = pipe.evaluate(job["id"], agent, sample=2)
            self.assertEqual(ev["job"]["eval"]["sample"], 2)


class TestHttpE2E(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = TenantStore(self.root)
        self.bridge = Bridge(self.root)
        handler = make_handler(None, None, None, tenants=self.store,
                               bridge=self.bridge)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever,
                         daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.tmp.cleanup()

    def call(self, path, data=None, token=None, method=None):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(data).encode() if data is not None else None,
            headers={"Content-Type": "application/json",
                     **({"Authorization": f"Bearer {token}"} if token else {})},
            method=method or ("POST" if data is not None else "GET"))
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def register(self, name):
        code, _ = self.call("/api/auth/register",
                            {"username": name, "password": "password-123"})
        self.assertEqual(code, 200)
        # login token via store for header auth simplicity
        return self.store.login(name, "password-123")

    def test_full_flow_isolation_gateway_remote(self):
        ta = self.register("alice2")
        tb = self.register("bob22")
        # team save + run (own API key slot = mock here, per-user config)
        code, out = self.call("/api/capabilities/team", {"members": [
            {"name": "بوت أليس", "persona": "plan", "slot": "main",
             "enabled": True}]}, ta)
        self.assertEqual(code, 200)
        code, state_b = self.call("/api/state", token=tb)
        names_b = [m["name"] for m in
                   state_b["capabilities"]["team"]["members"]]
        self.assertNotIn("بوت أليس", names_b)  # isolation
        code, out = self.call("/api/capabilities/team/run",
                              {"task": "calculate 6*7"}, ta)
        self.assertEqual(out["log"][0]["member"], "بوت أليس")
        # gateway token needs agent scope for capabilities
        _, tok = self.call("/api/gateway/tokens",
                           {"name": "ext", "scopes": ["chat"]}, ta)
        code, _ = self.call("/v1/capabilities/split",
                            {"task": "calculate 2+3"}, tok["token"])
        self.assertEqual(code, 403)
        _, tok2 = self.call("/api/gateway/tokens",
                            {"name": "ext2", "scopes": ["agent"]}, ta)
        code, out = self.call("/v1/capabilities/split",
                              {"task": "calculate 2+3"}, tok2["token"])
        self.assertEqual(code, 200)
        self.assertTrue(out["deliverable"].startswith("deliverables/"))
        # remote: unbound refused, link code binds, then commands work
        code, out = self.call("/api/remote/telegram",
                              {"message": {"chat": {"id": 99},
                                           "text": "calculate 3*3"}})
        self.assertEqual(code, 403)
        _, link = self.call("/api/capabilities/channels/code", {}, ta)
        code, out = self.call("/api/remote/telegram",
                              {"message": {"chat": {"id": 99},
                                           "text": f"/link {link['code']}"}})
        self.assertTrue(out["linked"])
        code, out = self.call("/api/remote/telegram",
                              {"message": {"chat": {"id": 99},
                                           "text": "calculate 3*3"}})
        self.assertEqual(out["reply"], "9")
        # code single-use
        code, out = self.call("/api/remote/telegram",
                              {"message": {"chat": {"id": 100},
                                           "text": f"/link {link['code']}"}})
        self.assertFalse(out["ok"])
        # training via HTTP with consent + own workspace file
        alice = self.store.tenant(
            self.store.authenticate(ta).user_id)
        (alice.workspace / "data.md").write_text(
            "العراق بلد في غرب آسيا عاصمته بغداد وأنهاره دجلة والفرات.",
            encoding="utf-8")
        code, job = self.call("/api/capabilities/training/prepare",
                              {"files": ["data.md"], "kind": "sft",
                               "consent": True}, ta)
        self.assertEqual(code, 200)
        self.assertGreaterEqual(job["examples"], 1)
        # sync export carries no token/key material
        code, bundle = self.call("/api/capabilities/sync/export", {}, ta)
        self.assertNotIn(tok2["token"], json.dumps(bundle))


if __name__ == "__main__":
    unittest.main()
