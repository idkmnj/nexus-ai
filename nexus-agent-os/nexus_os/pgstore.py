"""External Postgres (Neon) durable state via DATABASE_URL.

Why a state-sync adapter instead of rewriting every module: accounts,
memory (SOUL/MEMORY/USER + SQLite sessions), skills, cron, tokens,
images and settings already live as isolated files under users/<id>/
and profiles/<name>/. On ephemeral hosts (Render free) that tree is
wiped on restart. When DATABASE_URL is set this module mirrors the
tree — encrypted with the master key (vault) — into Postgres:

  * startup: restore DB -> local tree (DB is authoritative), or, if
    the DB is empty, initial migration local -> DB;
  * runtime: background sync of changed/deleted files every
    NEXUS_PG_SYNC_SECONDS (default 15) — dirty-only: local files are
    hashed and compared with in-memory fingerprints of the last
    successful sync/restore, and Postgres is not contacted at all
    when nothing changed (keeps Neon compute asleep while idle);
  * DATABASE_URL unset: complete no-op, local SQLite/files as before.

Isolation is preserved: rows carry owner_id (users/<id> or
profile:<name>), paths are validated against traversal on restore,
passwords/session tokens stay hashed inside the (encrypted) blobs,
per-user API keys stay vault-encrypted inside their .env blobs.
The connection string is read from the environment only and is never
logged (errors log the exception type, not its message).
"""
import hashlib
import os
import sqlite3
import tempfile
import threading
import time
from pathlib import Path

from .vault import decrypt_bytes, encrypt_bytes

MANAGED_DIRS = ("users", "profiles")
_SKIP_NAMES = {"watchdog.json", "daemon.heartbeat"}
_SKIP_SUFFIXES = (".tmp", ".pyc", "-wal", "-shm", "-journal")
MAX_FILE_BYTES = 25 * 1024 * 1024  # Neon free tier is ~0.5 GB total

_SCHEMA = """
CREATE TABLE IF NOT EXISTS nexus_state_files (
    path TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    ciphertext BYTEA NOT NULL,
    size BIGINT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS nexus_state_files_owner
    ON nexus_state_files(owner_id);
"""


def database_url():
    return (os.environ.get("DATABASE_URL") or "").strip() or None


def _owner_of(rel: str) -> str:
    parts = rel.split("/")
    if len(parts) >= 2 and parts[0] == "users":
        return parts[1] if not parts[1].startswith("_") else "system"
    if len(parts) >= 2 and parts[0] == "profiles":
        return "profile:" + parts[1]
    return "system"


def _safe_rel(rel: str) -> bool:
    parts = rel.split("/")
    return (len(parts) >= 2 and parts[0] in MANAGED_DIRS
            and all(p not in ("", ".", "..") for p in parts))


