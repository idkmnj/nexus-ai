"""Math engine + agent prompts: hard problems, independent verification,
injection/DoS guards, 9-agent pipeline wiring, live HTTP routes.
Run: python3 -m unittest tests.test_math_prompts -v  (from backend/)"""
import json, os, subprocess, sys, tempfile, time, unittest, urllib.request
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
from modules import math_tools as m          # noqa: E402
from modules import agent_prompts as ap      # noqa: E402


class TestMathHard(unittest.TestCase):
    def assertVerified(self, body):
        r = m.run(body)
        self.assertTrue(r["verified"], f"{body} -> {r['verification']}")
        self.assertTrue(r["steps"])
        return r

    def test_exact_fraction_arithmetic(self):
        r = self.assertVerified({"op": "evaluate", "expression": "0.1+0.2"})
        self.assertEqual(r["result"], "3/10")            # not 0.30000000000000004
        r = self.assertVerified({"op": "evaluate", "expression": "1/3+1/6"})
        self.assertEqual(r["result"], "1/2")
        r = self.assertVerified({"op": "evaluate", "expression": "2^10 + 5!"})
        self.assertEqual(r["result"], "1144")

    def test_cubic_and_system(self):
        r = self.assertVerified({"op": "solve", "equation": "x^3-6x^2+11x-6=0"})
        self.assertEqual(sorted(s["x"] for s in r["solutions"]), ["1", "2", "3"])
        r = self.assertVerified({"op": "solve", "equations":
                                 ["x+y+z=6", "2x-y+z=3", "x+2y-z=2"]})
        self.assertEqual(r["solutions"], [{"x": "1", "y": "2", "z": "3"}])
        r = self.assertVerified({"op": "solve", "equation": "x^2+1=0"})
        self.assertEqual(sorted(s["x"] for s in r["solutions"]), ["-I", "I"])

    def test_calculus(self):
        r = self.assertVerified({"op": "derivative", "expression": "x^3*sin(x)"})
        self.assertIn("cos(x)", r["result"])
        r = self.assertVerified({"op": "integral", "expression": "x^2*exp(x)"})
        self.assertIn("exp(x)", r["result"])
        r = self.assertVerified({"op": "integral", "expression": "x^4",
                                 "from": "0", "to": "1"})
        self.assertEqual(r["result"], "1/5")
        r = self.assertVerified({"op": "integral", "expression": "sin(x)",
                                 "from": "0", "to": "pi"})
        self.assertEqual(r["result"], "2")
        r = self.assertVerified({"op": "limit", "expression": "(exp(x)-1)/x",
                                 "point": "0"})
        self.assertEqual(r["result"], "1")
        r = self.assertVerified({"op": "factor", "expression": "x^4-1"})
        self.assertIn("(x - 1)*(x + 1)", r["result"])

    def test_linear_algebra(self):
        r = self.assertVerified({"op": "matrix", "action": "solve",
                                 "matrix": [[2, 1, -1], [-3, -1, 2], [-2, 1, 2]],
                                 "vector": [8, -11, -3]})
        self.assertEqual(r["solution"], ["2", "3", "-1"])
        r = self.assertVerified({"op": "matrix", "action": "det",
                                 "matrix": [["1/2", "1/3"], ["1/4", "1/5"]]})
        self.assertEqual(r["result"], "1/60")
        r = self.assertVerified({"op": "matrix", "action": "eigen",
                                 "matrix": [[2, 1], [1, 2]]})
        self.assertEqual(sorted(p["eigenvalue"] for p in r["eigenpairs"]), ["1", "3"])
        self.assertVerified({"op": "matrix", "action": "inverse",
                             "matrix": [[4, 7], [2, 6]]})
        with self.assertRaises(ValueError):
            m.run({"op": "matrix", "action": "inverse", "matrix": [[1, 2], [2, 4]]})

    def test_stats_and_number_theory(self):
        r = self.assertVerified({"op": "stats", "data": ["1.5", "2.5", "3", "4"],
                                 "y": [2, 4, 5, 8]})
        self.assertEqual(r["stats"]["mean"], "11/4")     # exact, decimals not floats
        self.assertIn("regression", r["stats"])
        r = self.assertVerified({"op": "number", "action": "factor", "n": 360360})
        self.assertEqual(r["factors"], {"2": 3, "3": 2, "5": 1, "7": 1, "11": 1, "13": 1})
        r = self.assertVerified({"op": "number", "action": "isprime", "n": 999999937})
        self.assertEqual(r["result"], "True")
        r = self.assertVerified({"op": "number", "action": "modinv", "a": 17, "m": 3120})
        self.assertEqual((17 * int(r["result"])) % 3120, 1)

    def test_guards(self):
        for bad in ("9**9**9", "__import__('os')", "x.__class__", "open('f')",
                    "eval(1)", "2**100000"):
            with self.assertRaises(ValueError, msg=bad):
                m.run({"op": "evaluate", "expression": bad})

    def test_detect(self):
        self.assertEqual(m.detect_math_task("حل المعادلة x^2-5x+6=0 وراجعها")["op"], "solve")
        self.assertEqual(m.detect_math_task("اشتق x^3*sin(x)")["op"], "derivative")
        self.assertIsNone(m.detect_math_task("اكتب دالة بايثون factorial واختبرها"))


