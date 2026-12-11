import pathlib
import unittest

from nexus_os import model_paths as mp

ROOT = pathlib.Path(__file__).resolve().parent.parent


class Profile16GB(unittest.TestCase):
    def test_catalog_14b_profile(self):
        entries = [e for e in mp.LOCAL_CATALOG if e["model"] == "qwen3:14b"]
        self.assertEqual({e["provider"] for e in entries},
                         {"ollama", "llamacpp"})
        for e in entries:
            self.assertEqual(e["path"], "local")
            self.assertEqual(e["profile"], "16gb")
            self.assertEqual(e["ram_gb"], 16)
            self.assertEqual(e["quant"], "Q4_K_M")
            self.assertEqual(e["context_length"], 8192)
            self.assertEqual(e["max_loaded_models"], 1)
            self.assertEqual(e["num_parallel"], 1)

    def test_startup_scripts_single_model_16gb(self):
        startup = (ROOT / "local-engine/startup.sh").read_text()
        self.assertIn('MODELS=("qwen3:14b")', startup)
        self.assertIn("OLLAMA_MAX_LOADED_MODELS=1", startup)
        self.assertIn("OLLAMA_NUM_PARALLEL=1", startup)
        self.assertIn("8192", startup)
        serve = (ROOT / "local-engine/ollama_serve.sh").read_text()
        self.assertIn("qwen3:14b", serve)
        self.assertIn("OLLAMA_MAX_LOADED_MODELS=1", serve)


if __name__ == "__main__":
    unittest.main()
