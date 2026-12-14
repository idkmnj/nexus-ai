"""Research pack 2026-12-14: curriculum, planner, scaffolds, FSRS link."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from modules import curated, intelligence, research_pack  # noqa: E402

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"


class TestResearchPack(unittest.TestCase):
    def test_curriculum_full_path(self):
        stages = research_pack.curriculum()["stages"]
        self.assertEqual(len(stages), 12)
        ids = [s["id"] for s in stages]
        self.assertEqual(ids[0], "arith")
        self.assertEqual(ids[-1], "advanced")
        for s in stages:  # every prerequisite appears earlier
            for pre in s["prerequisites"]:
                self.assertLess(ids.index(pre), ids.index(s["id"]))
        self.assertEqual(research_pack.next_stage([])["next"], "arith")
        self.assertEqual(research_pack.next_stage(["arith"])["next"], "prealgebra")

    def test_practice_answers_exact(self):
        for item in research_pack.practice("algebra1", seed=3)["items"]:
            self.assertIn("check", item)
        arith = research_pack.practice("arith", seed=3)["items"][0]
        left = arith["q"].split("=")[0]
        a, rest = left.split("+")
        b, m = rest.split("×")
        self.assertEqual(arith["a"], int(a) + int(b) * int(m))

    def test_plan_dag_and_cycle(self):
        plan = research_pack.plan_dag([
            {"id": "a", "minutes": 10},
            {"id": "b", "minutes": 5, "depends_on": ["a"]},
            {"id": "c", "minutes": 30, "depends_on": ["a"]}])
        self.assertEqual(plan["critical_path"], ["a", "c"])
        self.assertEqual(plan["total_minutes_critical"], 40)
        with self.assertRaises(ValueError):
            research_pack.plan_dag([{"id": "x", "depends_on": ["y"]},
                                    {"id": "y", "depends_on": ["x"]}])

    def test_memory_score_decays_and_reinforces(self):
        fresh = research_pack.memory_score(5, 0, 0)["score"]
        old = research_pack.memory_score(5, 60, 0)["score"]
        recalled = research_pack.memory_score(5, 60, 10)["score"]
        self.assertGreater(fresh, old)
        self.assertGreater(recalled, old)

    def test_scaffolds_escaped_and_linked(self):
        site = research_pack.scaffold_site("<script>alert(1)</script>")
        self.assertNotIn("<script>alert", site["files"]["index.html"])
        self.assertIn('dir="rtl"', site["files"]["index.html"])
        game = research_pack.scaffold_game("لعبة")
        self.assertIn("/vendor/kaplay/kaplay.js", game["files"]["index.html"])
        self.assertTrue((FRONTEND / "vendor/kaplay/kaplay.js").is_file())
        self.assertTrue((FRONTEND / "vendor/kaplay/LICENSE.md").is_file())
        self.assertTrue((FRONTEND / "vendor/katex/katex.min.js").is_file())
        self.assertTrue((FRONTEND / "vendor/katex/LICENSE").is_file())

    def test_curated_entries(self):
        names = {c["name"] for c in curated.CATALOG}
        for name in ("fsrs-spaced-repetition", "kaplay-game-builder",
                     "katex-math-rendering", "sable-dag-planner"):
            self.assertIn(name, names)

    def test_fsrs_real_schedule(self):
        if not intelligence._python().is_file():
            self.skipTest("intelligence venv not installed")
        out = intelligence.fsrs_review(
            {"rating": "good", "when": "2026-12-14T00:00:00+00:00"})
        self.assertEqual(out["tool"], "py-fsrs")
        self.assertGreater(out["stability"], 0)
        again = intelligence.fsrs_review(
            {"rating": "again", "card": out["card"],
             "when": "2026-12-20T00:00:00+00:00"})
        self.assertIn("due", again)


if __name__ == "__main__":
    unittest.main()
