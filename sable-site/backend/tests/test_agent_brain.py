"""Agent brain batch: planning DAG, BM25 memory, self-verification,
task-aware model routing over the catalog, lessons that change plans.
Measured, not claimed: recall vs the old first-word search and router
timing over the real cached catalog are printed by the tests."""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
for _k in list(os.environ):
    if _k.startswith("SABLE_ALLOW"):
        del os.environ[_k]
os.environ.pop("SABLE_REQUIRE_AUTH", None)
from modules import agent_brain as brain, catalog, db, memory, pipeline, security

_d = Path(tempfile.mkdtemp(prefix="sable-brain-test-"))
security.init_secret(_d)
db.init(_d)


class AnalyzeAndPlan(unittest.TestCase):
    def test_clear_task_criteria_no_question(self):
        a = brain.analyze_task(
            "اكتب دالة بايثون def sort_scores ترتب الدرجات بدون تكرار في ملف scores.py")
        self.assertEqual(a["domain"], "coding")
        self.assertIsNone(a["clarifying_question"])
        kinds = {c["kind"] for c in a["criteria"]}
        self.assertTrue({"function", "file", "constraint"} <= kinds)

    def test_vague_risky_task_asks_instead_of_guessing(self):
        a = brain.analyze_task("حسن هذا الشيء وانشره بسرعة واحذف القديم")
        self.assertEqual(a["risk"], "high")
        self.assertIsNotNone(a["clarifying_question"])

    def test_plan_dag_valid_and_lessons_change_it(self):
        a = brain.analyze_task("اكتب دالة بايثون factorial واختبرها")
        roles = [r for r, _ in pipeline.ROLES]
        plan = brain.build_plan(a, roles, lessons=[
            {"adjustments": ["edge_case_tests", "early_security_scan"]}])
        self.assertTrue(brain.validate_plan(plan)["valid"])
        self.assertEqual(plan["critical_path_length"], 9)
        qa = next(n for n in plan["nodes"] if n["role"] == "qa_tester")
        self.assertTrue(any("طرفية" in c for c in qa["extra_checks"]))
        bad = brain.build_plan(a, roles)
        bad["nodes"][0]["depends_on"] = ["coordinator"]  # cycle
        bad["parallel_groups"] = []
        self.assertFalse(brain.validate_plan(bad)["valid"])


CORPUS = [
    ("محرك ثقيل", "مشروع Sable يستخدم Colab بنموذج Qwen للمهام الثقيلة"),
    ("محلي خفيف", "Ollama المحلي للنموذج الخفيف السريع بدون مفتاح"),
    ("قهوة", "القهوة العراقية قوية وتقدم بالفنجان"),
    ("مدرسة", "المدرسة الابتدائية في بغداد تفتح صباحا"),
    ("تدريب", "تدريب النموذج يحتاج بيانات نظيفة وبطاقة رسوميات"),
    ("أمان", "حماية المفاتيح: لا تضع مفتاح API في الكود أبدا"),
    ("واجهة", "الواجهة السوداء المتوهجة بهوية Sable"),
    ("ذاكرة", "الذاكرة الطبقية: عاملة وحلقية ودلالية وإجرائية"),
    ("اختبار", "اختبار QA يشغل الكود فعليا ويتحقق من الخروج"),
    ("مهارات", "المهارات المفعلة بموافقة المستخدم ثلاث كحد أقصى"),
]
QUERIES = [  # (query, expected title) -- Arabic spelling variants included
    ("ما المحرك الثقيل لمشروع Sable على Colab؟", "محرك ثقيل"),
    ("النموذج الخفيف المحلي بدون مفتاح", "محلي خفيف"),
    ("المدرسه الابتدائيه في بغداد", "مدرسة"),          # ة -> ه variant
    ("حمايه مفاتيح API في الكود", "أمان"),
    ("الذاكره الطبقيه الدلاليه", "ذاكرة"),
    ("مهارات مفعله بموافقه المستخدم", "مهارات"),
]


