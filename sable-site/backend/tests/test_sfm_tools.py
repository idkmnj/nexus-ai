"""SFM-style animation tool: validation caps, sampling/easing/shake,
exports (JSON/Blender/HyperFrames/ffmpeg/Colab), real animatic render.
Run: python3 -m unittest tests.test_sfm_tools -v  (from backend/)"""
import base64
import json
import math
import shutil
import sys
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
from modules import sfm_tools as s  # noqa: E402


def plan(**over):
    p = {"title": "T", "fps": 24,
         "actors": [{"id": "a", "name": "A", "keyframes": [
             {"t": 0, "pos": [0, 0, 0], "easing": "linear"},
             {"t": 2, "pos": [4, 0, 0]}]}],
         "shots": [{"id": "s1", "duration": 2, "actors": ["a"],
                    "camera": {"lens_mm": 35, "keyframes": [
                        {"t": 0, "pos": [0, -6, 1.6],
                         "look_at": [0, 0, 1]}]}}]}
    p.update(over)
    return p


class TestStatusHonesty(unittest.TestCase):
    def test_sfm_itself_does_not_run_here_or_colab(self):
        st = s.status()
        self.assertFalse(st["sfm_itself"]["runs_here"])
        self.assertFalse(st["sfm_itself"]["runs_on_colab"])
        self.assertIn("Windows", st["sfm_itself"]["why"])
        self.assertFalse(st["network"])
        self.assertFalse(st["api_credit"])


class TestValidation(unittest.TestCase):
    def test_template_raw(self):
        p = s.template_plan()
        self.assertEqual(p["sky"], "#6b4a2f")          # brown sky
        self.assertEqual(p["duration"], 4.0)
        self.assertTrue(all(sh["camera"]["shake"] > 0 for sh in p["shots"]))
        self.assertEqual([r["start"] for r in s.shot_list(p)], [0.0, 2.0, 3.2])

    def test_rejects_bad_plans(self):
        bad = [
            plan(fps=0), plan(fps=999), plan(sky="brown"),
            plan(actors=[{"id": "a"}, {"id": "a"}],
                 shots=[{"id": "s1", "duration": 1}]),
            plan(shots=[{"id": "s1", "duration": 1, "actors": ["ghost"]}]),
            plan(shots=[{"id": "s1", "duration": float("nan")}]),
            plan(shots=[{"id": "s1", "duration": 601}]),
            plan(shots=[{"id": "s1", "duration": 1,
                         "camera": {"lens_mm": 1000}}]),
            plan(shots=[{"id": "s1", "duration": 1,
                         "camera": {"shake": 5}}]),
            plan(actors=[{"id": "a", "keyframes": [
                {"t": 0, "pos": [0, 0, 0], "easing": "bounce"}]}]),
            plan(actors=[{"id": "a", "keyframes": [
                {"t": 0, "pos": [1e9, 0, 0]}]}]),
            plan(actors=[{"id": "bad id!"}]),
            plan(title="x" * 200),
            {"shots": []},
            "not a dict",
        ]
        for b in bad:
            with self.assertRaises(s.PlanError, msg=str(b)[:80]):
                s.validate_plan(b)

    def test_caps(self):
        many = plan(shots=[{"id": f"s{i}", "duration": 0.5}
                           for i in range(s.MAX_SHOTS + 1)])
        with self.assertRaises(s.PlanError):
            s.validate_plan(many)


class TestSampling(unittest.TestCase):
    def test_linear_midpoint_and_clamp(self):
        self.assertEqual(s.sample(plan(), 1.0)["actors"]["a"]["pos"][0], 2.0)
        self.assertEqual(s.sample(plan(), 2.0)["actors"]["a"]["pos"][0], 4.0)
        with self.assertRaises(s.PlanError):
            s.sample(plan(), 99)

    def test_easing_and_hold(self):
        p = plan(actors=[{"id": "a", "keyframes": [
            {"t": 0, "pos": [0, 0, 0], "easing": "ease_in"},
            {"t": 2, "pos": [4, 0, 0]}]}])
        self.assertLess(s.sample(p, 1.0)["actors"]["a"]["pos"][0], 2.0)
        p["actors"][0]["keyframes"][0]["easing"] = "hold"
        self.assertEqual(s.sample(p, 1.9)["actors"]["a"]["pos"][0], 0.0)

    def test_shake_deterministic_and_zero_when_off(self):
        p = s.template_plan()
        a, b = s.sample(p, 2.6), s.sample(p, 2.6)
        self.assertEqual(a["camera"]["pos"], b["camera"]["pos"])
        self.assertNotEqual(a["camera"]["pos"][0], 0.0)   # shake applied
        calm = plan()
        self.assertEqual(s.sample(calm, 1.0)["camera"]["pos"],
                         [0.0, -6.0, 1.6])


