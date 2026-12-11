import json, tempfile, unittest
from pathlib import Path
from nexus_os.security import redact
from nexus_os.tenants import TenantStore

class LoginMediaAudit(unittest.TestCase):
    def test_database_url_password_redacted(self):
        s = redact("db postgresql://user:s3cr3tpass@host/db?sslmode=require end")
        self.assertNotIn("s3cr3tpass", s); self.assertIn("[REDACTED]@host", s)
        s2 = redact("https://user:p4ssw0rd@example.com/x")
        self.assertNotIn("p4ssw0rd", s2)
    def test_session_hashed_logout_and_isolation(self):
        with tempfile.TemporaryDirectory() as d:
            store = TenantStore(Path(d))
            a = store.register("alice_1", "password123")
            store.register("bob_22", "password456")
            tok = store.login("alice_1", "password123", ip="1.2.3.4")
            reg = (Path(d)/"users"/"_registry.json").read_text()
            self.assertNotIn(tok, reg); self.assertNotIn("password123", reg)
            self.assertEqual(store.authenticate(tok).user_id, a.user_id)
            store.logout(tok)
            self.assertIsNone(store.authenticate(tok))
    def test_media_channel_modules_present(self):
        root = Path(__file__).resolve().parent.parent / "nexus_os"
        for name in ("images.py","video.py","mood_clips.py","social.py",
                     "scenarios.py","watchdog.py","pgstore.py","vault.py"):
            self.assertTrue((root/name).exists(), name)
        social = (root/"social.py").read_text()
        self.assertIn("tiktok", social.lower()); self.assertIn("instagram", social.lower())

if __name__ == "__main__":
    unittest.main()


class ScryptAuthTest(unittest.TestCase):
    def test_scrypt_record_and_legacy_upgrade_and_session_hash(self):
        import hashlib as _h, json as _j
        from nexus_os.tenants import TenantStore, _token_hash
        with tempfile.TemporaryDirectory() as d:
            store = TenantStore(Path(d))
            store.register("scryptuser", "password123")
            reg_path = Path(d) / "users" / "_registry.json"
            reg = _j.loads(reg_path.read_text())
            rec = next(iter(reg["users"].values()))
            self.assertTrue(rec["pw"].startswith("scrypt$32768$8$1$"), rec["pw"])
            self.assertNotIn("password123", reg_path.read_text())
            # Downgrade record to legacy PBKDF2: login still works and
            # the record is transparently rehashed to scrypt.
            salt = bytes.fromhex(rec["salt"])
            rec["pw"] = _h.pbkdf2_hmac(
                "sha256", b"password123", salt, 200_000).hex()
            reg_path.write_text(_j.dumps(reg))
            token = store.login("scryptuser", "password123")
            reg2 = _j.loads(reg_path.read_text())
            rec2 = next(iter(reg2["users"].values()))
            self.assertTrue(rec2["pw"].startswith("scrypt$"))
            # Session token stored only as its SHA-256 hash.
            self.assertIn(_token_hash(token), reg2["sessions"])
            self.assertNotIn(token, reg_path.read_text())
            with self.assertRaises(ValueError):
                store.login("scryptuser", "wrong-password")
