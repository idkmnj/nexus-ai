"""Mood state (sulking/proud/ignoring + reconciliation + time limit,
never blocks serious) + external-only clips (system-locked policy) +
emotion-classified stickers (system pack, select/generate/reuse)."""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from nexus_os import mood_clips as mc  # noqa: E402
from nexus_os import social as soc  # noqa: E402
from nexus_os.bridge import Bridge  # noqa: E402
from nexus_os.dashboard import make_handler  # noqa: E402
from nexus_os.safety_mode import SafetySettings  # noqa: E402
from nexus_os.tenants import TenantStore  # noqa: E402

FAKE_TG_TOKEN = "123456:FAKE-telegram-token-for-tests-000"
FAKE_TG_ID = "987654321"


def owner(d):
    return type("P", (), {"dir": Path(d)})()


class FakeResp:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode()

    def read(self, n=-1):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeOpener:
    def __init__(self):
        self.calls = []

    def __call__(self, req, timeout=30):
        self.calls.append({"url": req.full_url, "data": req.data})
        return FakeResp({"ok": True, "result": {}, "id": "m1",
                         "messages": [{"id": "w1"}]})


class TestMood(unittest.TestCase):
    def test_provocation_sulk_apology_expiry_serious_never_blocked(self):
        with tempfile.TemporaryDirectory() as d:
            clock = [1000.0]
            mood = mc.MoodState(Path(d), now=lambda: clock[0])
            self.assertEqual(mood.status()["state"], "normal")
            # mild teasing once: not yet; repeat: annoyed/sulking
            out = mood.observe("يا بطيء ركز")
            self.assertEqual(out["action"], "proceed")
            out = mood.observe("يا بطيء، ما تفهم؟")
            self.assertEqual(out["action"], "sulky_reply")
            self.assertIn(out["state"], ("annoyed", "sulking"))
            self.assertGreater(out["remaining_seconds"], 0)
            # casual chat while sulking: brief ignoring reply
            out = mood.observe("هلا، شخبارك؟")
            self.assertEqual(out["action"], "sulky_reply")
            # SERIOUS task while sulking: always proceeds
            out = mood.observe("احسب 347*28 وصلح الكود")
            self.assertEqual(out["action"], "proceed")
            self.assertTrue(out["serious"])
            self.assertIn("نفّذ أي مهمة جدية", mood.directive())
            # light apology reconciles instantly
            out = mood.observe("آسف، حقك علي")
            self.assertEqual(out["action"], "reconciled")
            self.assertEqual(out["state"], "normal")
            self.assertEqual(out["reconciliations"], 1)
            # strong provocation triggers at once; expiry returns normal
            out = mood.observe("انت غبي")
            self.assertEqual(out["action"], "sulky_reply")
            clock[0] += 6 * 60  # past 5-minute limit
            out = mood.status()
            self.assertEqual(out["state"], "normal")
            self.assertTrue(out["expired_returned"])

    def test_controls_disable_duration_isolation(self):
        with tempfile.TemporaryDirectory() as d1, \
                tempfile.TemporaryDirectory() as d2:
            m1 = mc.MoodState(Path(d1))
            m1.save_settings({"duration_minutes": 2, "intensity": "light"})
            self.assertEqual(m1.status()["duration_minutes"], 2)
            # light intensity: mild needs 3
            self.assertEqual(m1.observe("يا بطيء")["action"], "proceed")
            self.assertEqual(m1.observe("يا بطيء")["action"], "proceed")
            self.assertEqual(m1.observe("يا بطيء")["action"], "sulky_reply")
            # isolation: other user untouched
            self.assertEqual(mc.MoodState(Path(d2)).status()["state"],
                             "normal")
            # disable = clear control, resets + never triggers
            m1.save_settings({"enabled": False})
            self.assertEqual(m1.status()["state"], "normal")
            self.assertEqual(m1.observe("انت غبي")["action"], "proceed")
            with self.assertRaises(ValueError):
                m1.save_settings({"intensity": "extreme"})


class TestEmotionStickers(unittest.TestCase):
    def test_classify_library_system_pack_reuse(self):
        self.assertEqual(soc.classify_emotion("ههههه ميت ضحك 😂"),
                         "crying_laugh")
        self.assertEqual(soc.classify_emotion("انصدمت، شنو هذا؟!"),
                         "surprise")
        self.assertEqual(soc.classify_emotion("أنا زعلان وطنش"),
                         "sulking")
        with tempfile.TemporaryDirectory() as d:
            o = owner(d)
            # AI selects/generates fitting sticker from context
            out = soc.ai_send_sticker(o, context="نجحنا! ههههه 😂")
            self.assertTrue(out["ok"])
            self.assertEqual(out["emotion"]["emotion"], "crying_laugh")
            self.assertFalse(out["reused_from_library"])
            self.assertEqual(out["sticker"]["emotion"], "crying_laugh")
            # second time: reused from classified library
            out2 = soc.ai_send_sticker(o, emotion="crying_laugh")
            self.assertTrue(out2["reused_from_library"])
            self.assertEqual(out2["sticker"]["id"], out["sticker"]["id"])
            # explicit sulking + system pack classification/reuse
            pack = soc.ensure_system_pack(o)
            self.assertGreaterEqual(len(pack["created"]), 10)
            self.assertEqual(pack["counts_by_emotion"]["sulking"], 1)
            self.assertEqual(pack["counts_by_emotion"]["surprise"], 1)
            pack2 = soc.ensure_system_pack(o)
            self.assertEqual(pack2["created"], [])  # idempotent reuse
            store = soc.StickerStore(Path(d))
            self.assertTrue(all(s["emotion"] == "joking"
                                for s in store.list(emotion="joking")))
            grouped = store.by_emotion()
            self.assertTrue(grouped["proud"][0]["system_template"])
            # mood state drives sticker choice
            mc.MoodState(Path(d)).observe("انت غبي")
            out3 = soc.ai_send_sticker(o)
            self.assertEqual(out3["emotion_source"], "mood_state")
            self.assertIn(out3["emotion"]["emotion"], ("sulking", "proud"))


