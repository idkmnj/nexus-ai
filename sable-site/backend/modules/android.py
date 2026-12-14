"""Sable Android companion contract, hardened.

Web/backend never controls the phone directly (no web Shizuku claim):
a command becomes a pending row only after (1) explicit visible approval
-- in multi-user auth mode a server-bound single-use token, enforced in
server.py -- and (2) the allowlist policy below. The companion polls,
shows the command on-device, executes locally, posts the result back.

Policy: companion verbs (get_battery, open_app, ...) and a small set of
read-only shell forms (getprop, dumpsys battery, pm list packages, ...)
are allowed; everything else is refused, including shell metacharacters,
destructive/admin commands (rm, reboot, pm uninstall, settings put,
input, am, cmd, su, ...), and privacy-sensitive reads (location,
clipboard, screenshot, contacts/SMS stores). There is no allow-all mode.

At rest, command/args/reason/output are sealed per user (vault purpose
"android"); approvals/audit store only a SHA-256 fingerprint of the
command, never its text. Pairing token: shown once, stored as SHA-256
hash, compared in constant time. Results are accepted only for pending
commands bound to that device (no replay/overwrite)."""
import hashlib, hmac, json, re, secrets, shlex
from datetime import datetime, timedelta, timezone
from . import db
from .security import redact, encrypt, decrypt

COMMAND_TTL_MINUTES = 10
MAX_PENDING_PER_USER = 20
MAX_COMMAND_CHARS = 200

ALLOWED_VERBS = {
    "get_battery", "get_device_info", "get_storage", "get_network_info",
    "list_apps", "open_app", "toast", "vibrate", "flashlight",
    "set_volume", "media_control", "lock_screen", "wake_screen",
}
# Explicitly named so refusals are explainable; anything not allowlisted
# is refused anyway (default-deny).
BLOCKED_TOKENS = {
    "rm", "reboot", "shutdown", "poweroff", "su", "sudo", "mount",
    "umount", "dd", "mkfs", "chmod", "chown", "kill", "killall", "input",
    "am", "cmd", "svc", "setprop", "appops", "deviceidle", "monkey",
    "screencap", "screenrecord", "content", "sqlite3", "curl", "wget",
    "nc", "netcat", "ssh", "telnet", "ping", "iptables", "pm-uninstall",
}
_SHELL_META = (";", "&", "|", ">", "<", "`", "$(", "${", "\n", "\r", "\\")
_PACKAGE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)+$")
_PROP_RE = re.compile(r"^[A-Za-z0-9._\-]{1,64}$")


class AndroidError(Exception):
    def __init__(self, code, message, status=400):
        super().__init__(message); self.code, self.status = code, status


def _hash(token):
    return hashlib.sha256(str(token).encode()).hexdigest()


def _fingerprint(command):
    return "sha256:" + hashlib.sha256(command.encode()).hexdigest()[:16]


def _seal(user, column, text):
    return encrypt(user, "android", text, column)


def _open(user, column, value):
    return decrypt(user, "android", value or "", column)


def _validate_args(args):
    if args is None:
        return {}
    if not isinstance(args, dict) or len(args) > 10:
        raise AndroidError("command_blocked", "args must be an object of at most 10 entries", 403)
    clean = {}
    for k, v in args.items():
        k = str(k)[:32]
        if k in ("package", "app") and not _PACKAGE_RE.match(str(v)):
            raise AndroidError("command_blocked", f"invalid package name in args.{k}", 403)
        if isinstance(v, bool) or isinstance(v, int):
            clean[k] = v
        elif isinstance(v, str) and len(v) <= 200 and not any(c in v for c in "\n\r\x00"):
            clean[k] = v
        else:
            raise AndroidError("command_blocked",
                               f"args.{k} must be a short string, int or bool", 403)
    return clean


