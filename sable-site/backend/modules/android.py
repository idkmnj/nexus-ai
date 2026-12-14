"""Sable Android companion contract.
Web/backend never controls the phone directly (no web Shizuku claim): approved
commands become pending rows; the companion app polls pending, executes locally
on-device, and posts results back. Auth: Bearer pairing token + X-Device-Id.
Pairing token is shown once at register, stored only as SHA-256 hash."""
import hashlib, json, secrets
from datetime import datetime, timedelta, timezone
from . import db
from .security import redact

COMMAND_TTL_MINUTES = 30

class AndroidError(Exception):
    def __init__(self, code, message, status=400):
        super().__init__(message); self.code, self.status = code, status

def _hash(token): return hashlib.sha256(str(token).encode()).hexdigest()

def register(user, body):
    device_id = str(body.get("device_id") or "").strip()
    if not device_id: raise AndroidError("device_id_required", "device_id required")
    token = secrets.token_urlsafe(32)
    db.execute("INSERT INTO android_devices(device_id,user_id,name,token_hash,created_at,last_seen_at) VALUES(?,?,?,?,?,?) "
               "ON CONFLICT(device_id) DO UPDATE SET user_id=excluded.user_id,name=excluded.name,token_hash=excluded.token_hash,last_seen_at=excluded.last_seen_at",
               (device_id, user, str(body.get("name", "")), _hash(token), db.now(), db.now()))
    db.audit(user, "android.register", f"device={device_id}")
    return {"device_id": device_id, "pairing_token": token,
            "note": "Store this pairing token in the companion app only; it is shown once and stored hashed on the backend."}

def authenticate(device_id, bearer):
    if not device_id: raise AndroidError("device_id_required", "X-Device-Id header or device_id required", 401)
    row = db.query_one("SELECT * FROM android_devices WHERE device_id=?", (device_id,))
    if not row: raise AndroidError("pairing_required", "Device not registered: POST /api/android/register first", 401)
    if not bearer or _hash(bearer) != row["token_hash"]:
        raise AndroidError("bad_pairing_token", "Invalid or missing Bearer pairing token", 401)
    db.execute("UPDATE android_devices SET last_seen_at=? WHERE device_id=?", (db.now(), device_id))
    return row

def create_command(user, body):
    if not body.get("approved"):
        db.execute("INSERT INTO approvals(user_id,action,detail,approved,created_at) VALUES(?,?,?,?,?)",
                   (user, "android.command", redact(str(body.get("command", ""))), 0, db.now()))
        raise AndroidError("approval_required", "Android command needs explicit user approval (approved=true)", 403)
    command = str(body.get("command") or "").strip()
    if not command: raise AndroidError("command_required", "command required")
    expires = (datetime.now(timezone.utc) + timedelta(minutes=COMMAND_TTL_MINUTES)).isoformat()
    cid = db.execute("INSERT INTO android_commands(user_id,command,args,reason,device_id,status,created_at,expires_at) "
                     "VALUES(?,?,?,?,?,'pending',?,?)",
                     (user, command, json.dumps(body.get("args") or {}), str(body.get("reason", "")),
                      str(body.get("device_id", "")), db.now(), expires))
    db.execute("INSERT INTO approvals(user_id,action,detail,approved,created_at) VALUES(?,?,?,?,?)",
               (user, "android.command", redact(command), 1, db.now()))
    db.audit(user, "android.command.create", f"id={cid} device={body.get('device_id','any')}")
    return _row(db.query_one("SELECT * FROM android_commands WHERE id=?", (cid,)))

def pending(device_row):
    now = db.now()
    db.execute("UPDATE android_commands SET status='expired' WHERE status='pending' AND expires_at!='' AND expires_at<?", (now,))
    rows = db.query("SELECT * FROM android_commands WHERE status='pending' AND user_id=? AND (device_id='' OR device_id=?) ORDER BY id",
                    (device_row["user_id"], device_row["device_id"]))
    return {"commands": [{"id": r["id"], "command": r["command"], "args": json.loads(r["args"] or "{}"),
                          "reason": r["reason"], "created_at": r["created_at"], "expires_at": r["expires_at"]}
                         for r in rows]}

def submit_result(device_row, body):
    cid = body.get("id")
    row = db.query_one("SELECT * FROM android_commands WHERE id=? AND user_id=?", (cid, device_row["user_id"]))
    if not row: raise AndroidError("command_not_found", f"command {cid} not found", 404)
    status = str(body.get("status") or "done")
    if status not in ("done", "failed", "rejected"): status = "done"
    db.execute("UPDATE android_commands SET status=?,exit_code=?,output=?,finished_at=?,device_id=? WHERE id=?",
               (status, body.get("exit_code"), redact(str(body.get("output", "")))[:8000],
                str(body.get("finished_at") or db.now()), device_row["device_id"], cid))
    db.audit(device_row["user_id"], "android.result", f"id={cid} status={status} exit={body.get('exit_code')}")
    return _row(db.query_one("SELECT * FROM android_commands WHERE id=?", (cid,)))

def _row(r):
    return {"id": r["id"], "command": r["command"], "args": json.loads(r["args"] or "{}"), "reason": r["reason"],
            "device_id": r["device_id"], "status": r["status"], "exit_code": r["exit_code"],
            "output": r["output"], "created_at": r["created_at"], "expires_at": r["expires_at"],
            "finished_at": r["finished_at"]}

def status(user):
    devices = db.query("SELECT device_id,name,created_at,last_seen_at FROM android_devices WHERE user_id=?", (user,))
    commands = [_row(r) for r in db.query("SELECT * FROM android_commands WHERE user_id=? ORDER BY id DESC LIMIT 50", (user,))]
    return {"companion_connected": bool(devices), "devices": devices,
            "pending_count": sum(1 for c in commands if c["status"] == "pending"),
            "commands": commands,
            "note": "Commands run only in the Android companion app on-device after user approval; the web backend does not control the phone or Shizuku directly."}