class PgStateStore:
    """Encrypted mirror of users/ + profiles/ in Postgres.

    connect: zero-arg factory returning a DB-API connection
    (psycopg in production, a fake in tests)."""

    def __init__(self, root: Path, connect=None, url=None):
        self.root = Path(root)
        self.url = url if url is not None else database_url()
        self._connect = connect
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self.last_sync = None
        self.last_error = None
        # {rel_path: sha256} of the state last known to be in
        # Postgres (set only after a successful sync commit or a
        # restore). None = unknown yet, so the first sync must
        # connect and reconcile against the remote hashes.
        self._fingerprints = None

    @property
    def enabled(self) -> bool:
        return bool(self._connect or self.url)

    def _conn(self):
        if self._connect:
            return self._connect()
        try:
            import psycopg
        except ImportError as e:  # clear, secret-free failure
            raise RuntimeError(
                "DATABASE_URL set but psycopg is not installed "
                "(pip install 'psycopg[binary]')") from e
        return psycopg.connect(self.url, connect_timeout=15)

    # -- local scan ---------------------------------------------------
    def _scan(self):
        """{rel_path: bytes} for managed files (SQLite via backup API
        so a live sessions.db is copied consistently)."""
        out = {}
        skipped = set()
        for top in MANAGED_DIRS:
            base = self.root / top
            if not base.exists():
                continue
            for path in sorted(base.rglob("*")):
                if not path.is_file() or path.is_symlink():
                    continue
                if path.name in _SKIP_NAMES or \
                        path.name.endswith(_SKIP_SUFFIXES) or \
                        "__pycache__" in path.parts:
                    continue
                rel = path.relative_to(self.root).as_posix()
                try:
                    if path.stat().st_size > MAX_FILE_BYTES:
                        skipped.add(rel)
                        continue
                    if path.suffix == ".db":
                        data = self._sqlite_snapshot(path)
                    else:
                        data = path.read_bytes()
                except (OSError, sqlite3.Error):
                    skipped.add(rel)
                    continue
                out[rel] = data
        self._skipped = skipped
        return out

    @staticmethod
    def _sqlite_snapshot(path: Path) -> bytes:
        src = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            with tempfile.NamedTemporaryFile(suffix=".db",
                                             delete=False) as tmp:
                tmp_path = tmp.name
            dst = sqlite3.connect(tmp_path)
            try:
                src.backup(dst)
            finally:
                dst.close()
            data = Path(tmp_path).read_bytes()
            os.unlink(tmp_path)
            return data
        finally:
            src.close()

    # -- DB operations --------------------------------------------------
    def _ensure_schema(self, cur):
        for stmt in _SCHEMA.split(";"):
            if stmt.strip():
                cur.execute(stmt)

    def restore(self) -> dict:
        """DB -> local tree. Returns counts; no-op when disabled or
        when the DB is empty (caller then runs initial migration)."""
        if not self.enabled:
            return {"enabled": False, "restored": 0}
        with self._lock:
            conn = self._conn()
            try:
                cur = conn.cursor()
                self._ensure_schema(cur)
                cur.execute("SELECT path, ciphertext FROM nexus_state_files")
                rows = cur.fetchall()
                conn.commit()
            finally:
                conn.close()
            restored = 0
            fingerprints = {}
            for rel, blob in rows:
                if not _safe_rel(rel):
                    continue  # never write outside users/ + profiles/
                data = decrypt_bytes(bytes(blob))
                fingerprints[rel] = hashlib.sha256(data).hexdigest()
                dest = self.root / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                tmp = dest.with_suffix(dest.suffix + ".restore-tmp")
                tmp.write_bytes(data)
                os.chmod(tmp, 0o600)
                os.replace(tmp, dest)
                restored += 1
            for top in MANAGED_DIRS:
                base = self.root / top
                if base.exists():
                    for d in [base, *base.rglob("*")]:
                        if d.is_dir():
                            try:
                                os.chmod(d, 0o700)
                            except OSError:
                                pass
            # Only after every restored file is on disk: the next
            # sync can skip Postgres entirely if local state still
            # matches what was restored. Extra local files make the
            # hashes differ, so they still reconcile on next sync.
            self._fingerprints = fingerprints
            self._reconciled = True
            return {"enabled": True, "restored": restored}

    def sync(self) -> dict:
        """Local tree -> DB (changed upserts + deletion propagation)."""
        if not self.enabled:
            return {"enabled": False, "uploaded": 0, "deleted": 0}
        with self._lock:
            local = self._scan()
            hashes = {rel: hashlib.sha256(data).hexdigest()
                      for rel, data in local.items()}
            if self._fingerprints is not None and \
                    hashes == self._fingerprints:
                # Dirty-only: nothing changed since the last
                # successful sync/restore, so do not open a Neon
                # connection at all (idle compute stays asleep).
                self.last_sync = time.time()
                self.last_error = None
                return {"enabled": True, "uploaded": 0, "deleted": 0,
                        "files": len(local), "skipped": True}
            conn = self._conn()
            try:
                cur = conn.cursor()
                self._ensure_schema(cur)
                # Serialize concurrent instances (single Render service
                # expected; this keeps a stray second one from racing).
                cur.execute("SELECT pg_advisory_xact_lock(%s)", (741852963,))
                cur.execute("SELECT path, sha256 FROM nexus_state_files")
                remote = dict(cur.fetchall())
                uploaded = 0
                for rel, data in local.items():
                    if remote.get(rel) == hashes[rel]:
                        continue
                    cur.execute(
                        "INSERT INTO nexus_state_files"
                        "(path, owner_id, sha256, ciphertext, size, updated_at)"
                        " VALUES (%s,%s,%s,%s,%s,now())"
                        " ON CONFLICT (path) DO UPDATE SET"
                        " owner_id=EXCLUDED.owner_id,"
                        " sha256=EXCLUDED.sha256,"
                        " ciphertext=EXCLUDED.ciphertext,"
                        " size=EXCLUDED.size, updated_at=now()",
                        (rel, _owner_of(rel), hashes[rel],
                         encrypt_bytes(data), len(data)))
                    uploaded += 1
                deleted = 0
                for rel in remote:
                    if rel not in local and _safe_rel(rel) and \
                            rel not in getattr(self, "_skipped", set()) and \
                            getattr(self, "_reconciled", False):
                        cur.execute(
                            "DELETE FROM nexus_state_files WHERE path=%s",
                            (rel,))
                        deleted += 1
                conn.commit()
            finally:
                conn.close()
            # Reached only when connect + upserts/deletes + commit
            # all succeeded; on any failure the exception propagates
            # and fingerprints stay at the last known-good state, so
            # the next sync retries instead of skipping real changes.
            self._fingerprints = dict(hashes)
            self._reconciled = True
            self.last_sync = time.time()
            self.last_error = None
            return {"enabled": True, "uploaded": uploaded,
                    "deleted": deleted, "files": len(local)}

    def verify(self) -> dict:
        """Compare local hashes with DB rows (read-only).

        Reports missing/mismatched/extra paths and whether learned
        state (learned_patterns.json, self_capabilities.json,
        error_memory.json) is present locally and in the DB.
        Never returns file contents or the connection string.
        """
        if not self.enabled:
            return {"enabled": False, "ok": True, "files": 0,
                    "missing": [], "mismatched": [], "extra": [],
                    "learned": {}}
        with self._lock:
            local = self._scan()
            hashes = {rel: hashlib.sha256(data).hexdigest()
                      for rel, data in local.items()}
            conn = self._conn()
            try:
                cur = conn.cursor()
                self._ensure_schema(cur)
                cur.execute("SELECT path, sha256 FROM nexus_state_files")
                remote = dict(cur.fetchall())
                conn.commit()
            finally:
                conn.close()
            missing = sorted(set(hashes) - set(remote))
            extra = sorted(set(remote) - set(hashes))
            mismatched = sorted(
                rel for rel in set(hashes) & set(remote)
                if hashes[rel] != remote[rel])
            learned = {}
            for name in ("learned_patterns.json",
                         "self_capabilities.json", "error_memory.json"):
                local_hits = [r for r in hashes if r.endswith("/" + name)]
                learned[name] = {
                    "local": len(local_hits),
                    "in_db": sum(1 for r in local_hits if r in remote)}
            return {"enabled": True,
                    "ok": not (missing or mismatched),
                    "files": len(hashes), "remote_files": len(remote),
                    "missing": missing[:50],
                    "mismatched": mismatched[:50],
                    "extra": extra[:50], "learned": learned}

    def status(self) -> dict:
        return {"enabled": self.enabled, "last_sync": self.last_sync,
                "last_error": self.last_error}

    # -- lifecycle --------------------------------------------------------
    def bootstrap(self) -> dict:
        """Restore if DB has state, else migrate local state up."""
        if not self.enabled:
            return {"enabled": False}
        result = self.restore()
        self._reconciled = True
        if result["restored"] == 0:
            result = {**self.sync(), "migrated": True}
        return result

    def start_background(self, interval=None):
        if not self.enabled or self._thread:
            return None
        try:
            interval = max(5, int(interval or os.environ.get(
                "NEXUS_PG_SYNC_SECONDS", "15")))
        except ValueError:
            interval = 15

        def loop():
            while not self._stop.wait(interval):
                try:
                    self.sync()
                except Exception as e:  # never log message: may hold URL
                    self.last_error = type(e).__name__
                    print(f"[pgstore] sync failed ({type(e).__name__}); "
                          "retrying next interval", flush=True)

        self._thread = threading.Thread(target=loop, daemon=True,
                                        name="pgstore-sync")
        self._thread.start()
        return self._thread

    def stop(self, final_sync=True):
        self._stop.set()
        if final_sync and self.enabled:
            try:
                self.sync()
            except Exception as e:
                self.last_error = type(e).__name__