class TestPrompts(unittest.TestCase):
    def test_nine_roles_original_and_complete(self):
        cat = ap.catalog()
        self.assertEqual(len(cat["pipeline_roles"]), 9)
        prompts = list(cat["pipeline_roles"].values())
        self.assertEqual(len(set(prompts)), 9)           # each role distinct
        for p in prompts:
            self.assertIn("MATH PROTOCOL", p)
            self.assertIn("Verify independently", p)
            self.assertGreater(len(p), 1500)
        self.assertIn("no leaked", cat["provenance"])
        self.assertGreaterEqual(len(cat["techniques"]), 6)

    def test_builtin_agents_carry_math_and_prompt(self):
        from modules import agents
        self.assertEqual(len(agents.BUILTIN), 7)
        for a in agents.BUILTIN:
            self.assertIn("math_calc", a["tools"])
            self.assertIn("MATH PROTOCOL", a["system_prompt"])


class TestLiveRoutes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        env = {**os.environ, "SABLE_DATA_DIR": cls.tmp,
               "SABLE_WORKSPACE": str(Path(cls.tmp) / "ws")}
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", "18799"], cwd=BACKEND,
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(50):
            try:
                cls.req("GET", "/api/health"); break
            except Exception:
                time.sleep(0.2)

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate(); cls.proc.wait(timeout=5)

    @classmethod
    def req(cls, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(f"http://127.0.0.1:18799{path}", data=data,
                                   method=method,
                                   headers={"Content-Type": "application/json",
                                            "X-Sable-User": "math-test"})
        with urllib.request.urlopen(r, timeout=30) as resp:
            return resp.status, json.loads(resp.read())

    def test_math_routes(self):
        code, st = self.req("GET", "/api/math")
        self.assertEqual(code, 200); self.assertIn("SymPy", st["engine"])
        code, r = self.req("POST", "/api/math/solve", {"equation": "x^2-5x+6=0"})
        self.assertTrue(r["verified"])
        self.assertEqual(sorted(s["x"] for s in r["solutions"]), ["2", "3"])
        code, cat = self.req("GET", "/api/agents/prompts")
        self.assertEqual(len(cat["pipeline_roles"]), 9)

    def test_pipeline_math_nine_agents(self):
        code, res = self.req("POST", "/api/pipeline",
                             {"task": "حل المعادلة x^2-5x+6=0 وراجعها واختبرها"})
        self.assertEqual(res["self_check"]["agents_completed"], 9)
        self.assertEqual(res["qa_status"], "done")
        self.assertTrue(res["math"]["verified"])
        qa = [s for s in res["steps"] if s["agent"] == "qa_tester"][0]
        self.assertIn("إعادة حساب رياضي مستقلة", qa["output"] + qa["summary"]
                      if "إعادة" in qa["output"] else qa["output"])

    def test_chat_exact_arithmetic_and_solve(self):
        code, r = self.req("POST", "/api/chat", {"message": "احسب 0.1+0.2"})
        self.assertIn("3/10", r["reply"])
        code, r = self.req("POST", "/api/chat", {"message": "حل المعادلة x^2-5x+6=0"})
        self.assertIn("verified", r["reply"])


if __name__ == "__main__":
    unittest.main()
