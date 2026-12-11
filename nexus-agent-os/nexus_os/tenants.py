"""Multi-tenant isolation: each user gets users/<user_id>/ with own
SOUL/MEMORY/USER, SQLite sessions, skills/, workspace sandbox, .env
(API keys), cron, audit log and execution mode.

Auth: scrypt password hashes (legacy PBKDF2 records verify once
and are rehashed to scrypt on login); session tokens are random,
stored only as SHA-256 hashes with expiry. Nothing cross-tenant: every
path is derived from the authenticated user_id, never from client input.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import uuid
from pathlib import Path

from .config import Config, load_env
from .memory import Memory
from .profiles import DEFAULT_SOUL
from .scheduler import CronScheduler
from .security import RateLimiter, redact
from .skills import SkillManager
from .vault import encrypt_env_file

_USERNAME = re.compile(r"^[A-Za-z0-9_.\-]{3,32}$")
SESSION_TTL = 7 * 24 * 3600


# scrypt work factors (memory-hard; ~32 MiB, well under free-host RAM).
_SCRYPT = {"n": 32768, "r": 8, "p": 1, "dklen": 32,
           "maxmem": 64 * 1024 * 1024}


def _hash_pw(password: str, salt: bytes) -> str:
    """Self-describing scrypt record: scrypt$n$r$p$salt_hex$hash_hex."""
    digest = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return (f"scrypt${_SCRYPT['n']}${_SCRYPT['r']}${_SCRYPT['p']}$"
            f"{salt.hex()}${digest.hex()}")


def _verify_pw(password: str, rec: dict) -> bool:
    stored = str(rec.get("pw", ""))
    if stored.startswith("scrypt$"):
        try:
            _, n, r, p_, salt_hex, hash_hex = stored.split("$")
            # Bound parsed work factors: a tampered registry must not
            # turn login into a memory/CPU DoS.
            n, r, p_ = int(n), int(r), int(p_)
            if not (1024 <= n <= 262144 and n & (n - 1) == 0
                    and 1 <= r <= 16 and 1 <= p_ <= 4):
                return False
            digest = hashlib.scrypt(
                password.encode(), salt=bytes.fromhex(salt_hex),
                n=n, r=r, p=p_, dklen=len(bytes.fromhex(hash_hex)),
                maxmem=256 * 1024 * 1024)
            return hmac.compare_digest(digest.hex(), hash_hex)
        except (ValueError, MemoryError):
            return False
    # Legacy PBKDF2-HMAC-SHA256 (bare hex + separate salt field):
    # verify once; caller rehashes to scrypt on success.
    try:
        legacy = hashlib.pbkdf2_hmac(
            "sha256", password.encode(),
            bytes.fromhex(rec.get("salt", "")), 200_000).hex()
    except ValueError:
        return False
    return hmac.compare_digest(legacy, stored)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Tenant:
    """One isolated user space. All state lives under users/<user_id>/."""

    def __init__(self, root: Path, user_id: str, username: str):
        self.user_id = user_id
        self.username = username
        self.dir = Path(root) / "users" / user_id
        self.workspace = self.dir / "workspace"  # Web-Mode server sandbox
        self.workspace.mkdir(parents=True, exist_ok=True)
        for d in (self.dir, self.workspace):
            try:
                os.chmod(d, 0o700)
            except OSError:
                pass
        encrypt_env_file(self.dir / ".env")  # migrate plaintext keys
        self.memory = Memory(self.dir)
        if not self.memory.soul.read().strip():
            self.memory.soul.write(DEFAULT_SOUL)
        self.skills = SkillManager(self.dir / "skills")
        self.scheduler = CronScheduler(self.dir / "cron.json")
        # Per-user config: shared config.yaml defaults, OWN .env only.
        # os.environ is deliberately excluded so one user's keys (or the
        # server's) can never leak into another tenant.
        self.config = Config(Path(root))
        self.config.root = self.dir
        self.config.env = load_env(self.dir / ".env")
        self._mode_file = self.dir / "mode.json"

    # -- execution mode: "web" (server sandbox) | "device" (companion) --
    @property
    def mode(self) -> str:
        try:
            mode = json.loads(self._mode_file.read_text(encoding="utf-8")).get("mode")
        except (OSError, json.JSONDecodeError):
            mode = None
        return mode if mode in ("web", "device") else "web"

    def set_mode(self, mode: str) -> str:
        if mode not in ("web", "device"):
            raise ValueError("mode must be 'web' or 'device'")
        self._mode_file.write_text(json.dumps({"mode": mode}), encoding="utf-8")
        self.audit("mode_change", {"mode": mode})
        return mode

    def audit(self, event: str, detail=None):
        """Append-only audit, secrets redacted, capped (data minimization:
        last ~1000 entries kept, older rotated away)."""
        entry = {"ts": time.time(), "user": self.user_id, "event": event,
                 "detail": redact(json.dumps(detail or {}, ensure_ascii=False))}
        path = self.dir / "audit.jsonl"
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        try:
            if path.stat().st_size > 512_000:
                lines = path.read_text(encoding="utf-8").splitlines()[-1000:]
                path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            os.chmod(path, 0o600)
        except OSError:
            pass

    def audit_tail(self, n=50):
        path = self.dir / "audit.jsonl"
        if not path.exists():
            return []
        lines = path.read_text(encoding="utf-8").splitlines()[-n:]
        return [json.loads(x) for x in lines if x.strip()]


class TenantStore:
    """User registry + sessions, persisted in users/_registry.json (600)."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.base = self.root / "users"
        self.base.mkdir(parents=True, exist_ok=True)
        self._file = self.base / "_registry.json"
        self._tenants = {}
        self._login_limiter = RateLimiter(max_hits=10, window=600)
        # Registry load->save must be atomic across handler threads:
        # without this, concurrent login/logout/register could lose
        # updates or resurrect a revoked session.
        self._lock = threading.RLock()

    def _load(self) -> dict:
        if self._file.exists():
            return json.loads(self._file.read_text(encoding="utf-8"))
        return {"users": {}, "sessions": {}}

    def _save(self, data: dict):
        tmp = self._file.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, self._file)

    def _register_locked(self, username: str, password: str,
                         email: str = "", display_name: str = "") -> Tenant:
        username = (username or "").strip()
        email = (email or "").strip().lower()
        display_name = (display_name or "").strip()[:80]
        if email:
            if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or len(email) > 254:
                raise ValueError("invalid email")
            if not username:
                base = re.sub(r"[^A-Za-z0-9_.-]", "_", email.split("@")[0])[:24] or "user"
                if len(base) < 3: base = (base + "_user")[:24]
                username = base
        if not _USERNAME.match(username):
            raise ValueError("username: 3-32 chars [A-Za-z0-9_.-]")
        if len(password or "") > 256:
            raise ValueError("password too long")
        if len(password or "") < 8:
            raise ValueError("password must be at least 8 characters")
        data = self._load()
        if email and any((u.get("email") or "").lower() == email
                         for u in data["users"].values()):
            raise ValueError("email already registered")
        if any(u["username"].lower() == username.lower()
               for u in data["users"].values()):
            if not email:
                raise ValueError("username already taken")
            for _ in range(20):
                cand = f"{username[:24]}_{secrets.token_hex(2)}"
                if not any(u["username"].lower() == cand.lower()
                           for u in data["users"].values()):
                    username = cand; break
            else:
                raise ValueError("username already taken")
        user_id = "u_" + uuid.uuid4().hex[:16]
        salt = secrets.token_bytes(16)
        data["users"][user_id] = {
            "username": username, "email": email,
            "display_name": display_name or username,
            "salt": salt.hex(),
            "pw": _hash_pw(password, salt), "created": time.time()}
        self._save(data)
        tenant = self._tenant_locked(user_id)
        tenant.audit("register")
        return tenant

    def _login_locked(self, username: str, password: str,
                      ip: str = "") -> str:
        """Returns a session token (only its hash is stored).
        Rate-limited per username; unknown users cost the same scrypt
        work as known ones (no timing enumeration)."""
        uname = (username or "").strip().lower()
        # Limit per (username, ip): an attacker cannot lock the victim
        # out from everywhere, guessing stays capped per source.
        limit_key = f"{uname}|{ip or 'unknown'}"
        if not self._login_limiter.allowed(limit_key):
            raise ValueError("too many login attempts — wait and retry")
        data = self._load()
        user_id = next((uid for uid, u in data["users"].items()
                        if u["username"].lower() == uname
                        or (u.get("email") or "").lower() == uname), None)
        if not user_id:
            _hash_pw(password or "", b"\x00" * 16)  # timing equalizer
            self._login_limiter.record_failure(limit_key)
            raise ValueError("invalid credentials")
        rec = data["users"][user_id]
        if not _verify_pw(password or "", rec):
            self._login_limiter.record_failure(limit_key)
            raise ValueError("invalid credentials")
        if not str(rec.get("pw", "")).startswith("scrypt$"):
            # Transparent upgrade: legacy PBKDF2 -> scrypt, fresh salt.
            salt = secrets.token_bytes(16)
            rec["salt"] = salt.hex()
            rec["pw"] = _hash_pw(password or "", salt)
        self._login_limiter.reset(limit_key)
        now = time.time()
        data["sessions"] = {k: v for k, v in data["sessions"].items()
                            if v["expires"] > now}  # prune expired
        token = secrets.token_urlsafe(32)  # fresh token: no fixation
        data["sessions"][_token_hash(token)] = {
            "user_id": user_id, "expires": now + SESSION_TTL}
        self._save(data)
        self._tenant_locked(user_id).audit("login")
        return token

    def _logout_locked(self, token: str):
        data = self._load()
        data["sessions"].pop(_token_hash(token or ""), None)
        self._save(data)

    def _authenticate_locked(self, token: str):
        """Session token -> Tenant or None (expired sessions are dropped)."""
        if not token:
            return None
        data = self._load()
        sess = data["sessions"].get(_token_hash(token))
        if not sess:
            return None
        if sess["expires"] < time.time():
            data["sessions"].pop(_token_hash(token), None)
            self._save(data)
            return None
        return self._tenant_locked(sess["user_id"])

    def _tenant_locked(self, user_id: str) -> Tenant:
        if user_id not in self._tenants:
            rec = self._load()["users"].get(user_id)
            if not rec:
                raise KeyError(f"unknown user {user_id}")
            t = Tenant(self.root, user_id, rec["username"])
            t.email = rec.get("email", "")
            t.display_name = rec.get("display_name", rec["username"])
            self._tenants[user_id] = t
        return self._tenants[user_id]

    # Public entry points: registry access serialized (see _lock).
    def register(self, username, password, email="", display_name=""):
        with self._lock:
            return self._register_locked(username, password, email, display_name)

    def login(self, username, password, ip=""):
        with self._lock:
            return self._login_locked(username, password, ip)

    def logout(self, token):
        with self._lock:
            return self._logout_locked(token)

    def authenticate(self, token):
        with self._lock:
            return self._authenticate_locked(token)

    def tenant(self, user_id):
        with self._lock:
            return self._tenant_locked(user_id)

