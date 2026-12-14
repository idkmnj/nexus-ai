"""Conflict prevention: no duplicate/shadowed registrations across tools,
skills, models, providers and agents; selection stays unambiguous.

No real keys anywhere: provider rows are inserted directly with a dummy
sealed placeholder, and the 9-agent pipeline runs local-rules only.
"""
import os, re, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
for _k in list(os.environ):
    if _k.startswith("SABLE_ALLOW"):
        del os.environ[_k]
os.environ.pop("SABLE_REQUIRE_AUTH", None)
from modules import (agents, curated, db, global_api, pipeline, powertools,
                     providers, security, skills)

_d = Path(tempfile.mkdtemp(prefix="sable-conflict-test-"))
security.init_secret(_d)
db.init(_d)
USER = "conflict-test"


def _norm(s):
    return re.sub(r"[^a-z0-9]+", "_", str(s).lower()).strip("_")


class RegistryInvariants(unittest.TestCase):
    def test_tool_packs_register_without_loss_or_collision(self):
        from modules import (creative_tools, deep_tools, domain_tools,
                             field_tools, learning_tools, pro_tools,
                             science_tools, society_tools, specialist_tools)
        packs = [domain_tools.DOMAIN_TOOLS, deep_tools.DEEP_TOOLS,
                 field_tools.FIELD_TOOLS, learning_tools.LEARNING_TOOLS,
                 pro_tools.PRO_TOOLS, society_tools.SOCIETY_TOOLS,
                 creative_tools.CREATIVE_TOOLS, science_tools.SCIENCE_TOOLS,
                 specialist_tools.SPECIALIST_TOOLS]
        names = [n for p in packs for n in p]
        self.assertEqual(len(names), len(set(names)), "tool pack overlap")
        self.assertEqual(len(names), len({_norm(n) for n in names}))
        # base 17 + packs + sfm_animation + openmotion, nothing overwritten
        self.assertEqual(len(powertools.TOOLS), len(names) + 17 + 6)  # +sfm/openmotion/n8n/firecrawl/posthog/composio
        self.assertIn("sfm_animation", powertools.TOOLS)
        self.assertIn("openmotion", powertools.TOOLS)

    def test_merge_tools_refuses_collision(self):
        with self.assertRaises(ValueError):
            powertools._merge_tools({"hash": 1}, {"hash": 2})
        with self.assertRaises(ValueError):  # case/separator variant
            powertools._merge_tools({"unit_convert": 1}, {"Unit-Convert": 2})
        merged = powertools._merge_tools({"a": 1}, {"b": 2})
        self.assertEqual(merged, {"a": 1, "b": 2})

    def test_curated_catalog_unique_and_merge_dedupes_between_packs(self):
        names = [i["name"] for i in curated.CATALOG]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(len(names), len({_norm(n) for n in names}))
        self.assertEqual(len(curated.BY_NAME), len(names))
        merged = curated._merge_catalogs(
            [{"name": "alpha"}],
            [{"name": "beta"}, {"name": "gamma"}],
            [{"name": "Beta"}, {"name": "alpha"}, {"name": "delta"}])
        self.assertEqual([i["name"] for i in merged],
                         ["alpha", "beta", "gamma", "delta"])

    def test_models_providers_agents_roles_unique(self):
        self.assertEqual(len(providers.GROQ_MODELS),
                         len({m["id"] for m in providers.GROQ_MODELS}))
        keys = list(providers.CATALOG)
        self.assertEqual(len(keys), len({_norm(k) for k in keys}))
        ids = [a["id"] for a in agents.BUILTIN]
        self.assertEqual(len(ids), len(set(ids)))
        from modules.agent_prompts import PIPELINE_ROLES
        self.assertEqual([r for r, _ in pipeline.ROLES], list(PIPELINE_ROLES))
        self.assertEqual(len(pipeline.ROLES), 9)
        mcp = [t["name"] for t in global_api._mcp_tools()]
        self.assertEqual(len(mcp), len(set(mcp)))
        from modules import sable_next
        self.assertFalse(set(sable_next.TOOLS) & set(powertools.TOOLS))


class SkillRegistrationConflicts(unittest.TestCase):
    def test_create_cannot_hijack_curated_or_power(self):
        skills.list_skills(USER, limit=0)  # seed curated
        for name in ("ruff-code-review", "power:hash"):
            with self.assertRaises(ValueError, msg=name):
                skills.create(USER, {"name": name, "instructions": "hijack"})
        row = db.query_one(
            "SELECT instructions,source FROM skills WHERE user_id=? AND name=?",
            (USER, "ruff-code-review"))
        self.assertNotEqual(row["instructions"], "hijack")
        self.assertTrue(row["source"].startswith("curated:"))

    def test_own_skill_upsert_ok_case_variant_refused(self):
        skills.create(USER, {"name": "my-own-skill", "description": "v1"})
        out = skills.create(USER, {"name": "my-own-skill", "description": "v2"})
        self.assertEqual(out["description"], "v2")
        with self.assertRaises(ValueError):
            skills.create(USER, {"name": "My-Own-Skill", "description": "twin"})

    def test_external_shadow_not_listed_or_activatable(self):
        data = skills.list_skills(USER)
        local = {s["name"].lower() for s in data["local"]}
        external = {s["name"].lower() for s in data["external"]}
        self.assertFalse(local & external,
                         f"shadowed duplicates listed: {local & external}")
        all_names = [s["name"].lower() for s in data["skills"]]
        self.assertEqual(len(all_names), len(set(all_names)))
        # the real overlap in the linked index (frontend-design) must be
        # refused as an external activation: the local copy is the one
        # selection uses.
        ext, _meta = skills.load_external()
        shadowed = [e["name"] for e in ext if e["name"].lower() in local]
        for name in shadowed:
            with self.assertRaises(ValueError, msg=name):
                skills.activate_external(
                    USER, {"name": name, "enabled": True, "approved": True})


