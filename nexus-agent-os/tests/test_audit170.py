"""Full-audit regression tests (170+): companion containment, catalog."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "companion"))

from companion import Executor  # noqa: E402
from nexus_os import model_paths as mp  # noqa: E402


class Audit170Test(unittest.TestCase):
    def test_companion_code_search_cannot_escape_allowed(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "allowed"; base.mkdir()
            outside = Path(td) / "outside"; outside.mkdir()
            (outside / "secret.py").write_text("MARKER_OUTSIDE=1")
            (base / "ok.py").write_text("MARKER_INSIDE=1")
            try:
                os.symlink(outside, base / "link")
            except OSError:
                pass
            ex = Executor([str(base)], approve=lambda d: True)
            out = ex.run({"tool": "code_search", "args": {
                "pattern": "MARKER", "glob": "../outside/*.py"}})
            self.assertIn("ERROR", out)
            out = ex.run({"tool": "code_search", "args": {
                "pattern": "MARKER", "glob": "*.py"}})
            self.assertIn("MARKER_INSIDE", out)
            self.assertNotIn("MARKER_OUTSIDE", out)

    def test_local_catalog_has_qwen3_30gb_models(self):
        models = {e["model"] for e in mp.LOCAL_CATALOG}
        self.assertIn("qwen3:30b-a3b", models)
        self.assertIn("qwen3:32b", models)
        for e in mp.LOCAL_CATALOG:
            self.assertEqual(e["path"], "local")


if __name__ == "__main__":
    unittest.main()
