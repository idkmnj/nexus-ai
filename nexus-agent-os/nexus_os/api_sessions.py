"""Per-API-config conversation binding + restore prompt after quota.

Each API configuration/key the user uses is bound to THEIR OWN
conversation/memory record (inside their isolated user dir only):
fingerprint = hash(provider + base_url + model + hash(key)) — the key
itself is never stored, shown, or logged. When that config's quota
ends / it stops (402/429/5xx) and the user switches model, the system
asks before carrying context over:

    «هل تريد استرجاع بيانات محادثة الـ API الخاصة بك؟»

Confirm -> the new model continues the same isolated session (history
injected from the owner's own archive). Decline -> a fresh session.
Nothing crosses users: the store lives in users/<id>/ (600) and every
lookup derives from the authenticated owner.
"""
import hashlib
import json
import os
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlparse

RESTORE_PROMPT = "هل تريد استرجاع بيانات محادثة الـ API الخاصة بك؟"


def fingerprint(cfg) -> str:
    key_hash = hashlib.sha256(
        (getattr(cfg, "api_key", "") or "keyless").encode()).hexdigest()
    raw = "|".join([getattr(cfg, "name", ""), getattr(cfg, "base_url", ""),
                    getattr(cfg, "model", ""), key_hash])
    return hashlib.sha256(raw.encode()).hexdigest()[:24]


class ApiSessionStore:
    """users/<id>/api_sessions.json — bindings + pending restore."""

    def __init__(self, user_dir: Path):
        self.dir = Path(user_dir)
        self._file = self.dir / "api_sessions.json"
        self._lock = threading.Lock()

    def _load(self) -> dict:
        try:
            data = json.loads(self._file.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _save(self, data: dict):
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self._file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False),
                       encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, self._file)
        os.chmod(self._file, 0o600)

    @staticmethod
    def _public(rec: dict) -> dict:
        # No key, no full base URL — host only.
        return {"fingerprint": rec.get("fingerprint", ""),
                "provider": rec.get("provider", ""),
                "model": rec.get("model", ""),
                "base_host": rec.get("base_host", ""),
                "session": rec.get("session", ""),
                "turns": rec.get("turns", 0),
                "updated": rec.get("updated"),
                "last_status": rec.get("last_status", "ok")}

    def bind(self, cfg, session: str, status: str = "ok") -> dict:
        fp = fingerprint(cfg)
        with self._lock:
            data = self._load()
            records = data.setdefault("records", {})
            rec = records.get(fp, {"fingerprint": fp, "turns": 0})
            rec.update({
                "provider": getattr(cfg, "name", ""),
                "model": getattr(cfg, "model", ""),
                "base_host": urlparse(
                    getattr(cfg, "base_url", "") or "").netloc,
                "session": session, "updated": int(time.time()),
                "last_status": status})
            rec["turns"] = int(rec.get("turns", 0)) + 1
            records[fp] = rec
            self._save(data)
            return self._public(rec)

    def bound_session(self, cfg):
        rec = self._load().get("records", {}).get(fingerprint(cfg))
        return rec.get("session") if rec else None

    def mark_quota_stopped(self, cfg, session: str, reason: str) -> dict:
        """Quota ended / config stopped: arm the restore prompt."""
        self.bind(cfg, session, status=reason or "quota")
        pending = {"from_fingerprint": fingerprint(cfg),
                   "from_provider": getattr(cfg, "name", ""),
                   "from_model": getattr(cfg, "model", ""),
                   "session": session, "reason": reason or "quota",
                   "at": int(time.time()), "prompt": RESTORE_PROMPT}
        with self._lock:
            data = self._load()
            data["pending_restore"] = pending
            self._save(data)
        return pending

    def pending_restore(self):
        return self._load().get("pending_restore")

    def resolve_restore(self, restore: bool, cfg=None) -> dict:
        """Confirm restore (same isolated session) or start new."""
        with self._lock:
            data = self._load()
            pending = data.pop("pending_restore", None)
            self._save(data)
        if not pending:
            return {"restored": False, "session": None, "pending": None}
        session = pending["session"] if restore else f"api-{uuid.uuid4().hex[:8]}"
        if cfg is not None:
            self.bind(cfg, session,
                      status="restored" if restore else "new-session")
        return {"restored": bool(restore), "session": session,
                "pending": pending}

    def public(self) -> dict:
        data = self._load()
        return {"records": [self._public(r) for r in
                            data.get("records", {}).values()],
                "pending_restore": data.get("pending_restore"),
                "restore_prompt": RESTORE_PROMPT}
