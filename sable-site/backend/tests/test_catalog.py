import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SABLE_DATA_DIR", tempfile.mkdtemp(prefix="sable-catalog-test-"))
from modules import db, security, catalog, prefs

class Catalog(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from pathlib import Path
        security.init_secret(Path(os.environ["SABLE_DATA_DIR"]))
        db.init(Path(os.environ["SABLE_DATA_DIR"]))
        cls.data = catalog.catalog()  # cached snapshot or live public catalogs

    def test_counts_and_badges(self):
        counts = {}
        for m in self.data["models"]:
            counts[m["provider"]] = counts.get(m["provider"], 0) + 1
            self.assertTrue(m["company"] and m["glyph"] and m["bg"])
        self.assertGreaterEqual(counts.get("openrouter", 0), 400)
        self.assertEqual(counts.get("groq"), 14)
        for p in ("openai", "anthropic", "gemini", "deepseek", "mistral", "ollama"):
            self.assertGreater(counts.get(p, 0), 0, p)
        self.assertGreaterEqual(len(self.data["tools"]), 26)

    def test_search_and_pagination_lazy(self):
        r = catalog.search("alice", {"q": "gemini", "per_page": "5"})
        self.assertGreater(r["total"], 5)
        self.assertEqual(len(r["items"]), 5)  # one lazy page only
        r2 = catalog.search("alice", {"provider": "openrouter", "page": "2", "per_page": "40"})
        self.assertEqual(len(r2["items"]), 40)
        self.assertNotEqual(r["items"][0]["model"], r2["items"][0]["model"])
        t = catalog.search("alice", {"kind": "tools", "q": "ruff"})
        self.assertEqual(t["total"], 1)

    def test_select_isolated_per_user(self):
        out = catalog.select("alice", {"provider": "openrouter",
                                       "model": "google/gemini-2.5-flash"})
        self.assertEqual(out["selected"]["provider"], "openrouter")
        self.assertEqual(prefs.get("alice")["default_model"], "google/gemini-2.5-flash")
        self.assertNotEqual(prefs.get("bob")["default_model"], "google/gemini-2.5-flash")
        with self.assertRaises(PermissionError):
            catalog.select("g_guest", {"provider": "groq", "model": "openai/gpt-oss-120b"})

if __name__ == "__main__":
    unittest.main()
