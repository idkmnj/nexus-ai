"""Sable runtime: background task queue that actually executes (worker thread).
Task types: echo, sleep, chat, terminal (approval required in payload), memory_save."""
import json, queue, threading, time
from . import db

_q = queue.Queue()
_ctx = {}  # workspace, chat_fn injected by server to avoid circular imports

def init(workspace, chat_fn):
    _ctx["workspace"] = workspace; _ctx["chat_fn"] = chat_fn
    # recover: tasks left 'running' by a crash become failed, queued ones re-run
    db.execute("UPDATE runtime_tasks SET status='failed',error='interrupted by restart',finished_at=? WHERE status='running'", (db.now(),))
    for t in db.query("SELECT id FROM runtime_tasks WHERE status='queued' ORDER BY id"):
        _q.put(t["id"])
    threading.Thread(target=_worker, daemon=True, name="sable-runtime").start()
    threading.Thread(target=_scheduler, daemon=True, name="sable-scheduler").start()

def _scheduler():
    """Hermes-style scheduling: due schedules submit real runtime tasks."""
    from datetime import datetime, timezone, timedelta
    while True:
        try:
            now = datetime.now(timezone.utc)
            for s in db.query("SELECT * FROM schedules WHERE enabled=1 AND next_run_at<=?", (now.isoformat(),)):
                submit(s["user_id"], {"type": s["type"], "payload": json.loads(s["payload"] or "{}")})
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
    interval = int(body.get("interval_seconds") or 0)
    run_at = body.get("run_at") or (datetime.now(timezone.utc) + timedelta(seconds=interval or 60)).isoformat()
    payload = body.get("payload") if isinstance(body.get("payload"), dict) else {}
    sid = db.execute("INSERT INTO schedules(user_id,type,payload,interval_seconds,next_run_at,enabled,created_at) VALUES(?,?,?,?,?,1,?)",
                     (user, str(body.get("type") or "echo"), json.dumps(payload), interval, str(run_at), db.now()))
    db.audit(user, "runtime.schedule.create", f"id={sid} interval={interval}")
    return db.query_one("SELECT * FROM schedules WHERE id=? AND user_id=?", (sid, user))

def list_schedules(user):
    return db.query("SELECT * FROM schedules WHERE user_id=? ORDER BY id DESC", (user,))

def delete_schedule(user, sid):
    if not db.query_one("SELECT id FROM schedules WHERE id=? AND user_id=?", (sid, user)): return False
    db.execute("DELETE FROM schedules WHERE id=? AND user_id=?", (sid, user))
    return True

def submit(user, body):
    ttype = str(body.get("type") or "echo")
    payload = body.get("payload") if isinstance(body.get("payload"), dict) else {k: v for k, v in body.items() if k != "type"}
    tid = db.execute("INSERT INTO runtime_tasks(user_id,type,payload,status,created_at) VALUES(?,?,?,'queued',?)",
                     (user, ttype, json.dumps(payload), db.now()))
    _q.put(tid); db.audit(user, "runtime.submit", f"task={tid} type={ttype}")
    return get(user, tid)

def get(user, tid):
    r = db.query_one("SELECT * FROM runtime_tasks WHERE id=? AND user_id=?", (tid, user))
    return _row(r) if r else None

def list_tasks(user):
    return [_row(r) for r in db.query("SELECT * FROM runtime_tasks WHERE user_id=? ORDER BY id DESC LIMIT 100", (user,))]

def _row(r):
    r = dict(r); r["payload"] = json.loads(r["payload"] or "{}")
    try: r["result"] = json.loads(r["result"]) if r["result"] else None
    except json.JSONDecodeError: pass
    return r

def _worker():
    while True:
        tid = _q.get()
        try: _execute(tid)
        except Exception as e:
            db.execute("UPDATE runtime_tasks SET status='failed',error=?,finished_at=? WHERE id=?", (str(e)[:500], db.now(), tid))
        finally: _q.task_done()

def _execute(tid):
    row = db.query_one("SELECT * FROM runtime_tasks WHERE id=?", (tid,))
    if not row or row["status"] != "queued": return
    db.execute("UPDATE runtime_tasks SET status='running',started_at=? WHERE id=?", (db.now(), tid))
    user, payload = row["user_id"], json.loads(row["payload"] or "{}")
    try:
        if row["type"] == "echo":
            result = {"echo": payload.get("message", "")}
        elif row["type"] == "sleep":
            secs = min(float(payload.get("seconds", 1)), 30); time.sleep(secs); result = {"slept": secs}
        elif row["type"] == "chat":
            result = _ctx["chat_fn"](user, payload)
        elif row["type"] == "terminal":
            from .terminal import run as term_run
            result = term_run(user, _ctx["workspace"], payload.get("command", ""), bool(payload.get("approved")))
        elif row["type"] == "memory_save":
            from .memory import create as mem_create
            result = mem_create(user, payload)
        else:
            raise ValueError(f"unknown task type: {row['type']}")
        db.execute("UPDATE runtime_tasks SET status='done',result=?,finished_at=? WHERE id=?",
                   (json.dumps(result, ensure_ascii=False, default=str), db.now(), tid))
    except Exception as e:
        db.execute("UPDATE runtime_tasks SET status='failed',error=?,finished_at=? WHERE id=?",
                   (str(e)[:500], db.now(), tid))
