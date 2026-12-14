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
        # 1000+ provider+model entries from public sources only; extra
        # hosts are wired openai-compatible with a source https /v1 base.
        self.assertGreaterEqual(len(self.data["models"]), 1200)
        self.assertGreaterEqual(len(counts), 50)
        # Curated reputable hosts added; unrestricted/abliterated excluded.
        for p in ("perplexity-agent", "nova", "oci", "modelscope", "sakana"):
            self.assertGreater(counts.get(p, 0), 0, p)
        for p in counts:
            self.assertNotIn("abliterat", p)
            self.assertNotIn("unrestricted", p)
            self.assertNotIn("uncensored", p)
        for m in self.data["models"]:
            if m.get("via") == "openai-compatible":
                self.assertTrue(m["base_url"].startswith("https://"))
                self.assertTrue(m["base_url"].endswith("/v1"))
                self.assertNotEqual(m.get("status"), "deprecated")
                self.assertGreaterEqual(m.get("context") or 0, 32768)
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
        f = catalog.search("alice", {"reasoning": "1", "tool_call": "1",
                                     "min_context": "131072", "per_page": "60"})
        self.assertGreater(f["total"], 500)
        self.assertTrue(all(i["reasoning"] and i["tool_call"]
                            and (i["context"] or 0) >= 131072
                            for i in f["items"]))
        self.assertTrue(all("_q" not in i for i in f["items"]))
        self.assertGreaterEqual(len(f["providers"]), 50)
        self.assertTrue(all(p["benefit"] for p in f["providers"]))
        # 1000+ STRONG models: reasoning + tool_call + >=128k context.
        self.assertGreaterEqual(f["strong_total"], 1000)
        # Multi-word search matches separator ids; avatar+thinking present.
        for q in ("qwen coder", "llama 70b", "claude sonnet"):
            r = catalog.search("alice", {"q": q, "per_page": "5"})
            self.assertGreater(r["total"], 0, q)
            for i in r["items"]:
                self.assertTrue(i["avatar"]["company"] and i["avatar"]["glyph"]
                                and i["avatar"]["bg"])
                self.assertIn("supported", i["thinking"])
                self.assertTrue(i["benefit"])
        self.assertIn("selected", f)
        # Bad pagination never 500s.
        self.assertEqual(catalog.search("alice", {"page": "x"})["page"], 1)

    def test_select_isolated_per_user(self):
        out = catalog.select("alice", {"provider": "openrouter",
                                       "model": "google/gemini-2.5-flash"})
        self.assertEqual(out["selected"]["provider"], "openrouter")
        self.assertEqual(prefs.get("alice")["default_model"], "google/gemini-2.5-flash")
        self.assertNotEqual(prefs.get("bob")["default_model"], "google/gemini-2.5-flash")
        with self.assertRaises(PermissionError):
            catalog.select("g_guest", {"provider": "groq", "model": "openai/gpt-oss-120b"})

    def test_select_extra_host_isolated_no_key(self):
        extra = next(m for m in self.data["models"]
                     if m.get("via") == "openai-compatible")
        out = catalog.select("carol", {"provider": extra["provider"],
                                       "model": extra["model"]})
        self.assertFalse(out["has_key"])  # listing/selecting stores no key
        row = db.query_one("SELECT type,base_url,model,api_key_enc FROM providers "
                           "WHERE user_id=? AND name=?",
                           ("carol", extra["provider"]))
        self.assertEqual(row["type"], "openai-compatible")
        self.assertEqual(row["base_url"], extra["base_url"])
        self.assertEqual(row["model"], extra["model"])
        self.assertFalse(row["api_key_enc"])
        self.assertEqual(prefs.get("carol")["default_provider"], extra["provider"])
        self.assertNotEqual(prefs.get("dave")["default_model"], extra["model"])
        with self.assertRaises(ValueError):  # invented provider/model rejected
            catalog.select("carol", {"provider": "evil", "model": "x"})
        with self.assertRaises(ValueError):
            catalog.select("carol", {"provider": extra["provider"],
                                     "model": "not-a-real-model-xyz"})
        # Selection payload drives the chat card: needs key, avatar, thinking.
        self.assertFalse(out["chat_ready"])
        self.assertEqual([f["field"] for f in out["needs"]], ["api_key"])
        self.assertTrue(out["avatar"]["company"] and out["avatar"]["glyph"])
        self.assertIn("supported", out["thinking"])
        self.assertIn("مشفر", out["message_ar"])

if __name__ == "__main__":
    unittest.main()