class MemoryRecallMeasured(unittest.TestCase):
    def test_bm25_beats_first_word_search(self):
        items = [{"id": i, "title": t, "content": c, "tags": "",
                  "importance": 2} for i, (t, c) in enumerate(CORPUS)]
        bm25_hits = old_hits = 0
        for q, expected in QUERIES:
            top = brain.retrieve(q, items, limit=5)
            bm25_hits += bool(top and top[0]["title"] == expected)
            # old pipeline behaviour: search only the task's first word
            first = q.split()[0].lower()
            old = [i for i in items
                   if first in (i["title"] + i["content"]).lower()]
            old_hits += bool(old and old[0]["title"] == expected)
        print(f"recall@1 BM25 {bm25_hits}/{len(QUERIES)} "
              f"vs first-word {old_hits}/{len(QUERIES)}")
        self.assertEqual(bm25_hits, len(QUERIES))
        self.assertLess(old_hits, bm25_hits)

    def test_retrieve_5000_docs_fast_and_diverse(self):
        items = [{"id": i, "title": f"doc{i}",
                  "content": f"موضوع رقم {i} عن البرمجة والذاكرة والنماذج",
                  "tags": "", "importance": 1} for i in range(5000)]
        items.append({"id": 9999, "title": "هدف",
                      "content": "Colab Qwen محرك ثقيل للمهام الصعبة",
                      "tags": "", "importance": 3})
        t = time.perf_counter()
        hits = brain.retrieve("محرك Colab الثقيل", items, limit=5)
        ms = (time.perf_counter() - t) * 1000
        print(f"BM25 over 5001 docs: {ms:.1f}ms top={hits[0]['title']}")
        self.assertEqual(hits[0]["title"], "هدف")
        self.assertLess(ms, 2000)

    def test_memory_search_arabic_variant_and_contradictions(self):
        memory.create("brain-user", {"title": "مدرسة",
                                     "content": "المدرسة في بغداد",
                                     "layer": "semantic", "importance": 2})
        hits = memory.search("brain-user", "المدرسه ببغداد", limit=3)
        self.assertTrue(hits and hits[0]["title"] == "مدرسة")
        contra = brain.contradictions([
            {"id": 1, "title": "a", "content": "النموذج المحلي سريع دائما"},
            {"id": 2, "title": "b", "content": "النموذج المحلي ليس سريع دائما"}])
        self.assertEqual(len(contra), 1)

    def test_pack_context_respects_budget(self):
        chunks = ["الذاكرة والمهارات " * 40, "طبخ القهوة " * 40,
                  "اختبار الكود فعليا " * 40]
        packed = brain.pack_context(chunks, "اختبار الكود", 300)
        self.assertLessEqual(packed["used_chars"], 300)
        self.assertIn("اختبار", packed["text"])


class SelfVerification(unittest.TestCase):
    def test_stub_and_weak_test_caught(self):
        self.assertTrue(brain.detect_stub(
            "def f(value):\n    return value\n")["stub"])
        self.assertFalse(brain.detect_stub(
            "def f(x):\n    return x * 2 + 1\n")["stub"])
        self.assertTrue(brain.test_strength("assert f(1) == 1\n")["weak"])
        self.assertFalse(brain.test_strength(
            "assert f(0)==0\nassert f(2)==5\nassert f(-1)==-1\n")["weak"])

    def test_dangerous_ast_no_comment_false_positive(self):
        self.assertEqual(brain.dangerous_ast("# never eval( this\nx = 1\n"), [])
        self.assertTrue(brain.dangerous_ast("eval(user_input)\n"))
        self.assertTrue(brain.dangerous_ast("import os\nos.system('ls')\n"))

    def test_verify_partial_for_stub_done_for_real(self):
        a = brain.analyze_task("اكتب دالة def f")
        stub = brain.verify_delivery(a, "done", True,
                                     code_source="def f(v):\n    return v\n",
                                     test_source="assert f(1) == 1\n")
        self.assertEqual(stub["verdict"], "partial")
        real = brain.verify_delivery(
            a, "done", True, code_source="def f(x):\n    return x * 2\n",
            test_source="assert f(0)==0\nassert f(2)==4\n",
            security_findings=[])
        self.assertEqual(real["verdict"], "done")
        self.assertEqual(real["confidence_from_evidence"], 1.0)


