"""Sable DB: SQLite (stdlib), WAL, file mode 600.

Speed/memory: one connection per thread (reused, pragmas applied once)
instead of connect+PRAGMA journal_mode on every call; synchronous=NORMAL
(safe under WAL), bounded page cache, busy_timeout for writer contention.
All timestamps are UTC ISO-8601; display timezones live in modules/i18n.
"""
import os, sqlite3, threading
from datetime import datetime, timezone
from pathlib import Path

_lock = threading.Lock()
_local = threading.local()
_db_path = None
_generation = 0
_schema_path = Path(__file__).resolve().parent.parent / "schema.sql"

def now() -> str:
    return datetime.now(timezone.utc).isoformat()

def init(data_dir: Path):
    global _db_path, _generation
    data_dir.mkdir(parents=True, exist_ok=True)
    _db_path = data_dir / "sable.db"
    _generation += 1  # invalidate thread-local connections from a previous DB
    with connect() as c:
        c.executescript(_schema_path.read_text(encoding="utf-8"))
        cols = [r[1] for r in c.execute("PRAGMA table_info(memory_items)")]
        if "layer" not in cols:
            c.execute("ALTER TABLE memory_items ADD COLUMN layer TEXT NOT NULL DEFAULT 'semantic'")
        if "importance" not in cols:
            c.execute("ALTER TABLE memory_items ADD COLUMN importance INTEGER NOT NULL DEFAULT 1")
        ucols = [r[1] for r in c.execute("PRAGMA table_info(auth_users)")]
        for col, ddl in [("totp_enc", "TEXT NOT NULL DEFAULT ''"),
                         ("totp_enabled", "INTEGER NOT NULL DEFAULT 0"),
                         ("totp_last_counter", "INTEGER NOT NULL DEFAULT -1"),
                         ("recovery_hashes", "TEXT NOT NULL DEFAULT '[]'")]:
            if col not in ucols:
                c.execute(f"ALTER TABLE auth_users ADD COLUMN {col} {ddl}")
        acols = [r[1] for r in c.execute("PRAGMA table_info(android_commands)")]
        for col, ddl in [("reason", "TEXT NOT NULL DEFAULT ''"), ("device_id", "TEXT NOT NULL DEFAULT ''"),
                         ("expires_at", "TEXT NOT NULL DEFAULT ''"), ("exit_code", "INTEGER"),
                         ("output", "TEXT NOT NULL DEFAULT ''"), ("finished_at", "TEXT NOT NULL DEFAULT ''")]:
            if col not in acols:
                c.execute(f"ALTER TABLE android_commands ADD COLUMN {col} {ddl}")
        for ddl in (
            "CREATE INDEX IF NOT EXISTS idx_memory_user_layer ON memory_items(user_id,layer,importance DESC,id DESC)",
            "CREATE INDEX IF NOT EXISTS idx_memory_user_imp ON memory_items(user_id,importance DESC,id DESC)",
            "CREATE INDEX IF NOT EXISTS idx_audit_user ON audit_log(user_id,id DESC)",
            "CREATE INDEX IF NOT EXISTS idx_providers_user ON providers(user_id,type)",
            "CREATE INDEX IF NOT EXISTS idx_tasks_user ON runtime_tasks(user_id,id DESC)",
            "CREATE INDEX IF NOT EXISTS idx_sessions_expiry ON auth_sessions(expires_at)",
            "CREATE INDEX IF NOT EXISTS idx_attempts_email_ip ON auth_attempts(email,ip,at)",
            "CREATE INDEX IF NOT EXISTS idx_schedules_due ON schedules(enabled,next_run_at)",
            "CREATE INDEX IF NOT EXISTS idx_android_pending ON android_commands(status,user_id,device_id)",
            "CREATE INDEX IF NOT EXISTS idx_approvals_user ON approvals(user_id,id DESC)",
            "CREATE INDEX IF NOT EXISTS idx_skills_user ON skills(user_id,enabled)",
        ):
            c.execute(ddl)
        c.commit()
    # Retention prune (bounded growth): expired sessions + old auth
    # attempts. User data (memory/audit/approvals) is never auto-deleted.
    try:
        import time as _t
        execute("DELETE FROM auth_sessions WHERE expires_at<?", (_t.time(),))
        execute("DELETE FROM auth_attempts WHERE at<?", (_t.time() - 30 * 86400,))
    except Exception:
        pass
    try: os.chmod(_db_path, 0o600)
    except OSError: pass

def connect() -> sqlite3.Connection:
    """Thread-local reusable connection. `with connect() as c` commits but
    does not close (sqlite3 semantics), so reuse is safe."""
    cached = getattr(_local, "conn", None)
    if cached is not None and getattr(_local, "gen", -1) == _generation:
        return cached
    if cached is not None:
        try: cached.close()
        except Exception: pass
    c = sqlite3.connect(str(_db_path), timeout=10, check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA synchronous=NORMAL")
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA busy_timeout=5000")
    c.execute("PRAGMA cache_size=-8000")       # ~8MB page cache cap
    c.execute("PRAGMA temp_store=MEMORY")
    c.execute("PRAGMA secure_delete=ON")  # zero freed pages (deleted plaintext/ciphertext)
    _local.conn, _local.gen = c, _generation
    return c

def execute(sql, params=()):
    with _lock:
        c = connect()
        cur = c.execute(sql, params); c.commit()
        return cur.lastrowid

def execute_count(sql, params=()):
    """Execute and return affected row count (UPDATE/DELETE) without
    materialising the matched rows first just to count them."""
    with _lock:
        c = connect()
        cur = c.execute(sql, params); c.commit()
        return cur.rowcount

def execute_many(sql, rows):
    """One transaction for a batch (imports/seeding): N inserts, 1 commit."""
    rows = list(rows)
    with _lock:
        c = connect()
        try:
            c.executemany(sql, rows); c.commit()
        except Exception:
            c.rollback()  # never leave the thread-local conn mid-transaction
            raise
    return len(rows)

def query(sql, params=()):
    return [dict(r) for r in connect().execute(sql, params).fetchall()]

def query_one(sql, params=()):
    row = connect().execute(sql, params).fetchone()
    return dict(row) if row else None

# Guest DB quotas: a guest identity is free to mint, so per-guest stored
# rows are capped (registered users are not). Working memory is exempt
# here because chat appends it and memory.create prunes it to 500.
GUEST_LIMITS = {"memory": 200, "skills": 50, "agents": 20}

def check_guest_quota(user, kind, count_sql, params):
    if not str(user).startswith("g_"):
        return
    row = query_one(count_sql, params)
    if row and row["c"] >= GUEST_LIMITS[kind]:
        raise PermissionError(
            f"guest_limited: guest {kind} quota reached "
            f"({GUEST_LIMITS[kind]}); sign in with email for more.")

def audit(user, action, detail=""):
    """Clearer audit: redacted, bounded detail; never raises into callers."""
    from .security import redact
    try: execute("INSERT INTO audit_log(user_id,action,detail,created_at) VALUES(?,?,?,?)",
                 (str(user)[:80], str(action)[:80], redact(detail)[:500], now()))
    except Exception: pass

def health():
    try:
        row = query_one("SELECT COUNT(*) c FROM sqlite_master WHERE type='table'")
        return {"ok": True, "tables": row["c"] if row else 0,
                "journal_mode": query_one("PRAGMA journal_mode")["journal_mode"]}
    except Exception as e:
        return {"ok": False, "error": type(e).__name__}
