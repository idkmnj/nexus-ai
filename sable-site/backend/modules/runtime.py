"""Sable runtime: background task queue that actually executes (worker thread).
Task types: echo, sleep, chat, terminal (approval required in payload), memory_save."""
import json, queue, threading, time
from pathlib import Path
from . import db
from .security import sanitize_user, strip_secrets, redact, encrypt, decrypt

# Task/schedule payloads and results can contain conversation text, so they
# are sealed per user at rest (purpose "runtime", context=column name).
def _seal(user, column, text):
    return encrypt(user, "runtime", text, column)

def _open(user, column, value):
    if not value:
        return ""
    plain = decrypt(user, "runtime", value, column)
    # Legacy plaintext rows are converted by migrate_at_rest() at startup;
    # anything still unsealed here is refused rather than trusted.
    return plain

TASK_TYPES = ("echo", "sleep", "chat", "terminal", "memory_save")
MAX_QUEUED_PER_USER = 100
WORKERS = 4

_q = queue.Queue()
_ctx = {}  # workspace, chat_fn injected by server to avoid circular imports

def init(workspace, chat_fn):
    _ctx["workspace"] = workspace; _ctx["chat_fn"] = chat_fn
    # recover: tasks left 'running' by a crash become failed, queued ones re-run
    for r in db.query("SELECT id,user_id FROM runtime_tasks WHERE status='running'"):
        db.execute("UPDATE runtime_tasks SET status='failed',error=?,finished_at=? WHERE id=?",
                   (_seal(r["user_id"], "error", "interrupted by restart"), db.now(), r["id"]))
    for t in db.query("SELECT id FROM runtime_tasks WHERE status='queued' ORDER BY id"):
        _q.put(t["id"])
    for i in range(WORKERS):  # one sleep task must not block every user
        threading.Thread(target=_worker, daemon=True,
                         name=f"sable-runtime-{i}").start()
    threading.Thread(target=_scheduler, daemon=True, name="sable-scheduler").start()

def _scheduler():
    """Hermes-style scheduling: due schedules submit real runtime tasks."""
    from datetime import datetime, timezone, timedelta
    while True:
        try:
            now = datetime.now(timezone.utc)
            for s in db.query("SELECT * FROM schedules WHERE enabled=1 AND next_run_at<=?", (now.isoformat(),)):
                submit(s["user_id"], {"type": s["type"], "payload": json.loads(_open(s["user_id"], "payload", s["payload"]) or "{}")})
                if s["interval_seconds"] > 0:
                    nxt = (now + timedelta(seconds=s["interval_seconds"])).isoformat()
                    db.execute("UPDATE schedules SET next_run_at=? WHERE id=?", (nxt, s["id"]))
                else:
                    db.execute("UPDATE schedules SET enabled=0 WHERE id=?", (s["id"],))
        except Exception:
            pass
        time.sleep(2)

def create_schedule(user, body):
    from datetime import datetime, timezone, timedelta
    if str(body.get("type") or "echo") not in TASK_TYPES:
        raise ValueError(f"unknown task type; allowed: {TASK_TYPES}")
    interval = int(body.get("interval_seconds") or 0)
    if 0 < interval < 60:
        raise ValueError("interval_seconds must be 0 (once) or at least 60")
    run_at = body.get("run_at") or (datetime.now(timezone.utc) + timedelta(seconds=interval or 60)).isoformat()
    payload = strip_secrets(body.get("payload") if isinstance(body.get("payload"), dict) else {})
    # An approval is for one action, not a recurring replay: never persist
    # approved flags in a schedule payload (scheduled terminal/chat work
    # runs unapproved and hits the normal approval gates each run).
    if isinstance(payload, dict):
        payload.pop("approved", None); payload.pop("network_approved", None)
    sid = db.execute("INSERT INTO schedules(user_id,type,payload,interval_seconds,next_run_at,enabled,created_at) VALUES(?,?,?,?,?,1,?)",
                     (user, str(body.get("type") or "echo"),
                      _seal(user, "payload", json.dumps(payload)), interval, str(run_at), db.now()))
    db.audit(user, "runtime.schedule.create", f"id={sid} interval={interval}")
    return _schedule_row(db.query_one(
        "SELECT * FROM schedules WHERE id=? AND user_id=?", (sid, user)))

def _schedule_row(r):
    if r is None:
        return None
    r = dict(r)
    try:
        r["payload"] = json.loads(_open(r["user_id"], "payload", r["payload"]) or "{}")
    except json.JSONDecodeError:
        r["payload"] = {}
    return r

def list_schedules(user):
    return [_schedule_row(r) for r in db.query(
        "SELECT * FROM schedules WHERE user_id=? ORDER BY id DESC", (user,))]

