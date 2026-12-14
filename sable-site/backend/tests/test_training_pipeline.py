"""Training pipeline: scrubbing, consent dataset + held-out split, lawful
distillation guard, budget advisor (no artificial cap), tiny real model,
GGUF/Ollama export plan, /train slash + API wiring (unit level)."""
import json, tempfile, unittest
from pathlib import Path
from modules import training as T, db, security

class TrainingPipelineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        security.init_secret(cls.tmp / "data"); db.init(cls.tmp / "data")

    def test_scrub_secrets(self):
        text = ("key sk-abcdefghijklmnopqrstuvwxyz0123456789 and "
                "api_key = hunter2secretvalue and Bearer abcdefghijklmnop "
                "ghp_abcdefghijklmnopqrstuvwxyz0123456789 "
                "https://user:p4ssw0rd@example.com/x mail me a@b.com")
        clean, counts = T.scrub_secrets(text, redact_pii=True)
        for leaked in ("sk-abc", "hunter2", "ghp_", "p4ssw0rd", "a@b.com"):
            self.assertNotIn(leaked, clean)
        self.assertGreaterEqual(sum(counts.values()), 5)
        # ISO dates are not phone numbers and must survive PII redaction.
        clean2, counts2 = T.scrub_secrets(
            "on 2026-12-14 call +964 770 123 4567 or 07701234567",
            redact_pii=True)
        self.assertIn("2026-12-14", clean2)
        self.assertNotIn("770 123", clean2)
        self.assertEqual(counts2.get("phone"), 2)

    def test_dataset_consent_scrub_split_leakage(self):
        ws = self.tmp / "ws"; ws.mkdir(exist_ok=True)
        for i in range(12):
            (ws / f"doc{i}.md").write_text(
                f"# موضوع {i}\n\n" + " ".join(
                    f"جملة فريدة رقم {i} عن البرمجة والهندسة والتصميم الجيد {j}."
                    for j in range(12)) +
                "\napi_key = shouldneverappear123\n", encoding="utf-8")
        (ws / ".env").write_text("SECRET=shouldneverappear123\n")
        (ws / "junk.md").write_text("نفس الكلام يتكرر دائما. " * 60, encoding="utf-8")
        r = T.build_dataset("tester", ws)
        self.assertGreater(r["examples"], 0)
        self.assertIn(".env", r["manifest"]["skipped_secret_files"])
        self.assertGreater(r["manifest"]["secrets_scrubbed"].get("assigned_secret", 0), 0)
        self.assertEqual(r["manifest"]["leakage_train_vs_heldout"]["exact_overlap"], 0)
        self.assertGreater(r["counts"]["heldout"], 0)
        blob = (ws / "training" / "train.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("shouldneverappear123", blob)
        self.assertTrue((ws / "training" / "manifest.json").is_file())
        self.assertEqual(len(r["manifest"]["dataset_sha256"]), 64)
        self.assertIn("output_chars_median", r["manifest"]["quality"])
        self.assertGreater(r["manifest"]["quality"]["arabic_char_ratio"], 0.5)
        self.assertIn("SFTTrainer", (ws / "training" / "train_sft.py").read_text())
        self.assertIn("FROM", (ws / "training" / "Modelfile").read_text())

    def test_distillation_guard(self):
        base = {"teacher_license": "Apache-2.0", "source_dataset": "my docs",
                "source_license": "user-owned", "generated_at": "2026-12-14",
                "method": "sft"}
        for bad in ("Claude 4", "groq/llama-3.3-70b", "Gemini 2.5", "GPT-5"):
            v = T.validate_distillation({**base, "teacher": bad})
            self.assertFalse(v["allowed"], bad)
        v = T.validate_distillation({**base, "teacher": "Qwen/Qwen2.5-32B-Instruct"})
        self.assertTrue(v["allowed"])
        v = T.validate_distillation({"teacher": "Qwen/Qwen2.5-32B-Instruct"})
        self.assertEqual(v["verdict"], "incomplete_provenance")
        v = T.validate_distillation({**base, "teacher": "MysteryModel-9000"})
        self.assertEqual(v["verdict"], "needs_review")

    def test_advisor_no_artificial_cap(self):
        adv = T.advise_training(examples=1000, gpu="t4", price_per_hour=0.5)
        self.assertEqual(adv["recommendation"]["params_b"], 3.0)
        self.assertEqual(len(adv["options"]), 3)
        self.assertIsNotNone(adv["options"][1]["cost_range"])
        # User chooses something huge: allowed, warned physically, never blocked.
        big = T.advise_training(examples=5000, params_b=70, epochs=10,
                                method="full", gpu="t4", price_per_hour=0.5,
                                budget=10)
        self.assertTrue(big["your_choice"]["allowed"])
        self.assertFalse(big["your_choice"]["fits_gpu"])
        self.assertTrue(big["your_choice"]["warnings"])
        self.assertIn("بلا حدود مصطنعة", big["policy"])
        small = T.advise_training(examples=100, gpu="t4")
        self.assertEqual(small["recommendation"]["params_b"], 1.5)

    def test_tiny_router_real_training(self):
        r = T.train_tiny_router()["report"]
        self.assertEqual(r["train_n"], 312); self.assertEqual(r["heldout_n"], 160)
        self.assertIn("github-tools", r["labels"])
        self.assertLess(r["history"][-1]["loss"], r["history"][0]["loss"])
        self.assertGreater(r["heldout"]["accuracy"],
                           r["heldout"]["majority_baseline_accuracy"] * 2)
        self.assertGreater(r["heldout"]["accuracy"], 0.5)
        ba = r["before_after"]
        self.assertLess(ba["untrained_heldout_accuracy"], 0.2)
        self.assertGreater(ba["gain_over_majority"], 0.3)
        lo, hi = r["heldout"]["accuracy_ci95"]
        self.assertLessEqual(lo, r["heldout"]["accuracy"])
        self.assertLessEqual(r["heldout"]["accuracy"], hi)
        model = T.train_tiny_router(epochs=30)["model"]
        self.assertEqual(model.predict("درّب نموذج على بياناتي وقيّمه")["label"],
                         "training")
        restored = T.TinyRouter.from_dict(json.loads(json.dumps(model.to_dict())))
        self.assertEqual(restored.predict("fix the python bug")["label"],
                         model.predict("fix the python bug")["label"])

    def test_eval_and_export(self):
        ev = T.evaluate_heldout([{"prediction": "الجواب هو ٤٢ تماما",
                                  "reference": "الجواب هو ٤٢"},
                                 {"prediction": "wrong", "reference": "right"}])
        self.assertEqual(ev["n"], 2); self.assertGreater(ev["token_f1"], 0.3)
        self.assertEqual(len(ev["token_f1_ci95"]), 2)
        self.assertLessEqual(ev["token_f1_ci95"][0], ev["token_f1_ci95"][1])
        # Embedded Colab script must stay valid Python and version-guarded.
        compile(T.COLAB_SCRIPT, "train_sft_lora.py", "exec")
        self.assertIn("assistant_only_loss", T.COLAB_SCRIPT)
        self.assertIn("resume_from_checkpoint", T.COLAB_SCRIPT)
        plan = T.export_plan(3.0, "Q4_K_M")
        self.assertAlmostEqual(plan["gguf_gb_estimate"], 1.8)
        self.assertTrue(any("llama-quantize" in s for s in plan["steps"]))
        self.assertTrue(any("ollama create" in s for s in plan["steps"]))
        fake = self.tmp / "x.gguf"; fake.write_bytes(b"GGUF" + (3).to_bytes(4, "little"))
        self.assertTrue(T.validate_gguf(fake)["ok"])

    def test_train_slash_commands(self):
        from modules import chat
        ws = self.tmp / "ws2"; ws.mkdir(exist_ok=True)
        r = chat.chat("tester", ws, {"message": "/train advise examples=1000 gpu=t4 price=0.5"})
        self.assertIn("بلا حدود مصطنعة", r["reply"])
        self.assertEqual(r["training_advice"]["recommendation"]["params_b"], 3.0)
        r = chat.chat("tester", ws, {"message": "/train dataset"})
        self.assertIn("موافقتك", r["reply"])  # consent gate, nothing built
        r = chat.chat("tester", ws, {"message": "/train distill Claude"})
        self.assertIn("rejected", r["reply"])
        r = chat.chat("tester", ws, {"message": "/help"})
        self.assertIn("/train", r["reply"])

if __name__ == "__main__":
    unittest.main()
