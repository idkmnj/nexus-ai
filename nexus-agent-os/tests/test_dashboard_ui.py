"""Dashboard identity/UI: local asset, multi-panel layout, real counters."""
import json
import sys
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from nexus_os import Agent, Config, CronScheduler, Profile, build_registry  # noqa: E402
from nexus_os import provider_settings as ps  # noqa: E402
from nexus_os.bridge import Bridge  # noqa: E402
from nexus_os.dashboard import IDENTITY_IMAGE, PAGE, make_handler  # noqa: E402
from nexus_os.tenants import TenantStore  # noqa: E402


class DashboardUiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.config = Config(root)
        self.profile = Profile(root, "default")
        self.agent = Agent(ps.provider_for_slot(self.config, "main"),
                           build_registry(self.profile.workspace),
                           memory=self.profile.memory,
                           skills=self.profile.skills)
        self.tenants, self.bridge = TenantStore(root), Bridge(root)
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(
            self.agent, self.profile,
            CronScheduler(self.profile.dir / "cron.json"),
            config=self.config, tenants=self.tenants, bridge=self.bridge))
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown()
        self.tmp.cleanup()

    def _get(self, path, token=None):
        req = urllib.request.Request(
            self.base + path,
            headers={"Authorization": f"Bearer {token}"} if token else {})
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.headers.get_content_type(), r.read()

    def test_identity_asset_local_and_served(self):
        self.assertTrue(IDENTITY_IMAGE.exists())
        self.assertEqual(IDENTITY_IMAGE.parent.name, "assets")
        self.assertIn("/assets/identity.jpg", PAGE)
        self.assertIn("object-fit:cover", PAGE)
        code, ctype, body = self._get("/assets/identity.jpg")
        self.assertEqual((code, ctype), (200, "image/jpeg"))
        self.assertEqual(body, IDENTITY_IMAGE.read_bytes())

    def test_page_js_escapes_intact(self):
        # PAGE must stay a raw string: a plain string turns JS '\n'
        # into a literal newline inside quotes = dead script in browser.
        self.assertIn(r"join('\n')", PAGE)
        self.assertNotIn("join('\n')", PAGE)

    def test_multi_panel_layout_sections(self):
        for section in ("sec-account", "sec-provider", "sec-chat", "sec-tree",
                        "sec-memory", "sec-skills", "sec-cron", "sec-plugins",
                        "sec-status", "sec-scenarios", "cntSkills"):
            self.assertIn(section, PAGE)

    def test_agreed_three_panel_composition_chat_first(self):
        # Agreed desktop composition: cat identity sidebar, chat/agent
        # stream first in main workspace, inspector panel; provider and
        # settings below the chat, never burying it.
        self.assertIn('class="col sidebar"', PAGE)
        self.assertIn('class="col workspace"', PAGE)
        self.assertIn('class="col inspector"', PAGE)
        self.assertIn('class="topbar"', PAGE)
        self.assertLess(PAGE.index('id="sec-chat"'), PAGE.index('id="sec-provider"'))
        self.assertLess(PAGE.index('id="sec-chat"'), PAGE.index('id="sec-gateway"'))
        self.assertLess(PAGE.index('id="sec-tree"'), PAGE.index('id="sec-provider"'))
        self.assertIn('grid-template-columns:290px minmax(0,1fr) 350px', PAGE)

    def test_cat_bridge_spans_top_between_panels(self):
        # Owner request: cat identity also on top, as a bridge linking
        # the right sidebar and the left inspector across the page.
        self.assertIn('class="bridge"', PAGE)
        self.assertIn('class="bridge-img"', PAGE)
        self.assertIn(".bridge{grid-column:1/-1", PAGE)
        self.assertIn("grid-template-rows:auto minmax(0,1fr)", PAGE)
        self.assertIn("bridge-label right", PAGE)
        self.assertIn("bridge-label left", PAGE)
        # Bridge sits above both side panels and the workspace.
        self.assertLess(PAGE.index('class="bridge"'),
                        PAGE.index('class="col sidebar"'))
        self.assertLess(PAGE.index('class="bridge"'),
                        PAGE.index('class="col workspace"'))
        self.assertLess(PAGE.index('class="bridge"'),
                        PAGE.index('class="col inspector"'))
        # Sidebar identity card is kept as well ("فوق كمان").
        self.assertGreaterEqual(PAGE.count("/assets/identity.jpg"), 3)

    def test_screenshot_style_all_options_grid(self):
        # Owner screenshot: dark navy + cyan, right sessions sidebar,
        # center "all options" grouped grid, left inspector, composer.
        for text in ("كل الخيارات — كل ما أضفناه", "+ جلسة جديدة",
                     "ابحث في الجلسات", "التحكم بالجهاز", "مساحتي",
                     "نبض سريع", "اكتب للوكيل", "إرسال", "إرفاق",
                     "لوحة القيادة", "كانبان", "استوديو التدريب",
                     "السطح العام الحر", "#19c8f5", 'id="sec-options"',
                     'class="opt-grid"', 'class="composer"'):
            self.assertIn(text, PAGE)
        # Grid sits in the center above the chat/composer, bridge on top.
        self.assertLess(PAGE.index('class="bridge"'),
                        PAGE.index('id="sec-options"'))
        self.assertLess(PAGE.index('id="sec-options"'),
                        PAGE.index('id="sec-chat"'))
        # Counters (real) live in the left inspector now.
        self.assertGreater(PAGE.index('id="cntSkills"'),
                           PAGE.index('class="col inspector"'))
        self.assertEqual(PAGE.count('class="opt-tile"'), 15)


    def test_mobile_three_columns_visible_side_by_side(self):
        # Owner phone screenshot: left inspector was missing because the
        # panels stacked vertically. Reference keeps right/center/left
        # visible together at every width — never stack them.
        self.assertIn(
            "@media(max-width:760px){.layout{grid-template-columns:"
            "24% minmax(0,1fr) 24%", PAGE)
        self.assertIn(
            "@media(max-width:1180px){.layout{grid-template-columns:"
            "23% minmax(0,1fr) 23%", PAGE)
        self.assertNotIn(".col.inspector{order:3", PAGE)
        self.assertNotIn(".layout{display:flex;flex-direction:column", PAGE)
        self.assertNotIn(".col.inspector{grid-column:1/-1", PAGE)
        # Each column scrolls on its own inside the fixed-height grid.
        self.assertIn(".col{overflow-y:auto;overflow-x:hidden", PAGE)

    def test_center_is_old_ui_only_rest_moved_left(self):
        # Owner: nothing under the chat in the center — old UI exactly
        # (new chat + all-options grid + chat). Everything else, with
        # the identity image, lives in the left inspector; all later
        # features stay present and wired there.
        center = PAGE[PAGE.index('<main class="col workspace">'):
                      PAGE.index('</main>')]
        for kept in ('محادثة جديدة', 'id="sec-options"', 'id="sec-chat"',
                     'اكتب للوكيل', 'إرسال', 'إرفاق'):
            self.assertIn(kept, center)
        for moved in ('sec-safety', 'sec-tree', 'sec-log', 'sec-provider',
                      'sec-gateway', 'sec-images', 'sec-scenarios',
                      'sec-capabilities', 'sec-social'):
            self.assertNotIn(f'id="{moved}"', center)
        left = PAGE[PAGE.index('<aside class="col inspector">'):]
        self.assertIn('/assets/identity.jpg', left)
        for moved in ('sec-safety', 'sec-tree', 'sec-log', 'sec-provider',
                      'sec-gateway', 'sec-images', 'sec-scenarios',
                      'sec-capabilities', 'sec-social', 'sec-status',
                      'sec-memory', 'sec-skills', 'sec-cron',
                      'sec-plugins', 'sec-snaps', 'sec-privacy'):
            self.assertIn(f'id="{moved}"', left)
        # Image sits above the moved sections in the left panel.
        self.assertLess(left.index('/assets/identity.jpg'),
                        left.index('id="sec-provider"'))

    def test_each_feature_in_its_right_left_slot(self):
        right = PAGE[PAGE.index('<aside class="col sidebar">'):
                     PAGE.index('<main class="col workspace">')]
        left = PAGE[PAGE.index('<aside class="col inspector">'):]
        # Right: identity, sessions, nav, account/device pairing.
        for kept in ('+ جلسة جديدة', 'ابحث في الجلسات', 'التحكم بالجهاز',
                     'id="mainNav"', 'id="sec-account"'):
            self.assertIn(kept, right)
        # Left: workspace image, counters, engine/memory/every feature.
        for kept in ('مساحتي', 'نبض سريع', 'id="sec-provider"',
                     'id="sec-memory"', 'id="sec-capabilities"'):
            self.assertIn(kept, left)
        # No feature card duplicated across panels; one nav list only.
        self.assertEqual(PAGE.count('class="nav"'), 14)
        for sec in ('sec-account', 'sec-provider', 'sec-memory',
                    'sec-chat', 'sec-options'):
            self.assertEqual(PAGE.count(f'id="{sec}"'), 1, sec)

    def test_state_counters_are_real(self):
        self.tenants.register("uiuser", "ui-pass-123")
        token = self.tenants.login("uiuser", "ui-pass-123")
        _, _, raw = self._get("/api/state", token)
        s = json.loads(raw)
        self.assertEqual(s["counters"]["skills"], 0)
        self.assertEqual(s["memory_meta"]["memory_limit"], 2200)
        self.assertEqual(s["memory_meta"]["user_limit"], 1375)
        self.assertEqual(s["status"]["compaction_at_chars"],
                         int(s["status"]["max_context_chars"] * 0.75))
        self.assertIn("enabled", s["plugins"])
        tenant = self.tenants.authenticate(token)
        tenant.skills.create_or_update("real-skill", "d", "steps")
        _, _, raw = self._get("/api/state", token)
        s = json.loads(raw)
        self.assertEqual(s["counters"]["skills"], 1)
        self.assertEqual(s["skills_list"][0]["name"], "real-skill")


    def test_state_user_md_not_shadowed_by_username(self):
        # Regression (live E2E): duplicate "user" key in /api/state made
        # the USER.md textarea show the username, and saving memory
        # would overwrite USER.md with it.
        self.tenants.register("memuser", "mem-pass-123")
        token = self.tenants.login("memuser", "mem-pass-123")
        tenant = self.tenants.authenticate(token)
        tenant.memory.user.write("- يفضل الرد العراقي")
        tenant.memory.facts.write("- بغداد عاصمة العراق")
        _, _, raw = self._get("/api/state", token)
        s = json.loads(raw)
        self.assertIn("يفضل الرد العراقي", s["user"])
        self.assertEqual(s["username"], "memuser")
        # Hybrid search must find facts saved in memory layers.
        from urllib.parse import quote
        _, _, raw = self._get("/api/search?q=" + quote("بغداد"), token)
        results = json.loads(raw)["results"]
        self.assertTrue(any(r["source"] == "MEMORY.md" for r in results),
                        results)

    def test_tenant_cron_scheduler_started_by_dashboard(self):
        # Regression (live E2E): tenant cron jobs added in web mode
        # never ran because only the owner scheduler was started.
        self.tenants.register("cronuser", "cron-pass-123")
        token = self.tenants.login("cronuser", "cron-pass-123")
        tenant = self.tenants.authenticate(token)
        self._get("/api/state", token)  # builds tenant agent
        thread = getattr(tenant.scheduler, "_thread", None)
        self.assertIsNotNone(thread)
        self.assertTrue(thread.is_alive())
        # start() is idempotent
        self.assertIs(tenant.scheduler.start(object()), thread)
        tenant.scheduler.stop()


if __name__ == "__main__":
    unittest.main()