def validate_command(command, args=None):
    """Default-deny allowlist. Returns (command, clean_args) or raises
    AndroidError('command_blocked')."""
    command = str(command or "").strip()
    if not command:
        raise AndroidError("command_required", "command required")
    if len(command) > MAX_COMMAND_CHARS:
        raise AndroidError("command_blocked",
                           f"command too long (max {MAX_COMMAND_CHARS} chars)", 403)
    if any(m in command for m in _SHELL_META):
        raise AndroidError("command_blocked",
                           "shell operators/metacharacters are blocked", 403)
    clean_args = _validate_args(args)
    if command in ALLOWED_VERBS:
        if command == "open_app" and not _PACKAGE_RE.match(
                str(clean_args.get("package") or clean_args.get("app") or "")):
            raise AndroidError("command_blocked",
                               "open_app needs args.package (a package name)", 403)
        return command, clean_args
    try:
        parts = shlex.split(command)
    except ValueError:
        raise AndroidError("command_blocked", "unparseable command", 403)
    if not parts:
        raise AndroidError("command_required", "command required")
    prog, rest = parts[0].split("/")[-1], parts[1:]
    if prog in BLOCKED_TOKENS:
        raise AndroidError("command_blocked", f"'{prog}' is blocked on-device", 403)
    ok = (
        (prog == "getprop" and len(rest) <= 1
         and all(_PROP_RE.match(a) for a in rest))
        or (prog == "dumpsys" and rest in (["battery"], ["meminfo"], ["cpuinfo"]))
        or (prog == "df" and all(a in ("-h", "-k") or a.startswith("/storage")
                                 or a.startswith("/sdcard") for a in rest)
            and len(rest) <= 2)
        or (prog == "uname" and rest in ([], ["-a"], ["-r"], ["-m"]))
        or (prog == "id" and not rest)
        or (prog == "date" and not rest)
        or (prog == "uptime" and not rest)
        or (prog == "pm" and rest in (["list", "packages"],
                                       ["list", "packages", "-3"]))
        or (prog == "settings" and len(rest) == 3 and rest[0] == "get"
            and rest[1] in ("system", "secure", "global")
            and _PROP_RE.match(rest[2]))
        or (prog == "wm" and rest in (["size"], ["density"]))
        or (prog == "cat" and rest in (["/proc/meminfo"], ["/proc/cpuinfo"],
                                        ["/proc/uptime"]))
        or (prog == "ls" and len(rest) <= 1 and all(
            a == "/sdcard" or a.startswith("/sdcard/") for a in rest)
            and ".." not in command)
    )
    if not ok:
        raise AndroidError(
            "command_blocked",
            f"command not in the device allowlist (verbs: "
            f"{sorted(ALLOWED_VERBS)}; read-only shell: getprop, "
            f"dumpsys battery/meminfo/cpuinfo, df, uname, id, date, uptime, "
            f"pm list packages, settings get, wm size/density, "
            f"cat /proc/{{meminfo,cpuinfo,uptime}}, ls /sdcard)", 403)
    return command, clean_args


def register(user, body):
    device_id = str(body.get("device_id") or "").strip()[:128]
    if not device_id or not re.fullmatch(r"[A-Za-z0-9._\-]{1,128}", device_id):
        raise AndroidError("device_id_required",
                           "device_id required (letters, digits, . _ -)")
    existing = db.query_one("SELECT user_id FROM android_devices WHERE device_id=?",
                            (device_id,))
    if existing and existing["user_id"] != user:
        # Re-registering someone else's device_id must not steal pairing.
        db.audit(user, "android.register_hijack_blocked", f"device={device_id}")
        raise AndroidError("device_taken",
                           "This device_id is already paired to another account.", 409)
    token = secrets.token_urlsafe(32)
    db.execute("INSERT INTO android_devices(device_id,user_id,name,token_hash,created_at,last_seen_at) VALUES(?,?,?,?,?,?) "
               "ON CONFLICT(device_id) DO UPDATE SET user_id=excluded.user_id,name=excluded.name,token_hash=excluded.token_hash,last_seen_at=excluded.last_seen_at",
               (device_id, user, str(body.get("name", ""))[:80], _hash(token),
                db.now(), db.now()))
    db.audit(user, "android.register", f"device={device_id}")
    return {"device_id": device_id, "pairing_token": token,
            "note": "Store this pairing token in the companion app only; it is shown once and stored hashed on the backend."}


def authenticate(device_id, bearer):
    if not device_id:
        raise AndroidError("device_id_required",
                           "X-Device-Id header or device_id required", 401)
    row = db.query_one("SELECT * FROM android_devices WHERE device_id=?", (device_id,))
    if not row:
        raise AndroidError("pairing_required",
                           "Device not registered: POST /api/android/register first", 401)
    if not bearer or not hmac.compare_digest(_hash(bearer), row["token_hash"]):
        raise AndroidError("bad_pairing_token",
                           "Invalid or missing Bearer pairing token", 401)
    db.execute("UPDATE android_devices SET last_seen_at=? WHERE device_id=?",
               (db.now(), device_id))
    return row


