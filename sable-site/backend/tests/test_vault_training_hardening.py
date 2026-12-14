"""Attack/boundary tests for vault.py + training.py (2026-12-14 batch).

Complements test_vault_security.py / test_training_pipeline.py with the
gaps found by audit: token malleability, binding-field validation,
wrapped-DEK swap, crypto-shredding race, rotation atomicity, secret-file
handling, scrubber leaks (JSON/compound names/Basic/truncated PEM/Arabic
labels/provider keys), dataset symlink escape, grouped-split source
leakage, advisor input validation (still NO artificial cap), distillation
name-boundary/license checks, Modelfile injection, crafted router files.
All keys/secrets here are fake fixtures. No real keys, no allow bypass.
Run: python3 -m unittest tests.test_vault_training_hardening -v (backend/)
"""
import base64, json, os, stat, sys, tempfile, threading, unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("OLLAMA_HOST", "http://127.0.0.1:9")
os.environ.pop("SABLE_SECRET", None)
os.environ.pop("SABLE_REQUIRE_AUTH", None)

from modules import db, training as T, vault  # noqa: E402

FAKE = "FAKEVALUE-do-not-use-1234567890"
MARKER = "HARDENING-MARKER-محادثة-خاصة-7"


def varied(tag, n=40):
    return " ".join(f"{tag} كلمة{i} شرح{i} هندسة{i} برمجة{i} تصميم{i}."
                    for i in range(n))


class VaultHardeningTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        vault.init_secret(cls.tmp)
        db.init(cls.tmp)

    def setUp(self):
        vault.init_secret(self.tmp)  # known master + empty DEK cache

    # ---------------------------------------------------------- tokens
    def test_token_malleability_rejected(self):
        tok = vault.encrypt("mal-user", "memory", MARKER, "content")
        variants = [tok + "!!!", tok + "==", tok + "=", tok[:20] + " " + tok[20:],
                    tok + "\n", "sable2." + tok, tok.upper().replace("SABLE2", "sable2"),
                    "SABLE2." + tok[len("sable2."):], tok[:-1]]
        for bad in variants:
            with self.assertRaises(vault.VaultError, msg=bad[:30]):
                vault.decrypt_strict("mal-user", "memory", bad, "content")
            self.assertEqual(vault.decrypt("mal-user", "memory", bad, "content"), "")
        self.assertEqual(vault.decrypt_strict("mal-user", "memory", tok, "content"),
                         MARKER)

    def test_is_sealed_structural_not_prefix(self):
        tok = vault.encrypt("seal-user", "memory", MARKER, "content")
        self.assertTrue(vault.is_sealed(tok))
        for fake in ("sable2.hello", "sable2.", "sable2." + "A" * 20,
                     "sable2." + tok[7:] + "!!", "", None, 123, b"sable2.x"):
            self.assertFalse(vault.is_sealed(fake), repr(fake))

    def test_binding_validation(self):
        for user, purpose, ctx in (("", "memory", ""), ("  ", "memory", ""),
                                   (None, "memory", ""), ("u", "", ""),
                                   ("u", None, ""), ("a\x00b", "memory", ""),
                                   ("u", "mem\x00ory", ""), ("u", "memory", "x\x00y")):
            with self.assertRaises(vault.VaultError, msg=(user, purpose, ctx)):
                vault.encrypt(user, purpose, MARKER, ctx)
        # compat wrapper never raises, never returns plaintext
        self.assertEqual(vault.decrypt("", "memory", "sable2.whatever"), "")

    def test_non_str_token_and_legacy_refused(self):
        for bad in (123, b"sable2.abc", ["sable2.x"], {"t": 1}):
            with self.assertRaises(vault.VaultError):
                vault.decrypt_strict("type-user", "memory", bad, "content")
            self.assertEqual(vault.decrypt("type-user", "memory", bad, "content"), "")
        legacy_like = base64.b64encode(b"\x00" * 48).decode()  # v1 shape, no prefix
        with self.assertRaises(vault.VaultError):
            vault.decrypt_strict("type-user", "provider-key", legacy_like, "openai")

    def test_unicode_large_and_separation(self):
        big = ("محادثة سرية 🔐 " * 2000) + MARKER
        tok = vault.encrypt("big-user", "memory", big, "content")
        self.assertNotIn(MARKER, tok)
        self.assertEqual(vault.decrypt_strict("big-user", "memory", tok, "content"), big)
        a = vault.encrypt("sep-a", "provider-key", FAKE, "openai")
        b = vault.encrypt("sep-b", "provider-key", FAKE, "openai")
        c = vault.encrypt("sep-a", "memory", FAKE, "openai")
        self.assertEqual(len({a, b, c}), 3)
        with self.assertRaises(vault.VaultError):  # API key of a != memory of a
            vault.decrypt_strict("sep-a", "memory", a, "openai")
        with self.assertRaises(vault.VaultError):  # provider context binding
            vault.decrypt_strict("sep-a", "provider-key", a, "groq")

    def test_hkdf_bounds_and_approval_key_separation(self):
        for bad_len in (0, -1, 8161, "32"):
            with self.assertRaises(ValueError):
                vault.hkdf(b"k" * 32, length=bad_len)
        self.assertEqual(len(vault.hkdf(b"k" * 32, length=8160)), 8160)
        ak = vault.approval_key()
        self.assertEqual(len(ak), 32)
        self.assertNotEqual(ak, vault._kek("sep-a"))
        self.assertNotEqual(ak, vault._purpose_key("sep-a", "memory"))
        self.assertEqual(ak, vault.approval_key())  # deterministic per master

    # ------------------------------------------------------------- DEKs
    def test_wrapped_dek_swap_and_tamper_blocked(self):
        tok_a = vault.encrypt("swap-a", "memory", MARKER, "content")
        vault.encrypt("swap-b", "memory", "other", "content")
        row_a = db.query_one("SELECT wrapped_dek FROM user_keys WHERE user_id='swap-a'")
        row_b = db.query_one("SELECT wrapped_dek FROM user_keys WHERE user_id='swap-b'")
        try:
            # attacker with DB write copies B's wrapped DEK over A's
            db.execute("UPDATE user_keys SET wrapped_dek=? WHERE user_id='swap-a'",
                       (row_b["wrapped_dek"],))
            vault.init_secret(self.tmp)  # drop cache, force unwrap
            with self.assertRaises(vault.VaultError):
                vault.decrypt_strict("swap-a", "memory", tok_a, "content")
            # tampered wrapped DEK (valid shape, flipped byte)
            raw = bytearray(base64.urlsafe_b64decode(
                row_a["wrapped_dek"][7:] + "=" * (-len(row_a["wrapped_dek"][7:]) % 4)))
            raw[-1] ^= 1
            bad = "sable2." + base64.urlsafe_b64encode(bytes(raw)).decode().rstrip("=")
            db.execute("UPDATE user_keys SET wrapped_dek=? WHERE user_id='swap-a'", (bad,))
            vault.init_secret(self.tmp)
            with self.assertRaises(vault.VaultError):
                vault.decrypt_strict("swap-a", "memory", tok_a, "content")
        finally:
            db.execute("UPDATE user_keys SET wrapped_dek=? WHERE user_id='swap-a'",
                       (row_a["wrapped_dek"],))
            vault.init_secret(self.tmp)
        self.assertEqual(vault.decrypt_strict("swap-a", "memory", tok_a, "content"),
                         MARKER)

    def test_shred_idempotent_isolated_and_new_dek(self):
        tok = vault.encrypt("shred-me", "memory", MARKER, "content")
        keep = vault.encrypt("shred-keep", "memory", MARKER, "content")
        wrapped_before = db.query_one(
            "SELECT wrapped_dek FROM user_keys WHERE user_id='shred-me'")["wrapped_dek"]
        self.assertTrue(vault.shred_user("shred-me"))
        self.assertFalse(vault.shred_user("shred-me"))       # idempotent
        self.assertFalse(vault.shred_user("never-existed"))  # unknown user
        with self.assertRaises(vault.VaultError):            # old data dead
            vault.decrypt_strict("shred-me", "memory", tok, "content")
        self.assertEqual(  # other user untouched
            vault.decrypt_strict("shred-keep", "memory", keep, "content"), MARKER)
        new_tok = vault.encrypt("shred-me", "memory", "fresh start", "content")
        self.assertEqual(vault.decrypt_strict("shred-me", "memory", new_tok, "content"),
                         "fresh start")
        wrapped_after = db.query_one(
            "SELECT wrapped_dek FROM user_keys WHERE user_id='shred-me'")["wrapped_dek"]
        self.assertNotEqual(wrapped_before, wrapped_after)   # genuinely new DEK
        with self.assertRaises(vault.VaultError):            # old stays dead
            vault.decrypt_strict("shred-me", "memory", tok, "content")

    def test_shred_race_cannot_recache_dek(self):
        tok = vault.encrypt("race-user", "memory", MARKER, "content")
        vault.init_secret(self.tmp)  # cache empty: decrypt must unwrap
        real = db.execute_count
        entered, release = threading.Event(), threading.Event()

        def paused_delete(sql, params=()):
            entered.set()
            release.wait(5)
            return real(sql, params)

        db.execute_count = paused_delete
        outcome = {}
        shred_t = threading.Thread(
            target=lambda: outcome.__setitem__("shred", vault.shred_user("race-user")))
        try:
            shred_t.start()
            self.assertTrue(entered.wait(5), "shred never reached delete")

            def try_decrypt():
                try:
                    outcome["plain"] = vault.decrypt_strict(
                        "race-user", "memory", tok, "content")
                except vault.VaultError:
                    outcome["plain"] = None
            dec_t = threading.Thread(target=try_decrypt)
            dec_t.start()
            dec_t.join(0.5)  # pre-fix it completes+re-caches; post-fix it waits
            release.set()
            shred_t.join(5); dec_t.join(5)
        finally:
            release.set()
            db.execute_count = real
        self.assertTrue(outcome.get("shred"))
        self.assertIsNone(outcome.get("plain"),
                          "decrypt racing shred must not resurrect the DEK")
        with self.assertRaises(vault.VaultError):
            vault.decrypt_strict("race-user", "memory", tok, "content")

    def test_concurrent_first_use_single_dek(self):
        results, errors = {}, []

        def worker(i):
            try:
                t = vault.encrypt("conc-user", "memory", f"{MARKER}-{i}", "content")
                results[i] = vault.decrypt_strict("conc-user", "memory", t, "content")
            except Exception as e:  # noqa: BLE001 - collected and asserted
                errors.append(e)
        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for t in threads: t.start()
        for t in threads: t.join(10)
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 8)
        rows = db.query("SELECT * FROM user_keys WHERE user_id='conc-user'")
        self.assertEqual(len(rows), 1)

    def test_rotate_atomicity_and_short_secret(self):
        tok = vault.encrypt("rot-user", "memory", MARKER, "content")
        before = {r["user_id"]: r["wrapped_dek"]
                  for r in db.query("SELECT user_id,wrapped_dek FROM user_keys")}
        with self.assertRaises(ValueError):
            vault.rotate_master(b"too-short")
        # corrupt one wrapped DEK: rotation must fail before changing any row
        db.execute("INSERT OR REPLACE INTO user_keys(user_id,wrapped_dek,created_at)"
                   " VALUES('rot-broken','sable2.invalidinvalidinvalid',?)", (db.now(),))
        try:
            with self.assertRaises(vault.VaultError):
                vault.rotate_master(os.urandom(32))
        finally:
            db.execute("DELETE FROM user_keys WHERE user_id='rot-broken'")
        after = {r["user_id"]: r["wrapped_dek"]
                 for r in db.query("SELECT user_id,wrapped_dek FROM user_keys")}
        self.assertEqual(before, after)
        self.assertEqual(vault.decrypt_strict("rot-user", "memory", tok, "content"),
                         MARKER)

    # ------------------------------------------------------- master secret
    def test_init_secret_boundaries(self):
        # secret file mode 0600
        mode = stat.S_IMODE((self.tmp / ".sable_secret").stat().st_mode)
        self.assertEqual(mode, 0o600)
        # corrupt / weak secret files fail loudly, never silently rotate
        for content in ("not-hex!!", "abcd"):  # garbage, <32 bytes
            d = Path(tempfile.mkdtemp())
            (d / ".sable_secret").write_text(content)
            with self.assertRaises(ValueError, msg=content):
                vault.init_secret(d)
        # short env secret rejected
        os.environ["SABLE_SECRET"] = "short"
        try:
            with self.assertRaises(ValueError):
                vault.init_secret(Path(tempfile.mkdtemp()))
        finally:
            os.environ.pop("SABLE_SECRET", None)
            vault.init_secret(self.tmp)
        # env secret wins and is a different master than the file one
        os.environ["SABLE_SECRET"] = "fake-env-secret-for-tests-only-0123456789"
        try:
            vault.init_secret(Path(tempfile.mkdtemp()))
            env_tok = vault.encrypt("env-user", "memory", MARKER, "content")
            self.assertEqual(
                vault.decrypt_strict("env-user", "memory", env_tok, "content"), MARKER)
        finally:
            os.environ.pop("SABLE_SECRET", None)
            vault.init_secret(self.tmp)
        with self.assertRaises(vault.VaultError):  # file master cannot read it
            vault.decrypt_strict("env-user", "memory", env_tok, "content")


class TrainingHardeningTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        vault.init_secret(cls.tmp / "data")
        db.init(cls.tmp / "data")

    # ------------------------------------------------------------ scrubber
    def test_scrub_leak_shapes(self):
        cases = [
            ('{"api_key": "hunter2secretvalue"}', "hunter2"),
            ("AWS_SECRET_ACCESS_KEY=wJalrXUtnFEMIK7MDENG", "wJalrX"),
            ("DATABASE_PASSWORD=correcthorsebatterystaple", "correcthorse"),
            ("export MY_API_KEY=plainvalue123456", "plainvalue"),
            ('password: "correct horse battery staple"', "horse battery"),
            ("Authorization: Basic dXNlcjpwYXNzd29yZA==", "dXNlcj"),
            ("Authorization: Token abcdefghijklmnop", "abcdefghij"),
            ("-----BEGIN RSA PRIVATE KEY-----\nMIIEsecretbody\n(no end)", "MIIEsecret"),
            ("كلمة السر: mysecretvalue99", "mysecretvalue"),
            ("المفتاح السري = anothersecret99", "anothersecret"),
            ("key gsk_abcdefghijklmnopqrstuvwxyz0123", "gsk_abc"),
            ("key glpat-abcdefghijklmnopqrstuvwxyz", "glpat-abc"),
            ("key npm_abcdefghijklmnopqrstuvwxyz0123456789", "npm_abc"),
        ]
        for text, leaked in cases:
            clean, counts = T.scrub_secrets(text)
            self.assertNotIn(leaked, clean, text)
            self.assertGreaterEqual(sum(counts.values()), 1, text)

    def test_scrub_no_false_positives_on_code_words(self):
        text = ("tokenizer = load()  # secretary: notes\n"
                "max_tokens=4096 and basic programming concepts explained\n"
                "the secret ingredient is patience and practice every day")
        clean, _ = T.scrub_secrets(text)
        for kept in ("tokenizer", "max_tokens=4096", "basic programming",
                     "secret ingredient"):
            self.assertIn(kept, clean)

    def test_secret_file_names(self):
        for name in (".env", ".env.local", ".envrc", "id_ecdsa", "id_rsa.pub",
                     ".npmrc", ".pypirc", ".netrc", "auth.json", "prod.tfstate",
                     "kubeconfig", "app.keystore", "release.jks", "my-secret.txt",
                     "credentials.json", "server.pem"):
            self.assertTrue(T.SECRET_FILE.search(name), name)
        for name in ("tokenizer.py", "notes.md", "main.py", "auth.py", "keyboard.md"):
            self.assertFalse(T.SECRET_FILE.search(name), name)

    # ------------------------------------------------------------- dataset
    def test_dataset_symlink_escape_and_secret_files(self):
        ws = self.tmp / "ws-link"; ws.mkdir(exist_ok=True)
        outside = self.tmp / "outside"; outside.mkdir(exist_ok=True)
        (outside / "notes.md").write_text("OUTSIDEMARKER " + varied("خارجي"),
                                          encoding="utf-8")
        link = ws / "link.md"
        if not link.exists():
            link.symlink_to(outside / "notes.md")
        (ws / ".envrc").write_text("export X=shouldneverappear123\n")
        (ws / "id_ecdsa").write_text("shouldneverappear123\n")
        (ws / "auth.json").write_text('{"token": "shouldneverappear123"}\n')
        (ws / "real.md").write_text(
            "REALMARKER " + varied("داخلي") +
            '\n{"api_key": "shouldneverappear123"}\n', encoding="utf-8")
        r = T.build_dataset("hardening", ws)
        blob = "".join((ws / "training" / f).read_text(encoding="utf-8")
                       for f in ("train.jsonl", "val.jsonl", "heldout.jsonl"))
        self.assertNotIn("OUTSIDEMARKER", blob)
        self.assertNotIn("shouldneverappear123", blob)
        self.assertIn("REALMARKER", blob)
        self.assertGreaterEqual(
            r["manifest"]["dropped"].get("outside_workspace_symlink", 0), 1)
        for skipped in (".envrc", "id_ecdsa", "auth.json"):
            self.assertIn(skipped, r["manifest"]["skipped_secret_files"])

    def test_dataset_grouped_split_no_source_overlap(self):
        for seed in ("s1", "s2", "s3", "s7", "s11"):
            ws = self.tmp / f"ws-split-{seed}"; ws.mkdir(exist_ok=True)
            for i in range(6):
                (ws / f"doc{i}.md").write_text(
                    "\n\n".join(varied(f"م{i}ق{j}", 25) for j in range(4)),
                    encoding="utf-8")
            r = T.build_dataset("hardening", ws, seed=seed)
            self.assertEqual(r["manifest"]["split_method"], "grouped-by-source-file")
            splits = {}
            for name in ("train", "val", "heldout"):
                rows = [json.loads(l) for l in
                        (ws / "training" / f"{name}.jsonl").read_text(
                            encoding="utf-8").splitlines() if l.strip()]
                splits[name] = {x["source"] for x in rows}
            self.assertFalse(splits["train"] & splits["heldout"], seed)
            self.assertFalse(splits["train"] & splits["val"], seed)
            self.assertFalse(splits["val"] & splits["heldout"], seed)
            self.assertGreater(r["counts"]["heldout"], 0, seed)
            self.assertGreater(r["counts"]["val"], 0, seed)
            self.assertEqual(r["manifest"]["leakage_train_vs_heldout"]
                             ["exact_overlap"], 0)

    def test_dataset_input_validation(self):
        with self.assertRaises(ValueError):
            T.build_dataset("hardening", self.tmp / "does-not-exist")
        ws = self.tmp / "ws-valid"; ws.mkdir(exist_ok=True)
        with self.assertRaises(ValueError):
            T.build_dataset("hardening", ws, limit=0)

    # ------------------------------------------------------------- advisor
    def test_advisor_rejects_impossible_inputs(self):
        bad_calls = [
            dict(examples=-5), dict(tokens=-1), dict(params_b=-70),
            dict(params_b=0), dict(params_b=float("nan")),
            dict(params_b=float("inf")), dict(epochs=0), dict(epochs=-3),
            dict(method="banana"), dict(seq_len=0), dict(batch=0),
            dict(batch=-2), dict(vram_gb=-15), dict(price_per_hour=-1),
            dict(budget=-10), dict(avg_tokens_per_example=0),
            dict(examples="many"),
        ]
        for kwargs in bad_calls:
            with self.assertRaises(ValueError, msg=str(kwargs)):
                T.advise_training(**kwargs)

    def test_advisor_unknown_gpu_warns_not_silent(self):
        adv = T.advise_training(examples=1000, gpu="rtx9999", goal="whatever")
        self.assertEqual(adv["inputs"]["gpu"], "t4")
        self.assertTrue(any("rtx9999" in w for w in adv["warnings"]))
        self.assertIn("rtx9999", T.advisor_reply(adv))

    def test_advisor_still_no_artificial_cap(self):
        adv = T.advise_training(examples=100000, params_b=1000, epochs=100,
                                method="full", gpu="t4", price_per_hour=2,
                                budget=1)
        choice = adv["your_choice"]
        self.assertTrue(choice["allowed"])          # never blocked
        self.assertFalse(choice["fits_gpu"])        # physical warning only
        self.assertTrue(choice["warnings"])
        self.assertGreater(choice["vram_gb_estimate"], 0)
        self.assertGreater(choice["time_hours_range"][0], 0)
        self.assertLessEqual(choice["cost_range"][0], choice["cost_range"][1])

    # --------------------------------------------------------- distillation
    def test_distillation_boundaries(self):
        base = {"teacher_license": "Apache-2.0", "source_dataset": "my docs",
                "source_license": "user-owned", "generated_at": "2026-12-14",
                "method": "sft"}
        self.assertEqual(T.validate_distillation("Claude")["verdict"], "rejected")
        self.assertEqual(T.validate_distillation(None)["verdict"], "rejected")
        v = T.validate_distillation({**base, "teacher": "fakeqwen-clone"})
        self.assertEqual(v["verdict"], "needs_review")
        v = T.validate_distillation({**base, "teacher": "Qwen/Qwen2.5-32B",
                                     "teacher_license": "proprietary"})
        self.assertEqual(v["verdict"], "needs_review")
        v = T.validate_distillation({**base, "teacher": "meta-llama/Llama-3.1-8B"})
        self.assertTrue(v["allowed"])
        v = T.validate_distillation({**base, "teacher": "qwen-distilled-from-claude"})
        self.assertEqual(v["verdict"], "rejected")  # forbidden beats open name

    # ------------------------------------------------------------ evaluation
    def test_eval_boundaries(self):
        with self.assertRaises(ValueError):
            T.classification_metrics(["a", "b", "c"], ["a"])
        self.assertEqual(T.evaluate_heldout("nope")["n"], 0)
        self.assertEqual(T.evaluate_heldout([{"prediction": "x"}, "bad"])["n"], 0)
        leak = T.leakage_check([{"output": 12345}], [{"output": 12345}])
        self.assertEqual(leak["exact_overlap"], 1)
        self.assertFalse(leak["clean"])

    # ---------------------------------------------------------------- export
    def test_export_injection_and_validation(self):
        with self.assertRaises(ValueError):
            T.export_plan(3, "Q4_K_M", "x\nFROM /etc/passwd")
        with self.assertRaises(ValueError):
            T.export_plan(3, "Q9_XX")
        with self.assertRaises(ValueError):
            T.export_plan(-3, "Q4_K_M")
        with self.assertRaises(ValueError):
            T.ollama_modelfile("ok-name", "./a.gguf\nFROM /etc/passwd")
        plan = T.export_plan(3, "q4_k_m")  # quant normalised
        self.assertEqual(plan["quant"], "Q4_K_M")
        mf = T.ollama_modelfile(system='hi """ FROM /etc/passwd')
        self.assertEqual(mf.count("\nFROM "), 1)

    # ---------------------------------------------------------------- router
    def test_router_crafted_model_file_bounds(self):
        good = T.TinyRouter(["a", "b"], 16).to_dict()
        self.assertEqual(T.TinyRouter.from_dict(good).labels, ["a", "b"])
        bad = [dict(good, dim=10 ** 7), dict(good, dim=0), dict(good, dim="16"),
               dict(good, labels=[]), dict(good, labels=["a"] * 300),
               dict(good, bias=[0.0]), dict(good, bias=[0.0, float("nan")]),
               dict(good, weights={"0": {"99": 1.0}}),
               dict(good, weights={"9": {"0": 1.0}}),
               dict(good, weights={"0": {"0": float("inf")}}),
               "not-a-dict", None]
        for d in bad:
            with self.assertRaises(ValueError, msg=str(d)[:60]):
                T.TinyRouter.from_dict(d)
        ws = self.tmp / "ws-router"; (ws / "training").mkdir(parents=True,
                                                            exist_ok=True)
        (ws / "training" / "router_model.json").write_text(
            json.dumps(dict(good, dim=10 ** 7)))
        self.assertIsNone(T.load_router(ws))  # crafted file -> no model, no OOM

    def test_router_fit_boundaries(self):
        with self.assertRaises(ValueError):
            T.TinyRouter().fit([{"text": "x", "label": "planner"}], epochs=0)
        with self.assertRaises(ValueError):
            T.TinyRouter().fit([{"text": "x", "label": "unknown-label"}])
        with self.assertRaises(ValueError):
            T.train_tiny_router(extra_rows="not-a-list", epochs=1)


if __name__ == "__main__":
    unittest.main()
