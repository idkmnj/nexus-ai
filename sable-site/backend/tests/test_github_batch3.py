"""GitHub batch 3 + CLI-Anything skill + Arabic-only call (2026-12-14).
Run: python3 -m unittest tests.test_github_batch3 -v  (from backend/)"""
import base64
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from modules import github_batch3 as gb
from modules import github_tools as gt

USER = "u_test"
ROOT = Path(__file__).resolve().parents[2]


def run(tool, **args):
    return gb.run(USER, {"approved": True, "tool": tool, "args": args})["result"]


class TestGates(unittest.TestCase):
    def test_no_approval_no_run_no_auto_allow(self):
        with self.assertRaises(PermissionError):
            gb.run(USER, {"tool": "fd", "args": {"op": "version"}})
        with self.assertRaises(PermissionError):
            gt.run(USER, {"approved": "yes", "tool": "fd", "args": {}})

    def test_guest_and_unknown_refused(self):
        with self.assertRaises(PermissionError):
            gb.run("g_guest", {"approved": True, "tool": "fd", "args": {}})
        with self.assertRaises(ValueError):
            run("nuclei", op="version")
        with self.assertRaises(ValueError):
            run("fd", op="run_anything")


class TestStatusRegistry(unittest.TestCase):
    def test_eight_present_licensed_hashes(self):
        st = gb.status()
        self.assertEqual(len(st["tools"]), 8)
        self.assertFalse(st["rules"]["auto_allow"])
        self.assertFalse(st["rules"]["keys_required"])
        self.assertFalse(st["rules"]["network"])
        for t in st["tools"]:
            self.assertTrue(t["present"], t["name"])
            self.assertIn(t["license"], ("MIT", "MIT OR Apache-2.0",
                                          "Apache-2.0"), t["name"])
            self.assertEqual(len(t["asset_sha256"]), 64, t["name"])
        for name, checks in gb.verify_hashes().items():
            self.assertTrue(all(checks.values()), (name, checks))

    def test_no_duplicates_across_batches_and_registry(self):
        from modules import github_batch1, github_batch2
        names = (list(github_batch1.TOOLS) + list(github_batch2.TOOLS)
                 + list(gb.TOOLS))
        self.assertEqual(len(names), len(set(names)), names)
        st = gt.status()
        # batches 1-3 (33) + batches 4-7 (24) + 5 adapters = 62
        self.assertEqual(st["total"], 62)
        self.assertFalse(st["rules"]["auto_allow"])
        intent = gt.intent_for("افحص روابط مكسورة بالتوثيق")
        self.assertEqual(intent["tool"], "lychee")
        self.assertTrue(intent["approval_required"])


