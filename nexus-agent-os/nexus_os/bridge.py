"""Companion bridge: pairing + command routing between web UI and the
user's own device (Desktop Companion).

Protocol (REST long-poll; same messages map 1:1 onto WebSocket frames —
see PROTOCOL.md):
  POST /api/pair            (session) -> {code, state:waiting, expires_in}
  POST /api/pair/cancel     (session) -> cancel waiting code (revoked)
  POST /api/companion/pair  {code, device_name, allowed_folders}
                            -> {device_token, device_id, state:paired}
  POST /api/devices/revoke  (session) {device_id?} -> revoke one/all
  GET  /api/companion/poll  (device token) -> {command|null}  long-poll
  POST /api/companion/result(device token) {id, ok, output}
  GET  /api/device          (session) -> status/mode
  POST /api/mode            (session) {mode: web|device}

Pairing codes and device tokens are stored ONLY as SHA-256 hashes and
never logged. Pairing lifecycle is explicit and visible to the owning
session only: waiting -> paired | expired | revoked. Codes expire in
10 minutes and are single-use; generating a new code revokes the prior
waiting one. Device tokens expire in 30 days and are revocable per
device or all at once. Commands carry a `sensitive` flag; the companion
must get local Allow/Deny before running those (terminal/python and
file write/delete always require it on the device itself).
"""
import hashlib
import json
import os
import secrets
import threading
import time
import uuid
from pathlib import Path

from .security import RateLimiter, classify_command, redact
from .tools import build_registry

PAIR_TTL = 600
DEVICE_TTL = 30 * 24 * 3600
ONLINE_WINDOW = 45  # seconds since last poll = online
REMOTE_TOOLS = ("terminal", "python_exec", "file_read", "file_write",
                "file_delete", "code_search")


def _h(token: str) -> str:
    return hashlib.sha256((token or "").encode()).hexdigest()