def create_command(user, body):
    raw_command = str(body.get("command") or "").strip()
    if not body.get("approved"):
        db.execute("INSERT INTO approvals(user_id,action,detail,approved,created_at) VALUES(?,?,?,?,?)",
                   (user, "android.command", _fingerprint(raw_command), 0, db.now()))
        raise AndroidError("approval_required",
                           "Android command needs explicit user approval (approved=true)", 403)
    command, args = validate_command(raw_command, body.get("args"))
    pending_n = db.query_one(
        "SELECT COUNT(*) c FROM android_commands WHERE user_id=? AND status='pending'",
        (user,))
    if pending_n and pending_n["c"] >= MAX_PENDING_PER_USER:
        raise AndroidError("too_many_pending",
                           f"max {MAX_PENDING_PER_USER} pending device commands", 429)
    device_id = str(body.get("device_id", ""))[:128]
    if device_id:
        dev = db.query_one("SELECT user_id FROM android_devices WHERE device_id=?",
                           (device_id,))
        if not dev or dev["user_id"] != user:
            raise AndroidError("device_not_yours",
                               "device_id is not paired to your account", 403)
    expires = (datetime.now(timezone.utc)
               + timedelta(minutes=COMMAND_TTL_MINUTES)).isoformat()
    cid = db.execute(
        "INSERT INTO android_commands(user_id,command,args,reason,device_id,status,created_at,expires_at) "
        "VALUES(?,?,?,?,?,'pending',?,?)",
        (user, _seal(user, "command", command),
         _seal(user, "args", json.dumps(args)),
         _seal(user, "reason", str(body.get("reason", ""))[:300]),
         device_id, db.now(), expires))
    db.execute("INSERT INTO approvals(user_id,action,detail,approved,created_at) VALUES(?,?,?,?,?)",
               (user, "android.command", _fingerprint(command), 1, db.now()))
    db.audit(user, "android.command.create",
             f"id={cid} device={device_id or 'any'} cmd={_fingerprint(command)}")
    return _row(db.query_one("SELECT * FROM android_commands WHERE id=?", (cid,)))


def pending(device_row):
    db.execute("UPDATE android_commands SET status='expired' WHERE status='pending' AND expires_at!='' AND expires_at<?",
               (db.now(),))
    rows = db.query("SELECT * FROM android_commands WHERE status='pending' AND user_id=? AND (device_id='' OR device_id=?) ORDER BY id LIMIT ?",
                    (device_row["user_id"], device_row["device_id"],
                     MAX_PENDING_PER_USER))
    return {"commands": [_row(r) for r in rows]}


def submit_result(device_row, body):
    cid = body.get("id")
    row = db.query_one("SELECT * FROM android_commands WHERE id=? AND user_id=?",
                       (cid, device_row["user_id"]))
    if not row:
        raise AndroidError("command_not_found", f"command {cid} not found", 404)
    if row["status"] != "pending":
        raise AndroidError("command_not_pending",
                           "result already recorded or command expired; "
                           "results cannot be replayed/overwritten", 409)
    if row["device_id"] and row["device_id"] != device_row["device_id"]:
        raise AndroidError("device_mismatch",
                           "command was bound to a different device", 403)
    status = str(body.get("status") or "done")
    if status not in ("done", "failed", "rejected", "executed", "expired"):
        status = "done"
    if status == "executed":
        status = "done"
    try:
        exit_code = int(body.get("exit_code")) if body.get("exit_code") is not None else None
    except (TypeError, ValueError):
        exit_code = None
    user = device_row["user_id"]
    db.execute("UPDATE android_commands SET status=?,exit_code=?,output=?,finished_at=?,device_id=? WHERE id=? AND status='pending'",
               (status, exit_code,
                _seal(user, "output", redact(str(body.get("output", "")))[:8000]),
                str(body.get("finished_at") or db.now())[:64],
                device_row["device_id"], cid))
    db.audit(user, "android.result", f"id={cid} status={status} exit={exit_code}")
    return _row(db.query_one("SELECT * FROM android_commands WHERE id=?", (cid,)))


def _row(r):
    user = r["user_id"]
    try:
        args = json.loads(_open(user, "args", r["args"]) or "{}")
    except json.JSONDecodeError:
        args = {}
    return {"id": r["id"], "command": _open(user, "command", r["command"]),
            "args": args, "reason": _open(user, "reason", r["reason"]),
            "device_id": r["device_id"], "status": r["status"],
            "exit_code": r["exit_code"],
            "output": _open(user, "output", r["output"]),
            "created_at": r["created_at"], "expires_at": r["expires_at"],
            "finished_at": r["finished_at"]}


def status(user):
    devices = db.query("SELECT device_id,name,created_at,last_seen_at FROM android_devices WHERE user_id=?",
                       (user,))
    commands = [_row(r) for r in db.query(
        "SELECT * FROM android_commands WHERE user_id=? ORDER BY id DESC LIMIT 50",
        (user,))]
    return {"companion_connected": bool(devices), "devices": devices,
            "pending_count": sum(1 for c in commands if c["status"] == "pending"),
            "commands": commands,
            "note": "Commands run only in the Android companion app on-device after user approval; the web backend does not control the phone or Shizuku directly."}
