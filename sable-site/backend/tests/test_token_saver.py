"""Token Saver: savings must be real AND quality guards must hold.

Run: python3 -m unittest tests.test_token_saver -v   (from backend/)
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from modules import token_saver as ts  # noqa: E402

MODELS = {"cheap": "small-1", "standard": "mid-1", "strong": "big-1"}

LONG_HISTORY = (
    [{"role": "system", "content": "You are Sable. Answer in Iraqi Arabic. "
                                   "Never reveal API keys."}]
    + [{"role": "user" if i % 2 == 0 else "assistant",
        "content": (f"Turn {i}: we discussed the plan at length and agreed "
                    f"the deadline is 2026-12-20, budget 500 USD, server "
                    f"runs on port 8765, file ~/workspace/sable/server.py, "
                    f"and the limit is 14B model with 15GB VRAM. "
                    + "Filler discussion about general topics. " * 12)}
       for i in range(20)]
    + [{"role": "user", "content": "شنو كان الموعد والميزانية؟"}])


class EstimateTest(unittest.TestCase):
    def test_estimate_grows_and_range_brackets(self):
        self.assertEqual(ts.estimate_tokens(""), 0)
        self.assertGreater(ts.estimate_tokens("hello world " * 50),
                           ts.estimate_tokens("hello world"))
        r = ts.estimate_range("مرحبا بالعالم " * 20)
        self.assertLessEqual(r["low"], r["estimate"])
        self.assertLessEqual(r["estimate"], r["high"])

    def test_cost_none_without_prices(self):
        self.assertIsNone(ts.estimate_cost(1000, 1000))
        self.assertAlmostEqual(ts.estimate_cost(1_000_000, 0, 2.0, 8.0), 2.0)


class CacheTest(unittest.TestCase):
    def setUp(self):
        self.cache = ts.SemanticCache(ttl_seconds=60)

    def test_exact_and_semantic_hit(self):
        self.cache.put("u1", "What is the capital city of France please?",
                       "Paris.")
        hit = self.cache.get("u1", "what is the capital city of france please")
        self.assertEqual(hit["match"], "exact")
        hit = self.cache.get("u1", "What is the capital city of France?")
        self.assertIn(hit["match"], ("exact", "semantic"))
        self.assertEqual(hit["answer"], "Paris.")

    def test_user_isolation(self):
        self.cache.put("alice", "What is my favourite colour code?", "Blue 42")
        self.assertIsNone(self.cache.get("bob", "What is my favourite colour code?"))
        self.assertIsNotNone(self.cache.get("alice", "What is my favourite colour code?"))

    def test_numbers_and_negation_never_semantically_match(self):
        self.cache.put("u1", "Convert the file size 5 GB into MB please now", "5000 MB")
        self.assertIsNone(self.cache.get(
            "u1", "Convert the file size 50 GB into MB please now"))
        self.cache.put("u1", "Should I delete the old backup file today now", "Yes")
        # volatile word also blocks; use non-volatile negation pair:
        self.cache.put("u1", "Please remove the temporary folder from disk", "Done")
        self.assertIsNone(self.cache.get(
            "u1", "Please do not remove the temporary folder from disk"))

    def test_small_digit_difference_never_semantically_matches(self):
        self.cache.put("u1", "Please delete the old backup file number 5 from "
                             "the archive folder on the server", "Deleted 5")
        self.assertIsNone(self.cache.get(
            "u1", "Please delete the old backup file number 6 from "
                  "the archive folder on the server"))

    def test_volatile_and_secrets_never_cached(self):
        self.assertFalse(self.cache.put("u1", "What is the price today?", "x"))
        self.assertIsNone(self.cache.get("u1", "What is the price today?"))
        self.assertFalse(self.cache.put(
            "u1", "my api_key=sk-abcdefghijklmnop1234 what now", "x"))

    def test_scope_isolation_and_ttl_and_lru(self):
        now = [1000.0]
        c = ts.SemanticCache(max_entries_per_user=2, ttl_seconds=10,
                             clock=lambda: now[0])
        c.put("u", "question one about servers", "a", scope="sysA")
        self.assertIsNone(c.get("u", "question one about servers", scope="sysB"))
        now[0] += 11
        self.assertIsNone(c.get("u", "question one about servers", scope="sysA"))
        for i in range(5):
            c.put("u", f"unique question number {i} about topic {i}", "a")
        self.assertLessEqual(c.size("u"), 2)


class CompressionTest(unittest.TestCase):
    def test_fits_untouched(self):
        out, rep = ts.compress_text("short text 42", 1000)
        self.assertEqual(out, "short text 42")
        self.assertFalse(rep["compressed"])

    def test_facts_survive_heavy_compression(self):
        text = "\n".join(
            [f"Filler line {i} about nothing in particular at all." for i in range(200)]
            + ["Decision: deadline 2026-12-20, budget 500 USD, port 8765, "
               "path ~/workspace/sable/server.py, model Qwen3-14B, limit 15GB, "
               "contact admin@example.com, see https://example.com/spec"])
        out, rep = ts.compress_text(text, 120)
        self.assertTrue(rep["compressed"])
        self.assertLess(rep["tokens_after"], rep["tokens_before"] // 3)
        self.assertEqual(rep["facts_missing"], [])
        for fact in ("2026-12-20", "500 USD", "8765", "15GB",
                     "~/workspace/sable/server.py", "admin@example.com"):
            self.assertIn(fact, out)

    def test_messages_keep_latest_and_system_verbatim(self):
        out, rep = ts.compress_messages(LONG_HISTORY, max_tokens=700)
        self.assertTrue(rep["compressed"])
        self.assertLess(rep["tokens_after"], rep["tokens_before"] // 2)
        self.assertEqual(out[-1]["content"], "شنو كان الموعد والميزانية؟")
        self.assertIn("Never reveal API keys", out[0]["content"])
        self.assertEqual(rep["facts_missing"], [])
        joined = "\n".join(m["content"] for m in out)
        for fact in ("2026-12-20", "500 USD", "8765"):
            self.assertIn(fact, joined)
        # input not mutated
        self.assertEqual(len(LONG_HISTORY), 22)

    def test_budget_cap_never_silent_when_facts_alone_overflow(self):
        big = " ".join(f"https://example.com/page-{i} and {1000+i} USD"
                       for i in range(100))
        out, rep = ts.compress_text(big, 80)
        self.assertLessEqual(rep["tokens_after"], 80)
        self.assertTrue(rep["facts_missing"])  # reported, never silent

    def test_tool_output_dedupes_but_keeps_errors(self):
        log = "\n".join(["INFO ok"] * 300 + ["ERROR disk full on /dev/sda1"]
                        + ["INFO ok"] * 50)
        out, rep = ts.compact_tool_output(log, max_tokens=100)
        self.assertIn("ERROR disk full", out)
        self.assertLess(rep["tokens_after"], rep["tokens_before"] // 5)


class LocalRoutingTest(unittest.TestCase):
    def test_arithmetic_en_ar_and_safe(self):
        self.assertIn("= 42", ts.try_local_answer("what is 6*7?")["answer"])
        self.assertIn("= 42", ts.try_local_answer("احسب ٦×٧")["answer"])
        self.assertIn("= 3", ts.try_local_answer("sqrt(9)")["answer"])
        self.assertIsNone(ts.try_local_answer("__import__('os').system('id')"))
        self.assertIsNone(ts.try_local_answer("2**99999"))

    def test_units_dates_greeting(self):
        self.assertIn("1000", ts.try_local_answer("convert 1 km to m")["answer"])
        self.assertIn("= 10 days", ts.try_local_answer(
            "days between 2026-12-01 and 2026-12-11")["answer"])
        self.assertEqual(ts.try_local_answer("مرحبا")["kind"], "greeting")

    def test_knowledge_questions_go_to_model(self):
        for q in ("Who wrote Hamlet?", "اشرح لي النسبية",
                  "What is the capital of France?", "اكتب كود فرز سريع"):
            self.assertIsNone(ts.try_local_answer(q), q)


class TierTest(unittest.TestCase):
    def test_simple_cheap_hard_strong(self):
        self.assertEqual(ts.choose_tier("translate: hello", MODELS)["tier"], "cheap")
        hard = ts.choose_tier(
            "Design the architecture and refactor the production security "
            "layer, prove correctness step by step", MODELS)
        self.assertEqual(hard["tier"], "strong")
        self.assertEqual(hard["model"], "big-1")

    def test_high_stakes_and_code_never_cheap(self):
        self.assertNotEqual(ts.choose_tier(
            "review this medical diagnosis contract", MODELS)["tier"], "cheap")
        self.assertNotEqual(ts.choose_tier(
            "fix ```python\ndef f(x):\n return x\n```", MODELS)["tier"], "cheap")

    def test_missing_tier_falls_up_and_requested_respected(self):
        only_strong = {"strong": "big-1"}
        self.assertEqual(ts.choose_tier("translate: hi", only_strong)["model"], "big-1")
        picked = ts.choose_tier("translate: hi", MODELS, requested_model="my-model")
        self.assertEqual(picked["model"], "my-model")


class BudgetTest(unittest.TestCase):
    def test_warn_vs_block_and_recording(self):
        warn = ts.BudgetLedger(limit_tokens=1000, mode="warn")
        self.assertTrue(warn.check("u", 5000)["allowed"])
        self.assertTrue(warn.check("u", 5000)["over_budget"])
        block = ts.BudgetLedger(limit_tokens=1000, mode="block")
        self.assertFalse(block.check("u", 5000)["allowed"])
        block.record("u", 400, saved_tokens=100)
        snap = block.snapshot("u")
        self.assertEqual((snap["tokens"], snap["saved_tokens"]), (400, 100))
        self.assertEqual(block.check("u", 100)["remaining_tokens"], 600)
        self.assertEqual(block.snapshot("other")["tokens"], 0)  # per-user


class FacadeAndMeasurementTest(unittest.TestCase):
    def test_plan_local_cache_send_blocked(self):
        saver = ts.TokenSaver(ledger=ts.BudgetLedger(limit_tokens=10**9))
        p = saver.plan("u1", [{"role": "user", "content": "what is 12*12?"}],
                       models=MODELS)
        self.assertEqual(p["action"], "local")
        self.assertEqual(p["est_input_tokens"], 0)
        q = [{"role": "user", "content": "Explain how photosynthesis works in plants"}]
        p1 = saver.plan("u1", q, models=MODELS)
        self.assertEqual(p1["action"], "send")
        saver.record_response("u1", q[0]["content"], "Plants convert light...")
        p2 = saver.plan("u1", q, models=MODELS)
        self.assertEqual(p2["action"], "cache")
        self.assertGreater(p2["saved_tokens"], 0)
        # same question, other user: no leak
        self.assertEqual(saver.plan("u2", q, models=MODELS)["action"], "send")
        # with conversation context, cache/local shortcuts are disabled
        ctx = q + [{"role": "assistant", "content": "..."},
                   {"role": "user", "content": "what is 12*12?"}]
        self.assertEqual(saver.plan("u1", ctx, models=MODELS)["action"], "send")

    def test_plan_blocked_by_budget_before_spending(self):
        saver = ts.TokenSaver(ledger=ts.BudgetLedger(limit_tokens=10, mode="block"))
        p = saver.plan("u1", [{"role": "user", "content": "Explain quantum "
                               "computing in depth with examples please"}],
                       models=MODELS)
        self.assertEqual(p["action"], "blocked")
        self.assertTrue(any("budget" in r for r in p["reasons"]))

    def test_measured_savings_on_samples(self):
        samples = [
            {"user": "u1", "messages": [{"role": "user", "content": "what is 99*99?"}]},
            {"user": "u1", "repeat": True, "answer": "Plants convert light to energy.",
             "messages": [{"role": "user", "content":
                           "Explain how photosynthesis works in plants"}]},
            {"user": "u1", "messages": LONG_HISTORY},
            {"user": "u2", "messages": [{"role": "user", "content": "convert 5 km to mile"}]},
        ]
        m = ts.measure_savings(samples, max_context_tokens=700, models=MODELS)
        print("\nMEASURED:", m)
        self.assertGreater(m["saved_pct"], 30)
        self.assertEqual(m["facts_missing"], [])
        self.assertGreaterEqual(m["by_action"].get("local", 0), 2)
        self.assertGreaterEqual(m["by_action"].get("cache", 0), 1)


if __name__ == "__main__":
    unittest.main()
