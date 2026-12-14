"""Attack tests for per-user envelope encryption + device execution policy.

Threats covered: DB leak (no plaintext/key in raw DB or table dump),
cross-user ciphertext copy, purpose/context swap, ciphertext/tag/nonce
tampering, wrong master secret, legacy v1/plaintext migration, crypto-
shredding, master rotation, blocked device commands, result replay,
terminal escapes, secret redaction. All keys here are fake fixtures.
Run: python3 -m unittest tests.test_vault_security -v (from backend/)
"""
import base64, hashlib, hmac, json, os, secrets, sqlite3, sys, tempfile, unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("OLLAMA_HOST", "http://127.0.0.1:9")
os.environ.pop("SABLE_SECRET", None)
os.environ.pop("SABLE_REQUIRE_AUTH", None)

from modules import android, connectors, db, memory, providers, project, runtime, security, vault  # noqa: E402
from modules.terminal import run as term_run, TerminalError  # noqa: E402

FAKE_KEY = "sk-test-FAKEKEY-do-not-use-1234567890"
MARKER = "SECRET-CHAT-MARKER-محادثة-سرية-42"


def dump_all_tables():
    conn = sqlite3.connect(str(db._db_path))
    out = []
    for (name,) in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"):
        for row in conn.execute(f"SELECT * FROM {name}"):
            out.append(repr(row))
    conn.close()
    return "\n".join(out)


class VaultSecurityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        security.init_secret(cls.tmp)
        db.init(cls.tmp)
        cls.ws = cls.tmp / "ws"
        cls.ws.mkdir()

    def test_crypto_vectors(self):
        # RFC 8439 ChaCha20 block-function test vector
        block = vault._chacha20_block(bytes(range(32)),
                                      bytes.fromhex("000000090000004a00000000"), 1)
        self.assertEqual(
            block.hex(),
            "10f1e7e4d13b5915500fdd1fa32071c4c7d1f4c733c068030422aa9ac3"
            "d46c4ed2826446079faa0914c2d705d98b02a2b5129cd1de164eb9cbd"
            "083e8a2503c4e")
        # RFC 5869 HKDF-SHA256 test case 1
        okm = vault.hkdf(bytes.fromhex("0b" * 22),
                         bytes.fromhex("000102030405060708090a0b0c"),
                         bytes.fromhex("f0f1f2f3f4f5f6f7f8f9"), 42)
        self.assertEqual(
            okm.hex(),
            "3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ec"
            "c4c5bf34007208d5b887185865")

    def test_roundtrip_and_empty(self):
        tok = security.encrypt("alice", "memory", MARKER, "content")
        self.assertTrue(tok.startswith("sable2."))
        self.assertNotIn(MARKER, tok)
        self.assertEqual(
            security.decrypt_strict("alice", "memory", tok, "content"), MARKER)
        self.assertEqual(security.encrypt("alice", "memory", "", "content"), "")
        # fresh nonce per seal: same plaintext -> different ciphertext
        self.assertNotEqual(tok, security.encrypt("alice", "memory", MARKER, "content"))

    def test_cross_user_purpose_context_swap_blocked(self):
        tok = security.encrypt("alice", "provider-key", FAKE_KEY, "openai")
        for user, purpose, ctx in (("bob", "provider-key", "openai"),
                                   ("alice", "memory", "openai"),
                                   ("alice", "provider-key", "other-provider")):
            with self.assertRaises(security.VaultError, msg=(user, purpose, ctx)):
                security.decrypt_strict(user, purpose, tok, ctx)
            self.assertEqual(security.decrypt(user, purpose, tok, ctx), "")

    def test_tamper_blocked(self):
        tok = security.encrypt("alice", "memory", MARKER, "content")
        body = tok[len("sable2."):]
        raw = bytearray(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        for pos in (0, 20, len(raw) - 1):  # nonce, tag, ciphertext
            bad = bytearray(raw); bad[pos] ^= 1
            bad_tok = "sable2." + base64.urlsafe_b64encode(bytes(bad)).decode().rstrip("=")
            with self.assertRaises(security.VaultError, msg=f"pos={pos}"):
                security.decrypt_strict("alice", "memory", bad_tok, "content")
        with self.assertRaises(security.VaultError):
            security.decrypt_strict("alice", "memory", tok[:40], "content")
        with self.assertRaises(security.VaultError):
            security.decrypt_strict("alice", "memory", "not-a-token", "content")

    def test_db_leak_no_plaintext(self):
        memory.create("leak-user", {"title": "chat", "layer": "working",
                                    "content": f"User: {MARKER}\nSable: ok"})
        providers.save("leak-user", {"type": "openai-compatible", "name": "mine",
                                     "base_url": "https://api.example.com/v1",
                                     "model": "m", "api_key": FAKE_KEY})
        connectors.save("leak-user", "telegram",
                        {"token": "123456:FAKE-BOT-TOKEN-abcdefghij", "enabled": True})
        runtime.submit("leak-user", {"type": "echo",
                                     "payload": {"message": MARKER}})
        android.register("leak-user", {"device_id": "leak-phone"})
        android.create_command("leak-user", {"command": "get_battery",
                                             "device_id": "leak-phone",
                                             "reason": MARKER, "approved": True})
        dump = dump_all_tables()
        for secret_text in (MARKER, FAKE_KEY, "FAKE-BOT-TOKEN"):
            self.assertNotIn(secret_text, dump)
        self.assertIn("sable2.", dump)
        # raw DB file bytes too (after checkpointing WAL into the main file)
        db.connect().execute("PRAGMA wal_checkpoint(TRUNCATE)")
        raw = Path(db._db_path).read_bytes()
        self.assertNotIn(MARKER.encode(), raw)
        self.assertNotIn(FAKE_KEY.encode(), raw)
        # owner still reads everything; API surfaces never return the key
        hits = memory.search("leak-user", "SECRET-CHAT-MARKER")
        self.assertTrue(any(MARKER in h["content"] for h in hits))
        listed = json.dumps(providers.list_providers("leak-user"))
        self.assertNotIn(FAKE_KEY, listed)
        resolved = providers._resolve("leak-user", {"provider": "mine"})
        self.assertEqual(resolved["key"], FAKE_KEY)

    def test_copied_row_to_other_user_unreadable(self):
        item = memory.create("victim", {"content": MARKER, "layer": "semantic"})
        row = db.query_one("SELECT * FROM memory_items WHERE id=?", (item["id"],))
        db.execute("INSERT INTO memory_items(user_id,title,content,tags,layer,"
                   "importance,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                   ("attacker", row["title"], row["content"], row["tags"],
                    "semantic", 1, db.now(), db.now()))
        stolen = [r for r in memory.list_memory("attacker") if r.get("_decrypt_failed")]
        self.assertTrue(stolen)
        self.assertTrue(all(MARKER not in r["content"] for r in stolen))

    def test_wrong_master_and_rotation_and_shred(self):
        tok = security.encrypt("carol", "memory", MARKER, "content")
        other = Path(tempfile.mkdtemp())
        security.init_secret(other)  # different master secret
        try:
            with self.assertRaises(security.VaultError):
                security.decrypt_strict("carol", "memory", tok, "content")
        finally:
            security.init_secret(self.tmp)
        self.assertEqual(
            security.decrypt_strict("carol", "memory", tok, "content"), MARKER)
        # rotate master: re-wrap DEKs, data ciphertext unchanged
        new_raw = secrets.token_bytes(32)
        self.assertGreaterEqual(security.rotate_master(new_raw), 1)
        new_dir = Path(tempfile.mkdtemp())
        (new_dir / ".sable_secret").write_text(new_raw.hex())
        security.init_secret(new_dir)
        try:
            self.assertEqual(
                security.decrypt_strict("carol", "memory", tok, "content"), MARKER)
        finally:
            # rotate back so later tests keep using the class master
            old_raw = bytes.fromhex((self.tmp / ".sable_secret").read_text().strip())
            security.rotate_master(old_raw)
            security.init_secret(self.tmp)
        # crypto-shredding: destroying the DEK kills old ciphertext forever
        self.assertTrue(security.shred_user("carol"))
        with self.assertRaises(security.VaultError):
            security.decrypt_strict("carol", "memory", tok, "content")

    def test_legacy_migration(self):
        # v1 ciphertext: single global key = raw secret file bytes
        raw_secret = bytes.fromhex((self.tmp / ".sable_secret").read_text().strip())
        nonce = secrets.token_bytes(16)
        data = FAKE_KEY.encode()
        stream, counter = b"", 0
        while len(stream) < len(data):
            stream += hmac.new(raw_secret, nonce + counter.to_bytes(4, "big"),
                               hashlib.sha256).digest()
            counter += 1
        cipher = bytes(a ^ b for a, b in zip(data, stream))
        tag = hmac.new(raw_secret, nonce + cipher, hashlib.sha256).digest()[:16]
        legacy = base64.b64encode(nonce + tag + cipher).decode()
        db.execute("INSERT INTO providers(user_id,type,name,base_url,model,"
                   "api_key_enc,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                   ("legacy-user", "openai", "old", "", "m", legacy,
                    db.now(), db.now()))
        db.execute("INSERT INTO memory_items(user_id,title,content,tags,layer,"
                   "importance,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                   ("legacy-user", "chat", MARKER, "", "working", 1,
                    db.now(), db.now()))
        stats = security.migrate_at_rest()
        self.assertGreaterEqual(stats["sealed"], 2)
        self.assertEqual(stats["failed"], 0)
        # idempotent
        self.assertEqual(security.migrate_at_rest()["sealed"], 0)
        row = db.query_one("SELECT api_key_enc FROM providers "
                           "WHERE user_id='legacy-user'")
        self.assertTrue(row["api_key_enc"].startswith("sable2."))
        self.assertEqual(providers._resolve("legacy-user", {"provider": "old"})["key"],
                         FAKE_KEY)
        self.assertTrue(any(MARKER in h["content"]
                            for h in memory.list_memory("legacy-user")))
        self.assertNotIn(MARKER, dump_all_tables().split("legacy-user")[1][:2000])

    def test_android_policy_and_replay(self):
        android.register("dev-user", {"device_id": "dev-phone"})
        for cmd in ("rm -rf /sdcard", "reboot", "pm uninstall com.example.app",
                    "settings put global adb_enabled 1", "input tap 100 100",
                    "am start -a android.intent.action.VIEW",
                    "getprop ro.product.model; rm x", "curl https://evil.example",
                    "screencap /sdcard/x.png", "content query --uri content://sms",
                    "su -c id", "dumpsys activity", "cat /data/data/x",
                    "ls /data", "get_location", "screenshot"):
            with self.assertRaises(android.AndroidError, msg=cmd):
                android.create_command("dev-user", {"command": cmd,
                                                    "approved": True})
        with self.assertRaises(android.AndroidError):  # no approval
            android.create_command("dev-user", {"command": "get_battery"})
        ok = android.create_command("dev-user", {"command": "getprop ro.product.model",
                                                 "device_id": "dev-phone",
                                                 "approved": True})
        self.assertEqual(ok["status"], "pending")
        # command text is sealed in DB
        raw = db.query_one("SELECT command FROM android_commands WHERE id=?",
                           (ok["id"],))
        self.assertTrue(raw["command"].startswith("sable2."))
        device = db.query_one("SELECT * FROM android_devices WHERE device_id='dev-phone'")
        done = android.submit_result(device, {"id": ok["id"], "status": "done",
                                              "exit_code": 0, "output": "Pixel"})
        self.assertEqual(done["output"], "Pixel")
        with self.assertRaises(android.AndroidError):  # replay/overwrite
            android.submit_result(device, {"id": ok["id"], "status": "done",
                                           "output": "forged"})

    def test_terminal_blocks_and_audit_fingerprint(self):
        for cmd in ("sudo ls", "rm x", "python3 -c pass", "find . -exec cat x +",
                    "cat ../../etc/passwd", "cat .sable_secret",
                    "grep -R secret .", "echo hi; rm x"):
            with self.assertRaises(TerminalError, msg=cmd):
                term_run("term-user", self.ws, cmd, approved=True)
        ok = term_run("term-user", self.ws, "echo hello", approved=True)
        self.assertIn("hello", ok["output"])
        audit = dump_all_tables()
        self.assertNotIn("echo hello", audit)
        self.assertIn("sha256:", audit)

    def test_auto_memory_file_sealed(self):
        ws = self.tmp / "auto-user"
        ws.mkdir()
        out = project.append_auto_memory("auto-user", ws, MARKER)
        self.assertTrue(out["saved"])
        body = (ws / ".sable" / "memory" / "MEMORY.md").read_text()
        self.assertNotIn(MARKER, body)
        self.assertIn("sable2.", body)
        ctx = project.load_context(ws)
        self.assertIn(MARKER, ctx["context"])  # owner context still works

    def test_redact(self):
        text = (f"key {FAKE_KEY} Authorization: Bearer abcdefghijklmnop "
                f"api_key=xyz123 sable2.abcdefghijklmnop")
        out = security.redact(text)
        for secret_text in (FAKE_KEY, "abcdefghijklmnop", "xyz123"):
            self.assertNotIn(secret_text, out)


if __name__ == "__main__":
    unittest.main()
