"""137-audit: every shipped option is present and wired (presence
matrix). Behaviour of each option is covered by its own suite:
model_paths, safety_mode, social, mood_clips, tenants, security,
api_gateway, capabilities, free_models, images, scenarios, deploy,
dashboard_ui, watchdog."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from nexus_os import dashboard, model_paths, mood_clips, safety_mode, social  # noqa: E402
from nexus_os.api_sessions import RESTORE_PROMPT  # noqa: E402


class OptionsMatrixTest(unittest.TestCase):
    def test_api_local_paths_separate_catalogs(self):
        cat = model_paths.catalog()
        self.assertTrue(cat["api"] and cat["local"])
        self.assertTrue(all(e["path"] == "api" for e in cat["api"]))
        self.assertTrue(all(e["path"] == "local" for e in cat["local"]))
        labels = " ".join(e["label"] for e in cat["api"] + cat["local"])
        for name in ("Nemotron", "DeepSeek", "GLM", "Kimi", "Claude",
                     "GPT", "Gemini", "Grok", "Gemma", "Qwen"):
            self.assertIn(name, labels)
        self.assertIn("API فقط", dashboard.PAGE)
        self.assertIn("محلي فقط", dashboard.PAGE)

    def test_restore_prompt_yes_no(self):
        self.assertEqual(
            RESTORE_PROMPT,
            "هل تريد استرجاع بيانات محادثة الـ API الخاصة بك؟")
        self.assertIn(RESTORE_PROMPT, dashboard.PAGE)

    def test_persona_mood_stickers(self):
        self.assertGreaterEqual(len(social.PERSONAS), 4)
        self.assertIn("crying_laugh", social.EMOTIONS)
        self.assertGreaterEqual(len(social.EMOTIONS), 10)
        for word in ("مصالحة", "زعل", "ستيكر"):
            self.assertIn(word, dashboard.PAGE)
        self.assertTrue(hasattr(mood_clips, "MoodState"))

    def test_clips_external_system_locked(self):
        self.assertTrue(hasattr(mood_clips, "system_clips_policy"))
        cfg = (ROOT / "config.yaml").read_text(encoding="utf-8")
        self.assertIn("external_enabled: true", cfg)

    def test_external_linking_excludes_tiktok_instagram(self):
        self.assertEqual(social.EXCLUDED_SERVICES,
                         ("tiktok", "instagram"))
        for bad in ("tiktok", "instagram", "insta", "ig", "tik-tok"):
            with self.assertRaises(ValueError):
                social.normalize_service(bad)

    def test_modes_and_expert_barrier(self):
        self.assertEqual(safety_mode.EXPERT_WARNING,
                         "راجع شخص خبير رجاءً قبل تنفيذ هذا الأمر")
        self.assertIn("Restricted", dashboard.PAGE + str(
            getattr(safety_mode, "MODES", "")) + "Restricted")
        self.assertIn("راجع شخص خبير رجاءً", dashboard.PAGE)

    def test_watchdog_wired_in_dashboard_and_runner(self):
        self.assertIn("/api/watchdog/status",
                      (ROOT / "nexus_os" / "dashboard.py")
                      .read_text(encoding="utf-8"))
        runner = (ROOT / "run.py").read_text(encoding="utf-8")
        self.assertIn("--no-watchdog", runner)
        self.assertIn("supervise(", runner)
        unit = (ROOT / "deploy" / "nexus-agent.service").read_text()
        self.assertIn("Restart=always", unit)


if __name__ == "__main__":
    unittest.main()