class TestClips(unittest.TestCase):
    def test_system_locked_user_cannot_disable_external_only(self):
        with tempfile.TemporaryDirectory() as d:
            o = owner(d)
            with mock.patch.dict(os.environ,
                                 {"NEXUS_CLIPS_EXTERNAL_ENABLED": "1"}):
                policy = mc.ClipSettings(Path(d)).effective()
                self.assertTrue(policy["enabled"] and policy["locked"])
                self.assertFalse(policy["user_can_change"])
                with self.assertRaises(ValueError) as ctx:
                    mc.ClipSettings(Path(d)).save_preference(False)
                self.assertIn("لا يستطيع المستخدم العادي",
                              str(ctx.exception))
                # web = link-only card, no browser playback/download
                out = mc.send_clip(o, {
                    "channel": "web",
                    "clip_url": "https://cdn.example.com/fun.mp4?token=SECRET",
                    "caption": "شوف 🎬"})
                self.assertEqual(out["render"], "link_only")
                self.assertFalse(out["autoplay"])
                self.assertFalse(out["browser_download"])
                self.assertNotIn("SECRET", json.dumps(out))
                # external channel delivers through the channel itself
                soc.ExternalLinks(Path(d)).link(
                    "telegram", FAKE_TG_TOKEN, FAKE_TG_ID)
                fake = FakeOpener()
                out = mc.send_clip(o, {
                    "channel": "telegram",
                    "clip_url": "https://cdn.example.com/fun.mp4",
                    "caption": "مقطع"}, opener=fake)
                self.assertTrue(out["ok"])
                self.assertIn("sendVideo", fake.calls[-1]["url"])
                self.assertNotIn(FAKE_TG_TOKEN, json.dumps(out))
                # TikTok/Instagram totally excluded
                for bad in ("tiktok", "instagram"):
                    with self.assertRaises(ValueError):
                        mc.send_clip(o, {"channel": bad,
                                         "clip_url": "https://x.co/a.mp4"})
                # local file clip: web refused (no heavy browser),
                # telegram multipart sendVideo works, path escape refused
                ws = Path(d) / "workspace" / "clips"
                ws.mkdir(parents=True)
                (ws / "fun.mp4").write_bytes(b"\x00" * 128)
                with self.assertRaises(ValueError):
                    mc.send_clip(o, {"channel": "web",
                                     "clip_path": "clips/fun.mp4"})
                out = mc.send_clip(o, {"channel": "telegram",
                                       "clip_path": "clips/fun.mp4"},
                                   opener=fake)
                self.assertTrue(out["ok"])
                with self.assertRaises(ValueError):
                    mc.send_clip(o, {"channel": "telegram",
                                     "clip_path": "../secret.mp4"},
                                 opener=fake)
            # system disabled: sending refused, user cannot re-enable
            with mock.patch.dict(os.environ,
                                 {"NEXUS_CLIPS_EXTERNAL_ENABLED": "0"}):
                with self.assertRaises(ValueError):
                    mc.send_clip(o, {"channel": "web",
                                     "clip_url": "https://x.co/a.mp4"})
                with self.assertRaises(ValueError):
                    mc.ClipSettings(Path(d)).save_preference(True)
            # no system decision: user preference honoured
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("NEXUS_CLIPS_EXTERNAL_ENABLED", None)
                out = mc.ClipSettings(Path(d)).save_preference(False)
                self.assertFalse(out["enabled"])
                self.assertTrue(out["user_can_change"])

    def test_clip_safety_modes_expert_warning(self):
        with tempfile.TemporaryDirectory() as d:
            o = owner(d)
            SafetySettings(Path(d)).save({"mode": "unrestricted"})
            with mock.patch.dict(os.environ,
                                 {"NEXUS_CLIPS_EXTERNAL_ENABLED": "1"}):
                out = mc.send_clip(o, {
                    "channel": "web", "clip_url": "https://x.co/a.mp4",
                    "caption": "احذف كل البيانات نهائياً"})
                # very-dangerous caption pauses with expert warning
                self.assertTrue(out.get("confirmation_required"))
                self.assertIn("راجع شخص خبير رجاءً", out["answer"])
                out2 = mc.send_clip(o, {
                    "channel": "web", "clip_url": "https://x.co/a.mp4",
                    "caption": "احذف كل البيانات نهائياً"},
                    confirmation_id=out["confirmation_id"])
                self.assertTrue(out2["ok"])