class Bridge:
    def __init__(self, root: Path):
        self.base = Path(root) / "users"
        self.base.mkdir(parents=True, exist_ok=True)
        self._file = self.base / "_bridge.json"
        self._lock = threading.Lock()
        self._pending = {}   # cmd_id -> {event, result, user_id}
        self._queues = {}    # user_id -> [command, ...]
        self._pair_limiter = RateLimiter(max_hits=10, window=600)

    def _load(self):
        if self._file.exists():
            data = json.loads(self._file.read_text(encoding="utf-8"))
        else:
            data = {"pairing": {}, "devices": {}}
        data.setdefault("pairing", {})
        data.setdefault("devices", {})
        # Normalize records written by older versions (no id/state).
        for rec in data["pairing"].values():
            rec.setdefault("id", uuid.uuid4().hex[:12])
            rec.setdefault("created", rec.get("expires", time.time()) - PAIR_TTL)
            rec.setdefault("state", "waiting")
        for rec in data["devices"].values():
            rec.setdefault("id", uuid.uuid4().hex[:12])
            rec.setdefault("allowed_folders", [])
            rec.setdefault("state", "paired")
        return data

    def _save(self, data):
        tmp = self._file.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, self._file)

    @staticmethod
    def _expire(data, now=None):
        """Lazily move waiting codes past TTL to `expired`. Returns dirty."""
        now = now or time.time()
        dirty = False
        for rec in data["pairing"].values():
            if rec.get("state") == "waiting" and rec.get("expires", 0) < now:
                rec["state"] = "expired"
                dirty = True
        return dirty

    @staticmethod
    def _clean_folders(folders) -> list:
        if not isinstance(folders, (list, tuple)):
            return []
        out = []
        for f in folders[:8]:
            f = "".join(c for c in str(f) if c.isprintable()).strip()[:300]
            if f and f not in out:
                out.append(redact(f))
        return out

    # -- pairing ----------------------------------------------------------
    def create_pairing_code(self, tenant) -> dict:
        code = "-".join(secrets.token_hex(2).upper() for _ in range(3))
        now = time.time()
        rec = {"id": uuid.uuid4().hex[:12], "user_id": tenant.user_id,
               "created": now, "expires": now + PAIR_TTL, "state": "waiting"}
        with self._lock:
            data = self._load()
            self._expire(data, now)
            # One live code per user: a new code revokes the old waiting one.
            for old in data["pairing"].values():
                if old["user_id"] == tenant.user_id and old["state"] == "waiting":
                    old["state"] = "revoked"
            data["pairing"][_h(code)] = rec
            # Data minimization: keep only the newest 20 records per user.
            mine = sorted((r for r in data["pairing"].values()
                           if r["user_id"] == tenant.user_id),
                          key=lambda r: r.get("created", 0), reverse=True)
            drop = {id(r) for r in mine[20:]}
            data["pairing"] = {k: v for k, v in data["pairing"].items()
                               if id(v) not in drop}
            self._save(data)
        tenant.audit("pairing_code_created")  # never the code itself
        return {"code": code, "state": "waiting", "pairing_id": rec["id"],
                "expires_in": PAIR_TTL, "expires_at": rec["expires"]}

    def cancel_pairing(self, tenant) -> dict:
        """Revoke the user's waiting code (dashboard 'إلغاء الرمز')."""
        cancelled = 0
        with self._lock:
            data = self._load()
            self._expire(data)
            for rec in data["pairing"].values():
                if rec["user_id"] == tenant.user_id and rec["state"] == "waiting":
                    rec["state"] = "revoked"
                    cancelled += 1
            self._save(data)
        if cancelled:
            tenant.audit("pairing_code_revoked")
        return {"ok": True, "cancelled": cancelled,
                "pairing": self._pairing_view(data, tenant.user_id)}

    def pair_device(self, code: str, device_name: str,
                    allowed_folders=None) -> dict:
        if not self._pair_limiter.allowed("pairing"):
            raise ValueError("too many pairing attempts — wait and retry")
        now = time.time()
        with self._lock:
            data = self._load()
            self._expire(data, now)
            rec = data["pairing"].get(_h((code or "").strip().upper()))
            if not rec or rec.get("state") != "waiting":
                self._save(data)
                self._pair_limiter.record_failure("pairing")
                raise ValueError("invalid or expired pairing code")
            token = secrets.token_urlsafe(32)
            device = {
                "id": uuid.uuid4().hex[:12], "user_id": rec["user_id"],
                "name": (device_name or "device")[:64], "created": now,
                "expires": now + DEVICE_TTL, "last_seen": now,
                "allowed_folders": self._clean_folders(allowed_folders),
                "state": "paired"}
            data["devices"][_h(token)] = device
            rec["state"] = "paired"
            rec["paired_at"] = now
            rec["device_id"] = device["id"]
            rec["device_name"] = device["name"]
            self._save(data)
        self._pair_limiter.reset("pairing")
        return {"device_token": token, "device_id": device["id"],
                "state": "paired", "expires_in": DEVICE_TTL,
                "allowed_folders": device["allowed_folders"]}

    def authenticate_device(self, token: str):
        """Device token -> user_id or None. Updates last_seen (heartbeat).
        Revoked/expired devices are refused immediately."""
        if not token:
            return None
        with self._lock:
            data = self._load()
            rec = data["devices"].get(_h(token))
            if (not rec or rec.get("state") != "paired"
                    or rec["expires"] < time.time()):
                return None
            rec["last_seen"] = time.time()
            self._save(data)
            return rec["user_id"]

    def _fail_queued(self, user_id: str):
        """After revoking the last device, queued commands fail honestly
        instead of waiting for a device that can never answer."""
        self._queues.pop(user_id, None)
        for cmd_id, slot in list(self._pending.items()):
            if slot["user_id"] == user_id:
                slot["result"] = "ERROR: device pairing revoked by owner."
                slot["event"].set()
                self._pending.pop(cmd_id, None)

    def revoke_device(self, tenant, device_id: str) -> dict:
        """Disconnect ONE of the session user's devices (isolation: a
        device_id belonging to another user is simply not found)."""
        revoked = 0
        with self._lock:
            data = self._load()
            for rec in data["devices"].values():
                if (rec["user_id"] == tenant.user_id
                        and rec.get("id") == device_id
                        and rec.get("state") == "paired"):
                    rec["state"] = "revoked"
                    rec["revoked_at"] = time.time()
                    revoked += 1
            self._save(data)
            active = any(r["user_id"] == tenant.user_id
                         and r.get("state") == "paired"
                         for r in data["devices"].values())
            if revoked and not active:
                self._fail_queued(tenant.user_id)
        if revoked:
            tenant.audit("device_revoked", {"device_id": device_id})
            if not active and tenant.mode == "device":
                tenant.set_mode("web")
        return {"ok": bool(revoked), "revoked": revoked,
                "device": self.device_status(tenant)}

    def revoke_devices(self, tenant) -> int:
        """Revoke all the user's devices + any waiting pairing code."""
        with self._lock:
            data = self._load()
            self._expire(data)
            revoked = 0
            for rec in data["devices"].values():
                if (rec["user_id"] == tenant.user_id
                        and rec.get("state") == "paired"):
                    rec["state"] = "revoked"
                    rec["revoked_at"] = time.time()
                    revoked += 1
            for rec in data["pairing"].values():
                if rec["user_id"] == tenant.user_id and rec["state"] == "waiting":
                    rec["state"] = "revoked"
            self._save(data)
            if revoked:
                self._fail_queued(tenant.user_id)
        tenant.audit("devices_revoked")
        if tenant.mode == "device":
            tenant.set_mode("web")
        return revoked

    @staticmethod
    def _pairing_view(data, user_id: str):
        """Latest pairing record for THIS user, secret-free."""
        mine = [r for r in data["pairing"].values() if r["user_id"] == user_id]
        if not mine:
            return None
        rec = max(mine, key=lambda r: r.get("created", 0))
        return {"id": rec.get("id"), "state": rec.get("state", "waiting"),
                "created": rec.get("created"), "expires_at": rec.get("expires"),
                "expires_in": max(0, int(rec.get("expires", 0) - time.time()))
                if rec.get("state") == "waiting" else 0,
                "device_id": rec.get("device_id"),
                "device_name": rec.get("device_name")}

    def device_status(self, tenant) -> dict:
        with self._lock:
            data = self._load()
            if self._expire(data):
                self._save(data)
        now = time.time()
        devices = []
        for d in data["devices"].values():
            if d["user_id"] != tenant.user_id:
                continue
            active = d.get("state") == "paired" and d["expires"] > now
            devices.append({
                "id": d.get("id"), "name": d["name"],
                "state": d.get("state", "paired") if d["expires"] > now
                         else "expired",
                "online": bool(active
                               and now - d.get("last_seen", 0) < ONLINE_WINDOW),
                "last_seen": d.get("last_seen", 0),
                "expires_at": d.get("expires"),
                "allowed_folders": d.get("allowed_folders", [])})
        devices.sort(key=lambda d: d["last_seen"], reverse=True)
        return {"mode": tenant.mode,
                "online": any(d["online"] for d in devices),
                "pairing": self._pairing_view(data, tenant.user_id),
                "approval_policy": "Allow/Deny محلي على الجهاز قبل الطرفية/"
                                   "بايثون وكتابة/حذف الملفات",
                "devices": devices}

    # -- command routing ----------------------------------------------------
    def enqueue_and_wait(self, tenant, tool: str, args: dict,
                         timeout: int = 120) -> str:
        if not self.device_status(tenant)["online"]:
            return ("ERROR: وضع التحكم بالجهاز مفعّل لكن الجهاز المرافق غير "
                    "متصل. شغّل العميل المرافق أو ارجع لوضع المتصفح.")
        sensitive = tool in ("file_write", "file_delete", "python_exec") or (
            tool == "terminal" and
            classify_command(str(args.get("command", ""))) != "safe")
        cmd = {"id": uuid.uuid4().hex, "tool": tool, "args": args,
               "sensitive": sensitive, "ts": time.time()}
        slot = {"event": threading.Event(), "result": None,
                "user_id": tenant.user_id}
        with self._lock:
            self._pending[cmd["id"]] = slot
            self._queues.setdefault(tenant.user_id, []).append(cmd)
        tenant.audit("device_command", {"tool": tool, "sensitive": sensitive})
        if not slot["event"].wait(timeout):
            with self._lock:
                self._pending.pop(cmd["id"], None)
            return "ERROR: device did not answer in time (timeout)."
        return redact(str(slot["result"]))

    def poll(self, user_id: str, wait: int = 25):
        """Companion long-poll: next queued command for this user or None."""
        deadline = time.time() + max(0, min(wait, 30))
        while True:
            with self._lock:
                queue = self._queues.get(user_id) or []
                if queue:
                    return queue.pop(0)
            if time.time() >= deadline:
                return None
            time.sleep(0.2)

    def submit_result(self, user_id: str, cmd_id: str, ok: bool, output: str):
        with self._lock:
            slot = self._pending.pop(cmd_id, None)
        if not slot or slot["user_id"] != user_id:
            raise ValueError("unknown command for this device")
        slot["result"] = output if ok else f"ERROR: {output}"
        slot["event"].set()
        return True


def build_tenant_registry(tenant, bridge: Bridge):
    """Web Mode: server sandbox. Device Mode: terminal/files route to the
    user's companion; everything else (calculator/web) stays server-side.
    No silent fallback: device mode + offline device = honest error."""
    # Web Mode jail: bubblewrap sandbox, sensitive tiers denied outright.
    reg = build_registry(tenant.workspace, sandbox=True)
    local = {name: reg.tools[name].func for name in REMOTE_TOOLS}

    def routed(name):
        def _run(**kwargs):
            if tenant.mode == "device":
                return bridge.enqueue_and_wait(tenant, name, kwargs)
            return local[name](**kwargs)
        return _run

    for name in REMOTE_TOOLS:
        reg.tools[name].func = routed(name)
    return reg
