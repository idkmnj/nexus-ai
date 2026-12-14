"""Tests for competitor-gap closures (2026-12-14): /doctor + /usage,
read-only grep/glob code search, surgical exact-match file edit.
Run: python3 -m unittest tests.test_competitor_gaps -v (from backend/)"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from modules import codesearch, db, doctor, security  # noqa: E402
from modules import files as files_mod  # noqa: E402
from modules.chat import chat  # noqa: E402


class CompetitorGapsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="sable-gaps-"))
        security.init_secret(cls.tmp)
        db.init(cls.tmp / "data")
        cls.ws = cls.tmp / "ws"
        (cls.ws / "pkg").mkdir(parents=True)
        (cls.ws / ".sable").mkdir()
        (cls.ws / "pkg" / "a.py").write_text(
            "def alpha():\n    return 1\n# TODO fix\n", encoding="utf-8")
        (cls.ws / "pkg" / "b.py").write_text("x = 1\nx = 1\n", encoding="utf-8")
        (cls.ws / ".sable" / "hidden.py").write_text("# TODO secret\n",
                                                     encoding="utf-8")
        (cls.ws / "bin.dat").write_bytes(b"\x00\x01TODO\x00")

    def test_grep_finds_skips_internal_and_binary(self):
        r = codesearch.grep(self.ws, "TODO")
        paths = [m["path"] for m in r["matches"]]
        self.assertEqual(paths, ["pkg/a.py"])  # .sable + binary skipped
        self.assertEqual(r["matches"][0]["line"], 3)

    def test_grep_include_context_and_bad_regex(self):
        r = codesearch.grep(self.ws, r"def \w+", include="*.py", context=1)
        self.assertEqual(r["count"], 1)
        self.assertTrue(r["matches"][0]["context_after"][0].startswith("return"))
        with self.assertRaises(ValueError):
            codesearch.grep(self.ws, "([")
        with self.assertRaises(security.PathEscape):
            codesearch.grep(self.ws, "x", path="../outside")

    def test_glob_confined(self):
        r = codesearch.glob(self.ws, "**/*.py")
        self.assertEqual([f["path"] for f in r["files"]],
                         ["pkg/a.py", "pkg/b.py"])
        with self.assertRaises(ValueError):
            codesearch.glob(self.ws, "../*.py")

    def test_edit_unique_ambiguous_notfound_checkpoint(self):
        r = files_mod.edit("u1", self.ws, "pkg/a.py", "return 1", "return 2")
        self.assertTrue(r["edited"] and r["checkpoint_id"])
        self.assertIn("return 2", (self.ws / "pkg/a.py").read_text())
        with self.assertRaises(ValueError):  # ambiguous: writes nothing
            files_mod.edit("u1", self.ws, "pkg/b.py", "x = 1", "x = 2")
        self.assertEqual((self.ws / "pkg/b.py").read_text(), "x = 1\nx = 1\n")
        with self.assertRaises(ValueError):
            files_mod.edit("u1", self.ws, "pkg/b.py", "nope", "y")
        r = files_mod.edit("u1", self.ws, "pkg/b.py", "x = 1", "x = 2",
                           replace_all=True)
        self.assertEqual(r["replacements"], 2)

    def test_doctor_and_usage_no_secrets(self):
        db.execute(
            "INSERT INTO providers(user_id,type,name,model,api_key_enc,"
            "usage_prompt_tokens,usage_completion_tokens,usage_requests,"
            "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            ("u1", "openai", "mine", "m1", security.encrypt("u1", "provider-key", "sk-testsecret123", "mine"),
             10, 4, 2, db.now(), db.now()))
        report = doctor.run("u1", self.ws, frontend_dir=self.tmp)
        names = {c["name"]: c["status"] for c in report["checks"]}
        self.assertEqual(names["database"], "ok")
        self.assertEqual(names["frontend"], "fail")  # no index.html in tmp
        self.assertFalse(report["ok"])
        blob = json.dumps(report)
        self.assertNotIn("sk-testsecret123", blob)
        self.assertNotIn("api_key", blob)
        u = doctor.usage("u1")
        self.assertEqual(u["totals"],
                         {"prompt_tokens": 10, "completion_tokens": 4,
                          "requests": 2})

    def test_slash_commands(self):
        for msg, needle in [("/doctor", "تشخيص Sable"),
                            ("/usage", "استهلاك"),
                            ("/grep return", "pkg/a.py"),
                            ("/glob **/*.py", "pkg/b.py")]:
            out = chat("u1", self.ws, {"message": msg})
            self.assertIn(needle, out["reply"], msg)


if __name__ == "__main__":
    unittest.main()