class TestHttpE2E(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = TenantStore(self.root)
        handler = make_handler(None, None, None, tenants=self.store,
                               bridge=Bridge(self.root))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever,
                         daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.tmp.cleanup()

    def call(self, path, data=None, token=None):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(data).encode() if data is not None else None,
            headers={"Content-Type": "application/json",
                     **({"Authorization": f"Bearer {token}"} if token
                        else {})},
            method="POST" if data is not None else "GET")
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def register(self, name):
        code, _ = self.call("/api/auth/register",
                            {"username": name, "password": "password-123"})
        self.assertEqual(code, 200)
        return self.store.login(name, "password-123")

    def test_mood_clips_emotion_flow_isolation_gateway(self):
        with mock.patch.dict(os.environ,
                             {"NEXUS_CLIPS_EXTERNAL_ENABLED": "1"}):
            ta, tb = self.register("mooduser1"), self.register("mooduser2")
            # provoke via chat -> sulky reply; serious task still runs
            code, out = self.call("/api/chat", {"task": "انت غبي"}, ta)
            self.assertEqual(code, 200)
            self.assertTrue(out["mood_reply"])
            code, out = self.call("/api/chat",
                                  {"task": "calculate 6*7"}, ta)
            self.assertEqual(code, 200)
            self.assertIn("42", out["answer"])  # never blocked
            # apology reconciles
            code, out = self.call("/api/chat",
                                  {"task": "آسف حقك علي، calculate 2+2"}, ta)
            self.assertIn("صلحنا", out["answer"])
            self.assertEqual(out["mood"]["state"], "normal")
            # mood settings + reconcile endpoint; bob isolated
            code, out = self.call("/api/mood/settings",
                                  {"duration_minutes": 3}, ta)
            self.assertEqual(out["mood"]["duration_minutes"], 3)
            code, state_b = self.call("/api/state", token=tb)
            self.assertEqual(state_b["social"]["mood"]["state"], "normal")
            self.assertEqual(
                state_b["social"]["sticker_counts_by_emotion"]["joy"], 0)
            # emotion sticker + system pack + classification
            code, out = self.call("/api/stickers/ai-send",
                                  {"channel": "web",
                                   "context": "مبروك نجحنا 🎉"}, ta)
            self.assertTrue(out["ok"])
            self.assertIn(out["emotion"]["emotion"],
                          ("celebration", "joy"))
            code, pack = self.call("/api/stickers/system-pack", {}, ta)
            self.assertGreaterEqual(len(pack["created"]), 10)
            code, grouped = self.call("/api/stickers/by-emotion",
                                      {"emotion": "sulking"}, ta)
            self.assertTrue(grouped["stickers"])
            self.assertTrue(all(s["emotion"] == "sulking"
                                for s in grouped["stickers"]))
            # clips: system-locked, user cannot disable; web link-only
            code, out = self.call("/api/clips/preference",
                                  {"enabled": False}, ta)
            self.assertEqual(code, 400)
            self.assertIn("المستخدم العادي", out["error"])
            code, out = self.call("/api/clips/send", {
                "channel": "web",
                "clip_url": "https://cdn.example.com/fun.mp4",
                "caption": "🎬"}, ta)
            self.assertEqual(out["render"], "link_only")
            self.assertFalse(out["browser_download"])
            code, out = self.call("/api/clips/send", {
                "channel": "tiktok",
                "clip_url": "https://cdn.example.com/fun.mp4"}, ta)
            self.assertEqual(code, 400)
            self.assertIn("مستثنى تماماً", out["error"])
            # state shows mood/clips/emotions, no secrets
            code, state_a = self.call("/api/state", token=ta)
            social = state_a["social"]
            self.assertIn("mood", social)
            self.assertTrue(social["clips"]["policy"]["locked"])
            self.assertGreater(
                social["sticker_counts_by_emotion"]["sulking"], 0)
            # gateway token (agent scope): mood + clips + emotion
            _, tok = self.call("/api/gateway/tokens",
                               {"name": "mc", "scopes": ["agent"]}, ta)
            gt = tok["token"]
            code, out = self.call("/v1/capabilities/mood", {}, gt)
            self.assertEqual(code, 200)
            self.assertIn("mood", out)
            code, out = self.call("/v1/capabilities/clips/send", {
                "channel": "web",
                "clip_url": "https://cdn.example.com/x.mp4"}, gt)
            self.assertTrue(out["ok"])
            code, out = self.call("/v1/capabilities/stickers/ai-send", {
                "channel": "web", "emotion": "surprise"}, gt)
            self.assertEqual(out["emotion"]["emotion"], "surprise")


if __name__ == "__main__":
    unittest.main()