def delete_schedule(user, sid):
    if not db.query_one("SELECT id FROM schedules WHERE id=? AND user_id=?", (sid, user)): return False
    db.execute("DELETE FROM schedules WHERE id=? AND user_id=?", (sid, user))
    return True

def submit(user, body):
    ttype = str(body.get("type") or "echo")
    if ttype not in TASK_TYPES:
        raise ValueError(f"unknown task type; allowed: {TASK_TYPES}")
    queued = db.query_one("SELECT COUNT(*) c FROM runtime_tasks WHERE user_id=? AND status IN ('queued','running')", (user,))
    if queued and queued["c"] >= MAX_QUEUED_PER_USER:
        raise ValueError(f"too many queued tasks (max {MAX_QUEUED_PER_USER}); wait for them to finish")
    # Secrets (api_key/token/...) are never persisted in the task row.
    payload = strip_secrets(body.get("payload") if isinstance(body.get("payload"), dict)
                            else {k: v for k, v in body.items() if k != "type"})
    # Same rule as schedules: an approval is for one visible action, not
    # a queued replay. Async terminal/chat tasks run unapproved and hit
    # the normal gates (allow rules / cloud-exec guard) when they run.
    if isinstance(payload, dict):
        payload.pop("approved", None); payload.pop("network_approved", None)
    if len(json.dumps(payload)) > 65536:
        raise ValueError("task payload too large (64KB max)")
    tid = db.execute("INSERT INTO runtime_tasks(user_id,type,payload,status,created_at) VALUES(?,?,?,'queued',?)",
                     (user, ttype, _seal(user, "payload", json.dumps(payload)), db.now()))
    _q.put(tid); db.audit(user, "runtime.submit", f"task={tid} type={ttype}")
    return get(user, tid)

def get(user, tid):
    r = db.query_one("SELECT * FROM runtime_tasks WHERE id=? AND user_id=?", (tid, user))
    return _row(r) if r else None

def list_tasks(user):
    return [_row(r) for r in db.query("SELECT * FROM runtime_tasks WHERE user_id=? ORDER BY id DESC LIMIT 100", (user,))]

def _row(r):
    r = dict(r)
    try:
        r["payload"] = json.loads(_open(r["user_id"], "payload", r["payload"]) or "{}")
    except json.JSONDecodeError:
        r["payload"] = {}
    result = _open(r["user_id"], "result", r["result"])
    try: r["result"] = json.loads(result) if result else None
    except json.JSONDecodeError: r["result"] = result
    r["error"] = _open(r["user_id"], "error", r["error"])
    return r

def _worker():
    while True:
        tid = _q.get()
        try: _execute(tid)
        except Exception as e:
            row = db.query_one("SELECT user_id FROM runtime_tasks WHERE id=?", (tid,))
            sealed = _seal(row["user_id"], "error", redact(str(e))[:500]) if row else ""
            db.execute("UPDATE runtime_tasks SET status='failed',error=?,finished_at=? WHERE id=?", (sealed, db.now(), tid))
        finally: _q.task_done()

def _execute(tid):
    row = db.query_one("SELECT * FROM runtime_tasks WHERE id=?", (tid,))
    if not row or row["status"] != "queued": return
    db.execute("UPDATE runtime_tasks SET status='running',started_at=? WHERE id=?", (db.now(), tid))
    user = row["user_id"]
    payload = json.loads(_open(user, "payload", row["payload"]) or "{}")
    try:
        if row["type"] == "echo":
            result = {"echo": payload.get("message", "")}
        elif row["type"] == "sleep":
            secs = min(float(payload.get("seconds", 1)), 30); time.sleep(secs); result = {"slept": secs}
        elif row["type"] == "chat":
            result = _ctx["chat_fn"](user, payload)
        elif row["type"] == "terminal":
            from .terminal import run as term_run
            # Per-user workspace, never the shared root (cross-user isolation).
            ws = Path(_ctx["workspace"]) / sanitize_user(user)
            ws.mkdir(parents=True, exist_ok=True)
            result = term_run(user, ws, payload.get("command", ""), bool(payload.get("approved")))
        elif row["type"] == "memory_save":
            from .memory import create as mem_create
            result = mem_create(user, payload)
        else:
            raise ValueError(f"unknown task type: {row['type']}")
        blob = json.dumps(result, ensure_ascii=False, default=str)
        if len(blob) > 65536:
            blob = json.dumps({"truncated": True, "preview": redact(blob, limit=60000)},
                              ensure_ascii=False)
        db.execute("UPDATE runtime_tasks SET status='done',result=?,finished_at=? WHERE id=?",
                   (_seal(user, "result", blob), db.now(), tid))
    except Exception as e:
        db.execute("UPDATE runtime_tasks SET status='failed',error=?,finished_at=? WHERE id=?",
                   (_seal(user, "error", redact(str(e))[:500]), db.now(), tid))