class TestExports(unittest.TestCase):
    def test_json_roundtrip(self):
        p = json.loads(s.export_json(s.template_plan()))
        self.assertEqual(s.validate_plan(p)["duration"], 4.0)

    def test_blender_script_compiles_and_escapes(self):
        evil = plan(title='x"; import os; os.system("id") #')
        script = s.export_blender_script(evil)
        compile(script, "scene.py", "exec")      # syntax valid
        self.assertIn("json.loads", script)
        self.assertNotIn('os.system("id")\n', script.replace("\\", ""))
        self.assertIn("primitive_cube_add", script)   # placeholder, no assets

    def test_hyperframes_clips_and_escape(self):
        html_doc = s.export_hyperframes_html(
            plan(title="</script><b>x</b>"))
        self.assertIn('class="clip', html_doc)
        self.assertIn('data-start="0.0"', html_doc)
        self.assertIn('data-duration="2.0"', html_doc)
        self.assertNotIn("</script><b>", html_doc)
        self.assertNotIn("Math.random", html_doc)
        self.assertNotIn("Date.now", html_doc)

    def test_ffmpeg_argv_is_list_and_safe(self):
        out = s.export_ffmpeg_argv(plan())
        self.assertIsInstance(out["argv"], list)
        self.assertEqual(out["argv"][0], "ffmpeg")
        with self.assertRaises(s.PlanError):
            s.export_ffmpeg_argv(plan(), output="x.mp4; rm -rf /")

    def test_colab_notebook(self):
        nb = json.loads(s.export_colab_notebook(s.template_plan()))
        text = json.dumps(nb)
        self.assertIn("blender -b", text)
        self.assertIn("Windows/Steam-only", text)     # honest SFM note
        self.assertIn("sable_film.mp4", text)
        self.assertEqual(nb["metadata"]["accelerator"], "GPU")

    def test_no_valve_assets_anywhere(self):
        p = s.template_plan()
        blob = (s.export_json(p) + s.export_blender_script(p) +
                s.export_hyperframes_html(p) + s.export_colab_notebook(p))
        for token in (".mdl", "steamapps", "tf2", "hl2", "valve/"):
            self.assertNotIn(token, blob.lower())


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg required")
class TestAnimatic(unittest.TestCase):
    def test_real_mp4_with_bass(self):
        r = s.render_animatic(s.template_plan(), 320, 180)
        mp4 = base64.b64decode(r["mp4_base64"])
        self.assertIn(b"ftyp", mp4[:32])
        self.assertEqual(r["frames"], 96)
        self.assertEqual(r["duration_s"], 4.0)
        self.assertEqual(r["bass_hits_at_s"], [0.0, 2.0, 3.2])
        self.assertGreater(r["bytes"], 5000)
        self.assertLess(r["bytes"], 8 * 1024 * 1024)

    def test_animatic_caps(self):
        with self.assertRaises(s.PlanError):
            s.render_animatic(plan(), width=99999)
        with self.assertRaises(s.PlanError):
            s.render_animatic(plan(), max_frames=99999)


class TestDispatcher(unittest.TestCase):
    def test_run_ops_and_errors(self):
        self.assertTrue(s.run({"op": "status"})["ok"])
        self.assertTrue(s.run({"op": "template"})["ok"])
        self.assertFalse(s.run({"op": "nope"})["ok"])
        self.assertFalse(s.run({"op": "validate", "plan": {}})["ok"])
        r = s.run({"op": "sample", "plan": plan(), "t": 1})
        self.assertTrue(r["ok"])
        self.assertEqual(r["result"]["actors"]["a"]["pos"][0], 2.0)


if __name__ == "__main__":
    unittest.main()