class AgentProviderModelConflicts(unittest.TestCase):
    def test_custom_agent_cannot_shadow_builtin(self):
        for name in ("Planner", "planner", "python-developer"):
            with self.assertRaises(ValueError, msg=name):
                agents.create_agent(USER, {"name": name})
        out = agents.create_agent(USER, {"name": "my-helper"})
        self.assertEqual(out["name"], "my-helper")

    def _provider_row(self, user, ptype, name, model, base="https://example.com/v1"):
        db.execute(
            "INSERT INTO providers(user_id,type,name,base_url,model,api_key_enc,"
            "created_at,updated_at) VALUES(?,?,?,?,?,'sealed-dummy',?,?) "
            "ON CONFLICT(user_id,name) DO UPDATE SET type=excluded.type,"
            "model=excluded.model,base_url=excluded.base_url",
            (user, ptype, name, base, model, db.now(), db.now()))

    def test_provider_name_one_registration(self):
        user = "conflict-provider"
        self._provider_row(user, "openai-compatible", "groq", "some-model")
        # re-typing without its own key must not reuse the stored key
        with self.assertRaises(ValueError):
            providers.save(user, {"type": "groq", "name": "groq",
                                  "model": "openai/gpt-oss-120b"})
        row = db.query_one("SELECT type FROM providers WHERE user_id=? AND name='groq'",
                           (user,))
        self.assertEqual(row["type"], "openai-compatible")
        # Colab session must not shadow the saved provider of same name
        with self.assertRaises(ValueError):
            providers.save(user, {"type": "colab", "name": "groq",
                                  "base_url": "https://example.com"})
        # '::' reserved for provider::model ids
        with self.assertRaises(ValueError):
            providers.save(user, {"type": "openai", "name": "a::b"})

    def test_model_only_reselect_preserves_custom_base(self):
        user = "conflict-base"
        self._provider_row(user, "groq", "groq", "openai/gpt-oss-20b",
                           base="https://proxy.example.com/v1")
        providers.save(user, {"type": "groq", "name": "groq",
                              "model": "openai/gpt-oss-120b"})
        row = db.query_one(
            "SELECT base_url,model FROM providers WHERE user_id=? AND name='groq'",
            (user,))
        self.assertEqual(row["base_url"], "https://proxy.example.com/v1")
        self.assertEqual(row["model"], "openai/gpt-oss-120b")

    def test_colliding_model_ids_stay_listed_and_selectable(self):
        user = "conflict-models"
        self._provider_row(user, "openai", "prov-a", "shared-model")
        self._provider_row(user, "mistral", "prov-b", "shared-model")
        self._provider_row(user, "openai", "prov-c", "sable")
        ids = [m["id"] for m in global_api.list_models(user)["data"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn("shared-model", ids)
        self.assertIn("prov-b::shared-model", ids)
        self.assertIn("prov-c::sable", ids)
        self.assertEqual(ids.count("sable"), 1)
        seen = {}

        def fake_chat(u, ws, body):
            seen.update(body)
            return {"reply": "ok", "usage": {"provider": "x", "model": "y"},
                    "routing": [], "skills_used": [], "review": None}

        status, _payload, _sse = global_api.chat_completions(
            user, _d, {"model": "prov-b::shared-model",
                       "messages": [{"role": "user", "content": "hi"}]},
            fake_chat)
        self.assertEqual(status, 200)
        self.assertEqual(seen.get("provider"), "prov-b")
        self.assertEqual(seen.get("model"), "shared-model")


class NineAgentPipelineRealBatch(unittest.TestCase):
    def test_pipeline_nine_agents_review_and_fix(self):
        ws = _d / "ws"
        ws.mkdir(exist_ok=True)
        out = pipeline.run_pipeline(
            "conflict-pipeline", ws,
            {"task": "اكتب دالة بايثون factorial لحساب المضروب وراجع الكود واختبره",
             "use_model": False})
        self.assertEqual(len(out["steps"]), 9)
        self.assertEqual([s["agent"] for s in out["steps"]],
                         [r for r, _ in pipeline.ROLES])
        self.assertTrue(all(s["review_of_previous"] for s in out["steps"]))
        self.assertEqual(out["qa_status"], "done", out["reply"])
        self.assertTrue(out["self_check"]["files_exist"])
        self.assertLessEqual(len(out["skills_used"]), 3)
        names = [s["name"] for s in out["skills_used"]]
        self.assertEqual(len(names), len(set(names)))
        print("pipeline skills:", names, "fixes:", out["self_check"],
              "ms:", out["duration_ms"])


if __name__ == "__main__":
    unittest.main()
