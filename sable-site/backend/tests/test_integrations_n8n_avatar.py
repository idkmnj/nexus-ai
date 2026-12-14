"""n8n-workflows + Firecrawl/PostHog/Playwright/Composio + avatar.
Run: python3 -m unittest tests.test_integrations_n8n_avatar -v"""
import base64
import hashlib
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from modules import agent_intel, curated, github_tools, integrations
from modules import n8n_workflows as n8n

ROOT = Path(__file__).resolve().parents[2]
USER = "u_test"


class TestN8n(unittest.TestCase):
    def test_status_honest_no_vendor(self):
        st = n8n.status()
        self.assertFalse(st["upstream"]["vendored_or_run"])
        self.assertIn("MIT", st["upstream"]["license"])
        self.assertNotEqual(st["upstream"]["readme_claims"]["workflows"],
                            st["upstream"]["tree_observed"]["workflow_files"])
        self.assertFalse(st["rules"]["external_execution"])
        self.assertFalse(st["rules"]["keys_accepted"])

    def test_plan_export_audit(self):
        plan = n8n.plan_workflow("أتمتة فواتير وإرسال تذكير")
        self.assertEqual(plan["risk"], "high")
        self.assertTrue(any(s["approval_required"]
                            for s in plan["steps"]))
        out = n8n.export_n8n_json(pattern_id="lead-capture")
        wf = out["workflow"]
        self.assertFalse(wf["active"])
        self.assertFalse(out["credentials_included"])
        types = {n["type"] for n in wf["nodes"]}
        self.assertEqual(types, {"n8n-nodes-base.manualTrigger",
                                 "n8n-nodes-base.set"})
        audit = n8n.audit_workflow({"name": "x", "active": True, "nodes": [
            {"name": "h", "type": "n8n-nodes-base.httpRequest",
             "parameters": {"url": "https://example.com/?k=1"},
             "credentials": {"a": {}}}]})
        self.assertEqual(audit["risk"], "high")
        self.assertFalse(audit["executed"])
        self.assertEqual(audit["external_hosts"], ["example.com"])
        with self.assertRaises(PermissionError):
            n8n.run({"op": "execute_workflow"})