class TestRealRuns(unittest.TestCase):
    def test_versions(self):
        for tool, frag in [("delta", "delta 0.23.0"), ("fd", "fd 10.5.2"),
                           ("lychee", "lychee 0.24.2"),
                           ("pdfcpu", "0.16.4"), ("scc", "4.1.0"),
                           ("gron", "gron"), ("sd", "sd"),
                           ("htmlq", "htmlq 0.4.0")]:
            self.assertIn(frag, run(tool, op="version")["version"], tool)

    def test_delta_formats_diff(self):
        r = run("delta", op="format_diff",
                text="diff --git a/a b/a\n--- a/a\n+++ b/a\n"
                     "@@ -1 +1 @@\n-old\n+new\n")
        self.assertEqual(r["exit_code"], 0)
        self.assertIn("old", r["formatted"])
        self.assertIn("new", r["formatted"])

    def test_fd_finds_supplied_names_only(self):
        r = run("fd", op="find_names", pattern=r"a\.py",
                files={"a.py": "x", "sub/b.py": "y", "sub/a.py": "z"})
        self.assertEqual(r["matches"], ["a.py", "sub/a.py"])
        with self.assertRaises(ValueError):
            run("fd", op="find_names", pattern="x",
                files={"../evil.py": "x"})

    def test_lychee_offline_broken_local_link(self):
        r = run("lychee", op="check_offline", files={
            "doc.md": "[ok](a.md) [bad](missing.md) "
                      "[web](https://example.com)\n", "a.md": "hi"})
        self.assertEqual(r["error_count"], 1)
        self.assertEqual(r["successful"], 1)
        self.assertGreaterEqual(r["excluded_external"], 1)
        self.assertFalse(r["network"])

    def test_pdfcpu_validate_and_info(self):
        pdf = (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
               b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
               b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]"
               b">>endobj\ntrailer<</Root 1 0 R>>\n%%EOF")
        b64 = base64.b64encode(pdf).decode()
        self.assertTrue(run("pdfcpu", op="validate_pdf",
                            pdf_base64=b64)["valid"])
        self.assertIn("Page count: 1",
                      run("pdfcpu", op="info_pdf", pdf_base64=b64)["output"])
        with self.assertRaises(ValueError):
            run("pdfcpu", op="validate_pdf",
                pdf_base64=base64.b64encode(b"not pdf").decode())

    def test_scc_counts_code(self):
        r = run("scc", op="count_code",
                files={"a.py": "print(1)\n# c\n\nprint(2)\n"})
        self.assertEqual(r["total_code"], 2)
        self.assertEqual(r["languages"][0]["language"], "Python")

    def test_gron_sd_htmlq(self):
        r = run("gron", op="flatten_json", json='{"a":[1,2]}')
        self.assertIn("json.a[1] = 2;", r["lines"])
        r = run("sd", op="replace_text", text="hello world world",
                find="world", replace="عراق")
        self.assertEqual(r["text"], "hello عراق عراق")
        r = run("htmlq", op="query_html",
                html="<html><body><h1>مرحبا</h1></body></html>",
                selector="h1")
        self.assertEqual(r["text"], "مرحبا")
        with self.assertRaises(ValueError):
            run("htmlq", op="query_html", html="<p>x</p>",
                selector="--filename=/etc/passwd")


class TestCliAnythingSkill(unittest.TestCase):
    def test_catalog_gated_and_selectable(self):
        from modules import db, security, skills
        from modules.curated import BY_NAME, for_role
        item = BY_NAME["cli-anything"]
        self.assertEqual(item["license"], "Apache-2.0")
        self.assertIs(item["enabled"], False)
        self.assertIn("Never auto-install", item["instructions"])
        d = Path(tempfile.mkdtemp(prefix="sable-cli-anything-"))
        security.init_secret(d)
        db.init(d)
        user = "cli-anything-test"
        r = skills.find_skills(user, {"request": "حوّل برنامج إلى cli-anything harness"})
        self.assertIn("cli-anything", [c["name"] for c in r["candidates"]])
        self.assertNotIn("cli-anything", [a["name"] for a in r["applied"]])
        r2 = skills.find_skills(user, {
            "request": "حوّل برنامج إلى cli-anything harness",
            "approved": True})
        self.assertIn("cli-anything", [a["name"] for a in r2["applied"]])
        self.assertLessEqual(len(r2["applied"]), 3)
        chosen = skills.select_for_task(user, "cli-anything harness", limit=3)
        self.assertTrue(for_role("programmer", chosen))


class TestArabicOnlyCall(unittest.TestCase):
    def test_frontend_call_pinned_ar_iq_ui_untouched(self):
        html = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
        self.assertIn("function detectLang(){return 'ar-IQ';}", html)
        self.assertIn("body.language='ar-IQ'", html)
        self.assertIn("المكالمة عربي فقط", html)
        # UI language toggle stays (foreign UI support NOT cancelled).
        self.assertIn("en:{dir:'ltr',locale:'en-US'", html)

    def test_backend_voice_locale_forced(self):
        chat = (ROOT / "backend" / "modules" / "chat.py").read_text(
            encoding="utf-8")
        self.assertIn('_reply_locale = "ar-IQ" if body.get("voice_call")',
                      chat)
        self.assertIn("ALWAYS reply ONLY in Iraqi Arabic", chat)


if __name__ == "__main__":
    unittest.main()
