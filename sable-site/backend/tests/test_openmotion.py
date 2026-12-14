"""OpenMotion adapter tests: inspected Apache-2.0 upstream, original
Motion.md adapter, auto-linked, approval-gated render, no keys/network."""
import base64
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from modules import curated, openmotion, powertools  # noqa: E402

SHOTS = [
    {"title": "الافتتاح", "text": "Sable يصنع الموشن", "visual": "شعار",
     "duration_s": 1.5, "transition": "fade"},
    {"title": "القيمة", "text": "خطة لقطات قابلة للتحرير",
     "duration_s": 1.5, "transition": "slide"},
    {"title": "الخاتمة", "text": "رندر محلي بلا مفاتيح",
     "duration_s": 1.0, "transition": "cut"},
]
ARGS = {"title": "إعلان Sable", "aspect": "9:16", "shots": SHOTS,
        "brand": {"name": "Sable", "background": "#ffffff",
                  "foreground": "#111111", "accent": "#2563eb"}}


class TestOpenMotion(unittest.TestCase):
    def test_status_honest_upstream(self):
        st = openmotion.status()
        self.assertEqual(st["upstream"]["repo"], "nexu-io/openmotion")
        self.assertIn("Apache-2.0", st["upstream"]["license"])
        self.assertFalse(st["upstream"]["vendored_or_run"])
        self.assertFalse(st["rules"]["auto_allow"])
        self.assertFalse(st["rules"]["keys_required"])
        self.assertFalse(st["rules"]["network"])

    def test_make_and_parse_roundtrip(self):
        made = openmotion.run({"op": "make_motion_md", **ARGS})
        self.assertIn("## Brand Kit", made["motion_md"])
        self.assertEqual(made["total_s"], 4.0)
        parsed = openmotion.run({"op": "parse_motion_md",
                                 "text": made["motion_md"]})
        self.assertEqual(len(parsed["shots"]), 3)
        self.assertEqual(parsed["total_s"], 4.0)
        self.assertEqual(parsed["aspect"], "9:16")
        self.assertEqual(parsed["shots"][0]["transition"], "fade")

    def test_parse_foreign_motion_md_and_caps(self):
        parsed = openmotion.run({"op": "parse_motion_md", "text":
            "# Film\n- Aspect: 16:9\n## Shots\n"
            "### 1. Hook (0:00-0:03)\n- Text: hello\n"
            "### 2. End (3s, transition: zoom)\n"})
        self.assertEqual(parsed["aspect"], "16:9")
        self.assertEqual(parsed["shots"][0]["duration_s"], 3.0)
        with self.assertRaises(ValueError):
            openmotion.run({"op": "parse_motion_md", "text": "no shots"})
        with self.assertRaises(ValueError):
            openmotion.run({"op": "make_motion_md", "shots": SHOTS * 9})
        with self.assertRaises(ValueError):
            openmotion.run({"op": "make_motion_md", "shots": SHOTS,
                            "brand": {"background": "red;evil"}})
        with self.assertRaises(ValueError):
            openmotion.run({"op": "run_upstream_code"})

    def test_project_html_standalone_escaped(self):
        r = openmotion.run({"op": "project_html", **ARGS,
                            "title": "<script>alert(1)</script>"})
        self.assertNotIn("<script>", r["html"])
        self.assertNotIn("http://", r["html"])
        self.assertNotIn("https://", r["html"])
        self.assertIn("@keyframes shot1", r["html"])
        self.assertEqual(r["shots"], 3)

    def test_render_gates_via_powertools(self):
        with self.assertRaises(PermissionError):
            powertools.run("om-user", {"name": "openmotion", "args":
                                       {"op": "render_mp4", **ARGS}})
        with self.assertRaises(PermissionError):
            powertools.run("g_guest-x", {"name": "openmotion",
                                         "approved": True, "args":
                                         {"op": "render_mp4", **ARGS}})

    def test_render_mp4_real(self):
        if not openmotion.status()["ffmpeg"]:
            self.skipTest("ffmpeg missing")
        r = powertools.run("om-user", {"name": "openmotion",
                                       "approved": True, "args":
                                       {"op": "render_mp4", **ARGS}})["result"]
        data = base64.b64decode(r["mp4_base64"])
        self.assertEqual(r["bytes"], len(data))
        self.assertGreater(len(data), 5000)
        self.assertIn(b"ftyp", data[:32])  # real MP4 container
        self.assertEqual((r["width"], r["height"]), (540, 960))
        self.assertEqual(r["total_s"], 4.0)

    def test_auto_linked_catalog_and_skill(self):
        self.assertIn("openmotion", powertools.TOOLS)
        skill = curated.BY_NAME["openmotion"]
        self.assertFalse(skill["enabled"])  # approval to apply, max 3/task
        self.assertIn("Apache-2.0", skill["license"])
        self.assertIn("openmotion", skill["tools"])


if __name__ == "__main__":
    unittest.main()