class TestIntegrations(unittest.TestCase):
    def test_status_licenses(self):
        st = integrations.status()["services"]
        self.assertIn("AGPL", st["firecrawl"]["license"])
        self.assertIn("MIT", st["posthog"]["license"])
        self.assertIn("Apache", st["playwright"]["license"])
        self.assertIn("MIT", st["composio"]["license"])
        self.assertTrue(st["playwright"]["present"])

    def test_local_ops_work_no_keys(self):
        md = integrations.html_to_markdown(
            '<h1>مرحبا</h1><p>نص <a href="https://example.com">رابط</a>'
            '</p><script>evil()</script>')
        self.assertIn("# مرحبا", md["markdown"])
        self.assertNotIn("evil", md["markdown"])
        f = integrations.funnel(
            [{"distinct_id": "a", "event": "view"},
             {"distinct_id": "a", "event": "buy"},
             {"distinct_id": "b", "event": "view"}], ["view", "buy"])
        self.assertEqual(f["steps"][1]["conversion_from_first"], 0.5)
        with self.assertRaises(ValueError):
            integrations.validate_event(
                {"event": "x", "properties": {"api_key": "zzz"}})
        plan = integrations.plan_tool_call("gmail", "send")
        self.assertTrue(plan["write"])
        self.assertTrue(plan["approval_required"])

    def test_external_gates_and_mock_transport(self):
        # no approval -> refused even with a key
        with self.assertRaises(PermissionError):
            integrations.run(USER, {"service": "firecrawl", "args": {
                "op": "scrape_url", "url": "https://example.com",
                "api_key": "user-key"}})
        # approval but no user key -> refused, nothing planted
        with self.assertRaises(ValueError):
            integrations.run(USER, {"service": "firecrawl",
                                    "approved": True, "args": {
                                        "op": "scrape_url",
                                        "url": "https://example.com"}})
        seen = {}

        def fake(url, payload, headers):
            seen.update(url=url, payload=payload, headers=headers)
            return {"success": True, "data": {"markdown": "# hi"}}

        r = integrations.run(USER, {"service": "firecrawl",
                                    "approved": True, "args": {
                                        "op": "scrape_url",
                                        "url": "https://example.com",
                                        "api_key": "user-key"}},
                             transport=fake)
        self.assertEqual(r["markdown"], "# hi")
        self.assertFalse(r["key_stored"])
        self.assertEqual(seen["headers"]["Authorization"],
                         "Bearer user-key")
        # private target refused
        with self.assertRaises((ValueError, PermissionError)):
            integrations.run(USER, {"service": "firecrawl",
                                    "approved": True, "args": {
                                        "op": "scrape_url",
                                        "url": "https://127.0.0.1/admin",
                                        "api_key": "k"}}, transport=fake)
        # composio live route unverified: nothing sent without transport
        with self.assertRaises(ValueError):
            integrations.run(USER, {"service": "composio",
                                    "approved": True, "args": {
                                        "op": "execute_tool",
                                        "toolkit": "gmail", "action": "send",
                                        "api_key": "k"}})

    def test_playwright_real_local_html(self):
        r = integrations.run(USER, {"service": "playwright",
                                    "approved": True, "args": {
                                        "op": "check_html",
                                        "html": "<title>Sable</title>"
                                                "<h1>مرحبا</h1>"
                                                "<button>go</button>"}})
        self.assertEqual(r["title"], "Sable")
        self.assertIn("مرحبا", r["text"])
        self.assertEqual(r["buttons"], 1)
        r = integrations.run(USER, {"service": "playwright",
                                    "approved": True, "args": {
                                        "op": "screenshot_html",
                                        "html": "<h1 style='color:red'>"
                                                "Sable</h1>"}})
        png = base64.b64decode(r["screenshot_png_base64"])
        self.assertTrue(png.startswith(b"\x89PNG"))
        with self.assertRaises(PermissionError):
            integrations.run(USER, {"service": "playwright", "args": {
                "op": "check_html", "html": "<p>x</p>"}})


class TestAutoLinkAndAvatar(unittest.TestCase):
    def test_registry_curated_intel(self):
        reg = github_tools.status()
        names = {t["name"] for t in reg["tools"]}
        self.assertTrue({"n8n-workflows", "firecrawl", "posthog",
                         "playwright", "composio"} <= names)
        skills = {c["name"] for c in curated.CATALOG}
        self.assertTrue({"n8n-automation", "web-data-firecrawl",
                         "product-analytics-posthog",
                         "browser-qa-playwright",
                         "app-toolkits-composio"} <= skills)
        for c in curated.CATALOG:
            if c["name"] in skills and c["name"].endswith(
                    ("automation", "firecrawl", "posthog", "playwright",
                     "composio")):
                self.assertFalse(c["enabled"], c["name"])
        r = agent_intel.route_task("ابنِ أتمتة n8n واختبر أمانها")
        self.assertEqual(r["recommended_tool"]["tool"], "n8n-workflows")
        self.assertEqual(r["agents_total"], 9)

    def test_avatar_above_composer_and_local_model(self):
        html = (ROOT / "frontend" / "index.html").read_text(
            encoding="utf-8")
        self.assertIn('class="composer-avatar"', html)
        self.assertLess(html.index('class="composer-avatar"'),
                        html.index('<div class="composer">'))
        self.assertIn("sable-avatar.jpg", html)
        self.assertIn("brand==='ollama'||brand==='sable'", html)
        avatar = ROOT / "frontend" / "sable-avatar.jpg"
        self.assertTrue(avatar.is_file())
        self.assertEqual(
            hashlib.sha256(avatar.read_bytes()).hexdigest(),
            "eab62ce11bed90427c6ff03af377dff1b6c6c84251376063ed5135f22df6d588")
        # white site + Arabic-only call + voice gender unchanged
        self.assertIn("--bg:#ffffff", html)
        self.assertIn("sable-voice-gender", html)
        self.assertIn("المكالمة عربي فقط", html)


if __name__ == "__main__":
    unittest.main()
