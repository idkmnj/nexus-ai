"""Postgres (Neon) durable state: migration, restore, isolation,
deletion propagation, encryption at rest, local fallback."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("NEXUS_MASTER_KEY", "x" * 40)

from nexus_os.pgstore import PgStateStore  # noqa: E402
from nexus_os.tenants import TenantStore  # noqa: E402


class FakeCursor:
    def __init__(self, db):
        self.db, self.rows = db, []

    def execute(self, sql, params=None):
        sql = " ".join(sql.split())
        if sql.startswith(("CREATE TABLE", "CREATE INDEX",
                           "SELECT pg_advisory")):
            self.rows = []
        elif sql.startswith("SELECT path, ciphertext"):
            self.rows = [(p, r[2]) for p, r in self.db.items()]
        elif sql.startswith("SELECT path, sha256"):
            self.rows = [(p, r[1]) for p, r in self.db.items()]
        elif sql.startswith("INSERT INTO"):
            path, owner, sha, blob, size = params
            self.db[path] = (owner, sha, blob, size)
            self.rows = []
        elif sql.startswith("DELETE FROM"):
            self.db.pop(params[0], None)
            self.rows = []
        else:  # pragma: no cover - guards against silent SQL drift
            raise AssertionError(f"unexpected SQL: {sql}")

    def fetchall(self):
        return list(self.rows)


class FakeConn:
    def __init__(self, db):
        self.db = db

    def cursor(self):
        return FakeCursor(self.db)

    def commit(self):
        pass

    def close(self):
        pass


class PgStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db = {}
        self.store = PgStateStore(
            self.root, connect=lambda: FakeConn(self.db))

    def tearDown(self):
        self.tmp.cleanup()

    def _seed_user(self):
        tenants = TenantStore(self.root)
        t = tenants.register("alice", "alice-pass-123")
        t.memory.facts.append("مشروعي اسمه نيكسوس")
        t.memory.sessions.add("s1", "user", "مرحبا بالعالم")
        (t.dir / ".env").write_text("LLM_API_KEY=enc:v1:fake\n")
        return tenants, t

    def test_migration_then_restore_after_wipe(self):
        tenants, t = self._seed_user()
        info = self.store.bootstrap()  # empty DB -> initial migration
        self.assertTrue(info["migrated"])
        self.assertGreater(info["uploaded"], 0)
        # Ciphertext at rest: no plaintext memory/password material.
        blob = b"".join(r[2] for r in self.db.values())
        self.assertNotIn("نيكسوس".encode(), blob)
        self.assertNotIn(b"alice-pass-123", blob)
        owners = {r[0] for r in self.db.values()}
        self.assertIn(t.user_id, owners)
        # Simulate Render restart: wipe local tree, fresh store restores.
        import shutil
        shutil.rmtree(self.root / "users")
        fresh = PgStateStore(self.root, connect=lambda: FakeConn(self.db))
        self.assertGreater(fresh.restore()["restored"], 0)
        tenants2 = TenantStore(self.root)
        token = tenants2.login("alice", "alice-pass-123")
        t2 = tenants2.authenticate(token)
        self.assertIn("نيكسوس", t2.memory.facts.read())
        self.assertEqual(t2.memory.sessions.count(), 1)

    def test_sync_incremental_and_deletion(self):
        self._seed_user()
        self.store.sync()
        again = self.store.sync()
        self.assertEqual(again["uploaded"], 0)  # sha compare: no churn
        victim = next(p for p in self.db if p.endswith("MEMORY.md"))
        (self.root / victim).unlink()
        info = self.store.sync()
        self.assertEqual(info["deleted"], 1)
        self.assertNotIn(victim, self.db)

    def test_restore_rejects_traversal(self):
        self.db["../evil.txt"] = ("system", "x", b"\x00" * 40, 1)
        self.db["users/../../evil2.txt"] = ("system", "x", b"\x00" * 40, 1)
        self.store.restore()
        self.assertFalse((self.root.parent / "evil.txt").exists())
        self.assertFalse((self.root / "evil2.txt").exists())

    def test_disabled_without_database_url(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("DATABASE_URL", None)
            store = PgStateStore(self.root)
            self.assertFalse(store.enabled)
            self.assertEqual(store.bootstrap(), {"enabled": False})
            self.assertEqual(store.sync()["uploaded"], 0)

    def test_render_wiring_docs_present(self):
        render = (ROOT / "render.yaml").read_text()
        self.assertIn("DATABASE_URL", render)
        self.assertIn("sync: false", render)
        self.assertIn("psycopg", (ROOT / "Dockerfile").read_text())
        self.assertTrue((ROOT / "NEON-DEPLOY.md").exists())
        self.assertTrue((ROOT / "scripts/migrate_to_postgres.py").exists())


if __name__ == "__main__":
    unittest.main()
