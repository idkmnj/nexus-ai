"""Sable DB: SQLite (stdlib), one connection per call, WAL, file mode 600."""
import os, sqlite3, threading
from datetime import datetime, timezone
from pathlib import Path

_lock = threading.Lock()
_db_path = None
_schema_path = Path(__file__).resolve().parent.parent / "schema.sql"

def now() -> str:
    return datetime.now(timezone.utc).isoformat()

def init(data_dir: Path):
    global _db_path
    data_dir.mkdir(parents=True, exist_ok=True)
    _db_path = data_dir / "sable.db"
    with connect() as c:
        c.executescript(_schema_path.read_text(encoding="utf-8"))
        cols = [r[1] for r in c.execute("PRAGMA table_info(memory_items)")]
        if "layer" not in cols:  # layered memory migration: working|episodic|semantic|procedural
            c.execute("ALTER TABLE memory_items ADD COLUMN layer TEXT NOT NULL DEFAULT 'semantic'")
        if "importance" not in cols:
            c.execute("ALTER TABLE memory_items ADD COLUMN importance INTEGER NOT NULL DEFAULT 1")
        acols = [r[1] for r in c.execute("PRAGMA table_info(android_commands)")]
        for col, ddl in [("reason", "TEXT NOT NULL DEFAULT ''"), ("device_id", "TEXT NOT NULL DEFAULT ''"),
                         ("expires_at", "TEXT NOT NULL DEFAULT ''"), ("exit_code", "INTEGER"),
                         ("output", "TEXT NOT NULL DEFAULT ''"), ("finished_at", "TEXT NOT NULL DEFAULT ''")]:
            if col not in acols:
                c.execute(f"ALTER TABLE android_commands ADD COLUMN {col} {ddl}")
        c.commit()
    try: os.chmod(_db_path, 0o600)
    except OSError: pass

def connect() -> sqlite3.Connection:
    c = sqlite3.connect(str(_db_path), timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA foreign_keys=ON")
    return c

def execute(sql, params=()):
    with _lock, connect() as c:
        cur = c.execute(sql, params); c.commit()
        return cur.lastrowid

def query(sql, params=()):
    with connect() as c:
        return [dict(r) for r in c.execute(sql, params).fetchall()]

def query_one(sql, params=()):
    rows = query(sql, params)
    return rows[0] if rows else None

def audit(user, action, detail=""):
    from .security import redact
    try: execute("INSERT INTO audit_log(user_id,action,detail,created_at) VALUES(?,?,?,?)",
                 (user, action, redact(detail), now()))
    except Exception: pass