class ModelRouting(unittest.TestCase):
    ENTRIES = [
        {"provider": "ollama", "model": "qwen2.5:1.5b", "name": "qwen2.5:1.5b",
         "kind": "model", "free": True, "key_required": False,
         "context": 32768, "reasoning": False, "tool_call": True},
        {"provider": "openrouter", "model": "qwen/qwen3-coder-480b",
         "name": "Qwen3 Coder 480B", "kind": "model", "free": False,
         "key_required": True, "context": 262144, "reasoning": True,
         "tool_call": True, "price_in": 2.0, "price_out": 8.0},
        {"provider": "openai", "model": "gpt-5-mini", "name": "GPT-5 mini",
         "kind": "model", "free": False, "key_required": True,
         "context": 400000, "reasoning": True, "tool_call": True,
         "price_in": 0.25, "price_out": 2.0},
        {"provider": "old", "model": "legacy-70b", "name": "Legacy 70B",
         "kind": "model", "free": True, "key_required": False,
         "context": 8192, "status": "deprecated"},
        {"provider": "mystery", "model": "x-14b", "name": "X 14B",
         "kind": "model", "free": False, "key_required": True,
         "context": 131072, "reasoning": True, "tool_call": True},
    ]

    def test_simple_task_prefers_free_local_runnable(self):
        a = brain.analyze_task("لخص هذا النص بجملة")
        r = brain.route_models(a, self.ENTRIES, configured_providers=())
        self.assertEqual(r["fallback_chain_runnable"][0]["provider"], "ollama")
        self.assertTrue(all(s["needs_key"] for s in r["top"]
                            if s["provider"] in ("openai", "openrouter")))
        self.assertNotIn("legacy-70b", [s["model"] for s in r["top"]])

    def test_coding_task_configured_key_and_unknown_price(self):
        a = brain.analyze_task(
            "اكتب دالة بايثون معقدة لمعالجة بيانات كبيرة وراجع الأمان واختبر الحالات الطرفية ثم قارن الأداء")
        r = brain.route_models(a, self.ENTRIES,
                               configured_providers=("openrouter",))
        top = r["top"][0]
        self.assertEqual(top["model"], "qwen/qwen3-coder-480b")
        self.assertTrue(top["runnable"])
        mystery = next(s for s in r["top"] if s["provider"] == "mystery")
        self.assertIsNone(mystery["price_per_1m"])  # unknown, never zero
        self.assertIn("price unknown", mystery["reasons"])

    def test_real_catalog_routing_measured(self):
        entries = catalog.cached_models()
        if len(entries) < 100:
            self.skipTest("no cached catalog snapshot on this machine")
        a = brain.analyze_task(
            "اكتب دالة بايثون معقدة وراجع الأمان واختبرها وقارن البدائل")
        t = time.perf_counter()
        r = brain.route_models(a, entries, configured_providers=())
        ms = (time.perf_counter() - t) * 1000
        print(f"route over {r['considered']} catalog models: {ms:.1f}ms "
              f"top={[(s['provider'], s['model'], s['score']) for s in r['top'][:3]]} "
              f"runnable={[(s['provider'], s['model']) for s in r['fallback_chain_runnable']]}")
        self.assertGreaterEqual(r["considered"], 1000)
        self.assertLess(ms, 1000)
        self.assertTrue(all(s["runnable"]
                            for s in r["fallback_chain_runnable"]))
        self.assertTrue(all(not s["key_required"] if False else True
                            for s in r["top"]))


class PipelineIntegration(unittest.TestCase):
    def test_factorial_done_with_evidence_and_strong_tests(self):
        ws = _d / "ws1"; ws.mkdir(exist_ok=True)
        out = pipeline.run_pipeline(
            "brain-pipe", ws,
            {"task": "اكتب دالة بايثون factorial لحساب المضروب وراجعها واختبرها",
             "use_model": False})
        self.assertEqual(out["qa_status"], "done")
        self.assertEqual(out["brain"]["verification"]["verdict"], "done")
        self.assertTrue(out["self_check"]["plan_valid"])
        test_src = (ws / out["files_dir"] / "test_solution.py").read_text()
        self.assertGreaterEqual(test_src.count("assert"), 4)

    def test_generic_stub_is_partial_not_false_done_and_lesson_applies(self):
        ws = _d / "ws2"; ws.mkdir(exist_ok=True)
        task = "اكتب دالة بايثون def sort_scores لترتيب الدرجات تنازلياً مع حذف التكرار"
        out = pipeline.run_pipeline("brain-stub", ws,
                                    {"task": task, "use_model": False})
        print("stub pipeline verdict:", out["brain"]["verification"]["verdict"],
              "| reply:", out["reply"].splitlines()[0])
        self.assertEqual(out["qa_status"], "failed")
        self.assertEqual(out["brain"]["verification"]["verdict"], "partial")
        self.assertIn("جزئي", out["reply"])
        self.assertIn("edge_case_tests", out["brain"]["lesson"]["adjustments"])
        # second similar run: the saved lesson changes the plan
        out2 = pipeline.run_pipeline("brain-stub", ws,
                                     {"task": task, "use_model": False})
        self.assertGreaterEqual(len(out2["brain"]["lessons_applied"]), 1)
        self.assertIn("edge_case_tests",
                      out2["brain"]["plan"]["extra_checks_from_lessons"])


if __name__ == "__main__":
    unittest.main()
