"""Curated intelligence tools: Ruff, Hypothesis, Trafilatura, sqlite-vec."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
PORT = 8876


class IntelligenceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        env = {
            **os.environ,
            "SABLE_DATA_DIR": f"{cls.tmp}/data",
            "SABLE_WORKSPACE": f"{cls.tmp}/ws",
            "SABLE_FRONTEND_DIR": str(BACKEND.parent / "frontend"),
        }
        cls.proc = subprocess.Popen(
            [sys.executable, str(BACKEND / "server.py"), "--port", str(PORT)],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        for _ in range(50):
            try:
                cls.req("GET", "/api/health")
                break
            except Exception:
                time.sleep(0.2)

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()

    @classmethod
    def req(cls, method, path, body=None, user="default"):
        request = urllib.request.Request(
            f"http://127.0.0.1:{PORT}" + path,
            method=method,
            headers={"Content-Type": "application/json", "X-Sable-User": user},
            data=json.dumps(body).encode() if body is not None else None,
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}")

    def test_status_and_curated_skills_seeded(self):
        code, status = self.req("GET", "/api/intelligence/tools")
        self.assertEqual(code, 200)
        self.assertTrue(status["available"], status)
        self.assertGreaterEqual(len(status["tools"]), 4)  # grows as curated tools are added
        self.assertTrue(all(tool["available"] for tool in status["tools"]))
        code, data = self.req("GET", "/api/skills")
        names = {skill["name"] for skill in data["local"]}
        self.assertTrue({
            "ruff-code-review",
            "hypothesis-property-testing",
            "trafilatura-research-extraction",
            "sqlite-vec-memory",
        }.issubset(names))

    def test_ruff_and_hypothesis(self):
        self.req("POST", "/api/files/write", {
            "path": "bad.py",
            "content": "import os\n\ndef reverse_text(text):\n    return eval(text)\n",
            "mode": "acceptEdits",
        })
        code, ruff = self.req("POST", "/api/intelligence/ruff", {"path": "bad.py"})
        self.assertEqual(code, 200)
        self.assertIn("S307", {finding["code"] for finding in ruff["findings"]})
        self.req("POST", "/api/files/write", {
            "path": "good.py",
            "content": "def reverse_text(text):\n    return text[::-1]\n",
            "mode": "acceptEdits",
        })
        code, denied = self.req("POST", "/api/intelligence/property-test", {
            "path": "good.py", "function": "reverse_text", "kind": "reverse_text",
        })
        self.assertEqual(code, 403)
        code, prop = self.req("POST", "/api/intelligence/property-test", {
            "path": "good.py", "function": "reverse_text", "kind": "reverse_text",
            "examples": 50, "approved": True,
        })
        self.assertEqual(code, 200, prop)
        self.assertEqual(prop["status"], "passed")
        self.assertEqual(prop["examples"], 50)

    def test_trafilatura_extract(self):
        html = ("<html><head><title>Evidence</title></head><body><nav>noise</nav>"
                "<article><h1>Evidence</h1><p>Sable verifies research evidence before delivery.</p>"
                "<p>Memory stays isolated for every user.</p></article></body></html>")
        code, result = self.req("POST", "/api/intelligence/extract", {"html": html})
        self.assertEqual(code, 200, result)
        self.assertIn("verifies research evidence", result["text"])
        self.assertNotIn("noise", result["text"])

    def test_sqlite_vec_memory_isolated(self):
        self.req("POST", "/api/memory", {
            "title": "alice-memory", "content": "isolated evidence memory", "layer": "semantic",
        }, user="alice")
        code, result = self.req("POST", "/api/intelligence/memory/search", {
            "query": "isolated evidence", "limit": 5,
        }, user="alice")
        self.assertEqual(code, 200, result)
        self.assertEqual(result["items"][0]["title"], "alice-memory")
        code, other = self.req("POST", "/api/intelligence/memory/search", {
            "query": "isolated evidence", "limit": 5,
        }, user="bob")
        self.assertEqual(code, 200, other)
        self.assertNotIn("alice-memory", {item.get("title") for item in other["items"]})

    def test_pipeline_uses_curated_skills(self):
        code, result = self.req("POST", "/api/pipeline", {
            "task": "اكتب دالة بايثون factorial لحساب المضروب وراجع الكود واختبر الحالات",
        })
        self.assertEqual(code, 200, result)
        self.assertEqual(result["qa_status"], "done")
        self.assertLessEqual(len(result["skills_used"]), 3)
        names = {skill["name"] for skill in result["skills_used"]}
        self.assertIn("ruff-code-review", names)
        self.assertIn("hypothesis-property-testing", names)
        qa = next(step for step in result["steps"] if step["agent"] == "qa_tester")
        self.assertIn("Hypothesis: passed", qa["output"])


if __name__ == "__main__":
    unittest.main()
