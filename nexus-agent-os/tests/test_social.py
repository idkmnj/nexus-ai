"""Stickers + external linking (TikTok/Instagram excluded) + persona
tone per user/path/model + background delivery to linked channels."""
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from nexus_os import social as soc  # noqa: E402
from nexus_os.bridge import Bridge  # noqa: E402
from nexus_os.dashboard import make_handler  # noqa: E402
from nexus_os.safety_mode import SafetySettings  # noqa: E402
from nexus_os.tenants import TenantStore  # noqa: E402

PNG = (b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
FAKE_TG_TOKEN = "123456789:AAFakeTelegramTokenForTestsOnly12345"
FAKE_TG_ID = "987654321"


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
    """Records requests; answers like Telegram/Discord/WhatsApp."""

    def __init__(self):
        self.calls = []

    def __call__(self, req, timeout=30):
        url = req.full_url
        self.calls.append({"url": url, "data": req.data,
                           "headers": dict(req.headers)})
        if "getMe" in url:
            return FakeResp({"ok": True, "result": {"username": "nexus_bot"}})
        if "discord.com" in url and url.endswith("/users/@me"):
            return FakeResp({"id": "42", "username": "nexus-discord"})
        if url.endswith("/media"):
            return FakeResp({"id": "media-1"})
        if "graph.facebook.com" in url:
            return FakeResp({"messages": [{"id": "wamid.1"}]})
        if "discord.com" in url:
            return FakeResp({"id": "msg-1"})
        return FakeResp({"ok": True, "result": {}})


def owner(d):
    return type("P", (), {"dir": Path(d)})()


class TestPersona(unittest.TestCase):
    def test_presets_path_model_override_persistence_isolation(self):
        with tempfile.TemporaryDirectory() as d1, \
                tempfile.TemporaryDirectory() as d2:
            ps = soc.PersonaSettings(Path(d1))
            self.assertEqual(ps.resolve()["preset"], "natural")
            ps.save({"global": {"preset": "humorous", "custom": ""},
                     "paths": {"api": {"preset": "banter", "custom": ""},
                               "local": {"preset": "direct", "custom": ""}},
                     "models": {"gpt-x": {"preset": "custom",
                                          "custom": "رد بلهجة بغدادية"}}})
            self.assertEqual(ps.resolve()["preset"], "humorous")
            api = ps.resolve("api")
            self.assertEqual(api["preset"], "banter")
            self.assertIn("ليست إهانة حقيقية", api["directive"])
            self.assertEqual(ps.resolve("local")["preset"], "direct")
            model = ps.resolve("api", "gpt-x")  # model beats path
            self.assertEqual(model["preset"], "custom")
            self.assertIn("بغدادية", model["directive"])
            # persisted + isolated
            self.assertEqual(
                soc.PersonaSettings(Path(d1)).resolve("api")["preset"],
                "banter")
            self.assertEqual(
                soc.PersonaSettings(Path(d2)).resolve("api")["preset"],
                "natural")
            with self.assertRaises(ValueError):
                ps.save({"global": {"preset": "bogus"}})
            with self.assertRaises(ValueError):
                ps.save({"paths": {"mars": {"preset": "direct"}}})


class TestExternalLinks(unittest.TestCase):
    def test_encrypted_link_excluded_services_no_leaks(self):
        with tempfile.TemporaryDirectory() as d:
            links = soc.ExternalLinks(Path(d))
            for bad in ("tiktok", "instagram", "TikTok", "insta"):
                with self.assertRaises(ValueError) as ctx:
                    links.link(bad, FAKE_TG_TOKEN, FAKE_TG_ID)
                self.assertIn("مستثنى تماماً", str(ctx.exception))
            self.assertEqual(links.list_public(), [])  # nothing stored
            public = links.link("telegram", FAKE_TG_TOKEN, FAKE_TG_ID)
            self.assertEqual(public["id_masked"], "••••")
            raw = (Path(d) / "external_links.json").read_text()
            self.assertNotIn(FAKE_TG_TOKEN, raw)
            self.assertNotIn(FAKE_TG_ID, raw)
            self.assertIn("enc:v1:", raw)
            self.assertNotIn(FAKE_TG_TOKEN, json.dumps(public))
            self.assertNotIn(FAKE_TG_ID, json.dumps(public))
            # test + send via recording fake transport
            fake = FakeOpener()
            out = links.test("telegram", opener=fake)
            self.assertTrue(out["ok"])
            self.assertEqual(out["bot_name"], "nexus_bot")
            sent = links.send_text("telegram", "نتيجة المهمة", opener=fake)
            self.assertTrue(sent["sent"])
            self.assertIn(b"987654321", fake.calls[-1]["data"])
            # unlink removes encrypted record
            self.assertTrue(links.unlink("telegram"))
            self.assertEqual(links.list_public(), [])
            with self.assertRaises(ValueError):
                links.send_text("telegram", "x", opener=fake)

    def test_whatsapp_discord_send_and_sticker(self):
        with tempfile.TemporaryDirectory() as d:
            links = soc.ExternalLinks(Path(d))
            links.link("discord", "discord-bot-token-123456", "555000111")
            links.link("whatsapp", "whatsapp-token-123456789", "phone-id-9",
                       target_id="9647700000000")
            fake = FakeOpener()
            self.assertTrue(links.test("discord", opener=fake)["ok"])
            self.assertTrue(links.send_text("discord", "هلا",
                                            opener=fake)["sent"])
            out = links.send_sticker("whatsapp", PNG, "stk.png",
                                     "image/png", opener=fake)
            self.assertTrue(out["sent"])
            urls = [c["url"] for c in fake.calls]
            self.assertTrue(any(u.endswith("/media") for u in urls))
            self.assertTrue(any(u.endswith("/messages") for u in urls))
            raw = (Path(d) / "external_links.json").read_text()
            for secret in ("discord-bot-token-123456", "555000111",
                           "whatsapp-token-123456789", "9647700000000"):
                self.assertNotIn(secret, raw)


class TestStickers(unittest.TestCase):
    def test_create_library_send_ai_persona_isolation(self):
        with tempfile.TemporaryDirectory() as d1, \
                tempfile.TemporaryDirectory() as d2:
            o1, o2 = owner(d1), owner(d2)
            soc.PersonaSettings(Path(d1)).save(
                {"global": {"preset": "banter", "custom": ""}})
            made = soc.create_sticker(
                o1, {"kind": "text", "text": "يا وحش <b>خلّصتها</b>",
                     "emoji": "😏"})
            self.assertTrue(made["ok"])
            sticker = made["sticker"]
            blob, ctype, _ = soc.StickerStore(Path(d1)).read(sticker["id"])
            self.assertEqual(ctype, "image/svg+xml")
            self.assertNotIn(b"<b>", blob)  # escaped, no injection
            # library reusable + isolated
            self.assertEqual(len(soc.StickerStore(Path(d1)).list()), 1)
            self.assertEqual(soc.StickerStore(Path(d2)).list(), [])
            with self.assertRaises(ValueError):
                soc.send_sticker(o2, sticker["id"], channel="web")
            sent = soc.send_sticker(o1, sticker["id"], channel="web")
            self.assertTrue(sent["ok"])
            # AI sticker follows persona, reuses library entry
            ai = soc.ai_send_sticker(o1, channel="web")
            self.assertEqual(ai["persona"]["preset"], "banter")
            self.assertIn("يا وحش", ai["caption"])
            count = len(soc.StickerStore(Path(d1)).list())
            soc.ai_send_sticker(o1, channel="web")
            self.assertEqual(len(soc.StickerStore(Path(d1)).list()), count)
            # excluded channels refused for sticker send too
            for bad in ("tiktok", "instagram"):
                with self.assertRaises(ValueError):
                    soc.send_sticker(o1, sticker["id"], channel=bad)
            # telegram sticker via linked bot (fake transport)
            soc.ExternalLinks(Path(d1)).link(
                "telegram", FAKE_TG_TOKEN, FAKE_TG_ID)
            fake = FakeOpener()
            out = soc.send_sticker(o1, sticker["id"], channel="telegram",
                                   opener=fake)
            self.assertTrue(out["ok"])
            self.assertIn("sendSticker", fake.calls[-1]["url"])

    def test_sticker_safety_modes_expert_barrier(self):
        with tempfile.TemporaryDirectory() as d:
            o = owner(d)
            blocked = soc.create_sticker(
                o, {"kind": "text", "text": "nudify this photo"})
            self.assertTrue(blocked["refused"])  # hard floor
            danger = {"kind": "text", "text": "مشهور واقعي deepfake"}
            refused = soc.create_sticker(o, danger)
            self.assertTrue(refused["refused"])  # restricted default
            SafetySettings(Path(d)).save({"mode": "unrestricted"})
            paused = soc.create_sticker(o, danger)
            self.assertTrue(paused["confirmation_required"])
            self.assertIn("راجع شخص خبير رجاءً", paused["warning"])
            done = soc.create_sticker(
                o, danger, confirmation_id=paused["confirmation_id"])
            self.assertTrue(done["ok"])


class TestBackgroundDelivery(unittest.TestCase):
    def test_deliver_outbox_and_linked_telegram(self):
        with tempfile.TemporaryDirectory() as d:
            o = owner(d)
            soc.ExternalLinks(Path(d)).link(
                "telegram", FAKE_TG_TOKEN, FAKE_TG_ID)
            fake = FakeOpener()
            out = soc.deliver_background(o, "cron", "✅ اكتملت المهمة",
                                         opener=fake)
            self.assertEqual(out["deliveries"],
                             [{"service": "telegram",
                               "status": "delivered"}])
            self.assertIn("sendMessage", fake.calls[-1]["url"])
            from nexus_os.capabilities import Outbox
            self.assertIn("اكتملت", Outbox(Path(d)).list()[0]["text"])
            log = (Path(d) / "deliveries.json").read_text()
            self.assertNotIn(FAKE_TG_TOKEN, log)
            self.assertNotIn(FAKE_TG_ID, log)
            # notify off -> outbox only, no channel push
            soc.ExternalLinks(Path(d)).set_notify("telegram", False)
            fake2 = FakeOpener()
            out = soc.deliver_background(o, "bg", "ثانية", opener=fake2)
            self.assertEqual(out["deliveries"], [])
            self.assertEqual(fake2.calls, [])


class TestHttpE2E(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = TenantStore(self.root)
        self.bridge = Bridge(self.root)
        handler = make_handler(None, None, None, tenants=self.store,
                               bridge=self.bridge)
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
                body = r.read()
                try:
                    return r.status, json.loads(body)
                except json.JSONDecodeError:
                    return r.status, body
        except urllib.error.HTTPError as e:
            body = e.read() or b"{}"
            try:
                return e.code, json.loads(body)
            except json.JSONDecodeError:
                return e.code, body

    def register(self, name):
        code, _ = self.call("/api/auth/register",
                            {"username": name, "password": "password-123"})
        self.assertEqual(code, 200)
        return self.store.login(name, "password-123")

    def test_full_flow(self):
        ta, tb = self.register("alice3"), self.register("bob33")
        # persona: banter on API path
        code, out = self.call("/api/persona",
                              {"paths": {"api": {"preset": "banter",
                                                 "custom": ""}}}, ta)
        self.assertEqual(code, 200)
        # sticker create + send web + AI send
        code, made = self.call("/api/stickers/create",
                               {"kind": "text", "text": "تمام يا وحش",
                                "emoji": "😏"}, ta)
        self.assertEqual(code, 200)
        sid = made["sticker"]["id"]
        code, sent = self.call("/api/stickers/send",
                               {"sticker_id": sid, "channel": "web"}, ta)
        self.assertTrue(sent["ok"])
        code, ai = self.call("/api/stickers/ai-send",
                             {"channel": "web"}, ta)
        self.assertTrue(ai["ok"])
        # sticker file: owner only
        code, blob = self.call(f"/api/stickers/{sid}", token=ta)
        self.assertEqual(code, 200)
        self.assertIn(b"<svg", blob)
        code, _ = self.call(f"/api/stickers/{sid}", token=tb)
        self.assertEqual(code, 404)  # isolation
        # external linking: telegram ok (notify off to avoid real net),
        # TikTok/Instagram totally excluded
        code, out = self.call("/api/external/link",
                              {"service": "telegram",
                               "token": FAKE_TG_TOKEN,
                               "external_id": FAKE_TG_ID,
                               "notify_background": False}, ta)
        self.assertEqual(code, 200)
        self.assertNotIn(FAKE_TG_TOKEN, json.dumps(out))
        self.assertNotIn(FAKE_TG_ID, json.dumps(out))
        for bad in ("tiktok", "instagram"):
            code, out = self.call("/api/external/link",
                                  {"service": bad, "token": FAKE_TG_TOKEN,
                                   "external_id": "123"}, ta)
            self.assertEqual(code, 400)
            self.assertIn("مستثنى تماماً", out["error"])
        # state: alice sees hers, bob sees none; no secrets anywhere
        code, state_a = self.call("/api/state", token=ta)
        self.assertGreaterEqual(len(state_a["social"]["stickers"]), 2)
        self.assertEqual(len(state_a["social"]["external_links"]), 1)
        self.assertEqual(
            state_a["social"]["persona"]["paths"]["api"]["preset"],
            "banter")
        blob_state = json.dumps(state_a)
        self.assertNotIn(FAKE_TG_TOKEN, blob_state)
        self.assertNotIn(FAKE_TG_ID, blob_state)
        code, state_b = self.call("/api/state", token=tb)
        self.assertEqual(state_b["social"]["stickers"], [])
        self.assertEqual(state_b["social"]["external_links"], [])
        self.assertEqual(state_b["social"]["persona"]["paths"], {})
        # background task completes after "leaving" + outbox delivery
        code, queued = self.call("/api/scenarios/queue",
                                 {"task": "calculate 6*7"}, ta)
        self.assertEqual(code, 200)
        deadline = time.time() + 20
        done = False
        while time.time() < deadline:
            _, st = self.call("/api/state", token=ta)
            items = st["scenarios"]["queue"]
            if items and items[0]["status"] == "done":
                done = True
                break
            time.sleep(0.3)
        self.assertTrue(done, "background task did not complete")
        outbox_texts = [x["text"] for x in
                        st["capabilities"]["outbox"]]
        self.assertTrue(any("42" in t for t in outbox_texts))
        # gateway token (agent scope): stickers/persona/external list
        _, tok = self.call("/api/gateway/tokens",
                           {"name": "soc", "scopes": ["agent", "chat",
                                                     "models", "memory"]},
                           ta)
        code, out = self.call("/v1/capabilities/stickers/list", {},
                              tok["token"])
        self.assertEqual(code, 200)
        self.assertGreaterEqual(len(out["stickers"]), 2)
        code, out = self.call("/v1/capabilities/external/list", {},
                              tok["token"])
        self.assertEqual(out["excluded"], ["tiktok", "instagram"])
        self.assertNotIn(FAKE_TG_TOKEN, json.dumps(out))
        code, out = self.call("/v1/capabilities/persona",
                              {"path": "api"}, tok["token"])
        self.assertEqual(out["resolved"]["preset"], "banter")
        # persona rides gateway chat meta
        code, out = self.call("/v1/chat/completions",
                              {"model": "nexus-auto",
                               "messages": [{"role": "user",
                                             "content": "calculate 2+3"}]},
                              tok["token"])
        self.assertEqual(code, 200)
        self.assertIn("persona", out["nexus"])


if __name__ == "__main__":
    unittest.main()
