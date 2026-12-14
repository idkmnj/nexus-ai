"""GitHub batch 1: real binaries, real runs, approval gate, hash check.
Run: python3 -m unittest tests.test_github_batch1 -v  (from backend/)"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from modules import github_batch1 as gb

USER = "u_test"


def run(tool, **args):
    return gb.run(USER, {"approved": True, "tool": tool, "args": args})["result"]


class TestGates(unittest.TestCase):
    def test_no_approval_no_run_no_auto_allow(self):
        with self.assertRaises(PermissionError):
            gb.run(USER, {"tool": "uv", "args": {"op": "version"}})
        with self.assertRaises(PermissionError):
            gb.run(USER, {"approved": "yes", "tool": "uv", "args": {}})

    def test_guest_refused(self):
        with self.assertRaises(PermissionError):
            gb.run("g_guest", {"approved": True, "tool": "uv", "args": {}})

    def test_unknown_tool_and_op_refused(self):
        with self.assertRaises(ValueError):
            run("nuclei", op="version")
        with self.assertRaises(ValueError):
            run("uv", op="run_anything")


class TestStatusAndHashes(unittest.TestCase):
    def test_nine_tools_present_licensed(self):
        st = gb.status()
        self.assertEqual(len(st["tools"]), 9)
        self.assertFalse(st["rules"]["auto_allow"])
        self.assertFalse(st["rules"]["keys_required"])
        for t in st["tools"]:
            self.assertTrue(t["present"], t["name"])
            self.assertTrue(t["license"])
            self.assertEqual(len(t["asset_sha256"]), 64)

    def test_hashes_verify(self):
        for name, checks in gb.verify_hashes().items():
            self.assertTrue(all(checks.values()), (name, checks))


class TestProgramming(unittest.TestCase):
    def test_uv(self):
        self.assertIn("uv 0.13.15", run("uv", op="version")["version"])
        r = run("uv", op="python_list")
        self.assertEqual(r["exit_code"], 0)

    def test_just_lists_recipes_without_running(self):
        r = run("just", op="list_recipes",
                text="build:\n    echo hi\n\ntest:\n    echo ok\n")
        self.assertIn("build", r["recipes"])
        self.assertIn("test", r["recipes"])

    def test_hyperfine_benchmarks_python(self):
        r = run("hyperfine", op="benchmark_python",
                code="print(sum(range(1000)))", runs=2)
        self.assertEqual(r["exit_code"], 0)
        self.assertGreater(r["mean_seconds"], 0)


class TestData(unittest.TestCase):
    CSV = "name,score\na,10\nb,20\nc,30\n"

    def test_duckdb_sql_over_csv(self):
        r = run("duckdb", op="sql_csv", csv=self.CSV,
                sql="SELECT avg(score) AS mean_score, count(*) AS n FROM t")
        self.assertEqual(r["exit_code"], 0)
        self.assertEqual(r["rows"][0]["n"], 3)
        self.assertAlmostEqual(float(r["rows"][0]["mean_score"]), 20.0)

    def test_duckdb_rejects_writes_and_external(self):
        for sql in ("DELETE FROM t", "SELECT * FROM t; DROP TABLE t",
                    "SELECT * FROM read_csv('/etc/passwd')"):
            with self.assertRaises(ValueError, msg=sql):
                run("duckdb", op="sql_csv", csv=self.CSV, sql=sql)

    def test_miller_stats_and_sort(self):
        r = run("miller", op="csv_stats", csv=self.CSV, field="score")
        self.assertIn("20", r["stats_csv"])
        r = run("miller", op="csv_sort", csv=self.CSV, field="score",
                numeric=True, reverse=True)
        self.assertTrue(r["sorted_csv"].splitlines()[1].startswith("c,"))

    def test_yq_query_and_blocked_env(self):
        r = run("yq", op="query", text="app:\n  name: sable\n  agents: 9\n",
                expr=".app.agents")
        self.assertEqual(r["value"], 9)
        with self.assertRaises(ValueError):
            run("yq", op="query", text="a: 1\n", expr="env(HOME)")


class TestSecurity(unittest.TestCase):
    def test_zizmor_offline_audit_finds_issues(self):
        wf = ("name: t\non: push\njobs:\n  b:\n    runs-on: ubuntu-latest\n"
              "    steps:\n      - uses: actions/checkout@v4\n")
        r = run("zizmor", op="audit_workflow", workflow=wf)
        idents = {f["ident"] for f in r["findings"]}
        self.assertIn("unpinned-uses", idents)
        self.assertIn("excessive-permissions", idents)

    def test_age_roundtrip(self):
        keys = run("age", op="keygen")
        self.assertTrue(keys["public_key"].startswith("age1"))
        enc = run("age", op="encrypt", recipient=keys["public_key"],
                  text="sable-secret-text")
        self.assertIn("BEGIN AGE ENCRYPTED FILE", enc["ciphertext_armored"])
        dec = run("age", op="decrypt", identity=keys["private_key"],
                  ciphertext=enc["ciphertext_armored"])
        self.assertEqual(dec["plaintext"], "sable-secret-text")

    def test_gitleaks_scan_redacted(self):
        fake = 'token = "ghp_' + "1234567890abcdefghijklmnopqrstuvwx" + '"\n'
        r = run("gitleaks", op="scan_text", text=fake)
        self.assertGreaterEqual(r["leak_count"], 1)
        self.assertNotIn("ghp_", str(r))
        clean = run("gitleaks", op="scan_text", text="hello world\n")
        self.assertEqual(clean["leak_count"], 0)


if __name__ == "__main__":
    unittest.main()
