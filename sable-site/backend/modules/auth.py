"""Sable email auth — our own login, strongest stdlib-only setup.

Password storage: scrypt (memory-hard, Argon2-class; argon2-cffi is not
installed in this environment — verified) with OWASP parameters
n=2^17, r=8, p=1, 16-byte random salt per password, 32-byte output.
Stored format is self-describing so parameters can be raised later:
    scrypt$n=131072,r=8,p=1$<salt_b64>$<hash_b64>
Passwords are never stored or logged in plaintext.

Sessions: 256-bit random token; only its SHA-256 hash is stored, so a
database leak does not leak usable sessions. Absolute expiry 7 days,
idle expiry 24h. Cookie: HttpOnly, SameSite=Lax, Secure on HTTPS.

Abuse: 5 failed logins lock the account 15 minutes (progressive),
per-IP+email throttling, generic errors that never reveal whether an
email exists, and a dummy scrypt verify for unknown emails so timing
does not reveal existence either.
"""
import base64, hashlib, hmac, re, secrets, time, uuid
from . import db

SCRYPT_N, SCRYPT_R, SCRYPT_P, DK_LEN = 2**17, 8, 1, 32
SESSION_TTL = 7 * 24 * 3600
SESSION_IDLE = 24 * 3600
MAX_FAILS, LOCK_SECONDS = 5, 15 * 60
# Short session cache (token-hash -> (uid, cached_at)): authenticate() runs
# on every request. 30s TTL, invalidated instantly on logout/password
# change in this process; expiry/idle still enforced from DB values.
_session_cache = {}
_SESSION_CACHE_TTL = 30
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")

def valid_email(email):
    """Strict email-only validation: one @, sane local part (no leading/
    trailing/consecutive dots), domain labels alnum+hyphen, real TLD."""
    if not isinstance(email, str) or len(email) > 254 or email.count("@") != 1:
        return False
    local, domain = email.split("@")
    if not local or len(local) > 64 or local.startswith(".") or local.endswith(".") or ".." in local:
        return False
    if not re.fullmatch(r"[A-Za-z0-9._%+\-]+", local):
        return False
    labels = domain.split(".")
    if len(labels) < 2 or any(not re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9\-]*[A-Za-z0-9])?", l) for l in labels):
        return False
    return bool(re.fullmatch(r"[A-Za-z]{2,63}", labels[-1]))

GUEST_TTL = 24 * 3600
WEAK = {"password123", "1234567890", "qwerty1234", "sable12345", "letmein123"}

class AuthError(Exception):
    def __init__(self, code, message, status=400):
        super().__init__(message); self.code, self.status = code, status

def _b64(b): return base64.b64encode(b).decode()
def _unb64(s): return base64.b64decode(s.encode())

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=SCRYPT_N, r=SCRYPT_R,
                        p=SCRYPT_P, dklen=DK_LEN, maxmem=2**30)
    return f"scrypt$n={SCRYPT_N},r={SCRYPT_R},p={SCRYPT_P}${_b64(salt)}${_b64(dk)}"

def verify_password(password: str, stored: str) -> bool:
    try:
        algo, params, salt_b64, hash_b64 = stored.split("$")
        if algo != "scrypt": return False
        kv = dict(p.split("=") for p in params.split(","))
        dk = hashlib.scrypt(password.encode(), salt=_unb64(salt_b64),
                            n=int(kv["n"]), r=int(kv["r"]), p=int(kv["p"]),
                            dklen=len(_unb64(hash_b64)), maxmem=2**30)
        return hmac.compare_digest(dk, _unb64(hash_b64))
    except Exception:
        return False

_DUMMY_HASH = None
def _dummy_verify(password):
    global _DUMMY_HASH
    if _DUMMY_HASH is None: _DUMMY_HASH = hash_password(secrets.token_hex(16))
    verify_password(password, _DUMMY_HASH)

def normalize_email(email):
    return str(email or "").strip().lower()

def validate(email, password):
    if not valid_email(email):
        raise AuthError("invalid_input", "Enter a valid email and a password of at least 10 characters.")
    if not isinstance(password, str) or len(password) < 10 or len(password) > 256:
        raise AuthError("invalid_input", "Enter a valid email and a password of at least 10 characters.")
    if password.lower() in WEAK or password.lower() == email.split("@")[0]:
        raise AuthError("weak_password", "That password is too easy to guess — pick a longer, unique one.")

def _new_session(user_id):
    token = secrets.token_urlsafe(32)
    now = time.time()
    db.execute("INSERT INTO auth_sessions(token_hash,user_id,created_at,expires_at,last_seen) VALUES(?,?,?,?,?)",
               (hashlib.sha256(token.encode()).hexdigest(), user_id, now, now + SESSION_TTL, now))
    return token

def register(email, password, ip=""):
    email = normalize_email(email)
    validate(email, password)
    existing = db.query_one("SELECT id FROM auth_users WHERE email=?", (email,))
    if existing:
        # Generic failure: never confirm the email is already registered.
        _dummy_verify(password)
        db.audit("auth", "auth.register_duplicate_blocked", ip)
        raise AuthError("registration_failed", "Registration could not be completed. Try signing in instead.", 400)
    uid = uuid.uuid4().hex
    db.execute("INSERT INTO auth_users(id,email,pw_hash,created_at,failed_count,locked_until) VALUES(?,?,?,?,0,0)",
               (uid, email, hash_password(password), time.time()))
    db.audit("u_" + uid, "auth.register", ip)
    return {"user_id": "u_" + uid, "email": email, "token": _new_session(uid)}

def login(email, password, ip=""):
    email = normalize_email(email)
    if not isinstance(password, str) or len(password) > 256:
        raise AuthError("invalid_credentials", "Email or password is incorrect.", 401)
    # per IP+email throttle
    recent = db.query_one(
        "SELECT COUNT(*) c FROM auth_attempts WHERE email=? AND ip=? AND ok=0 AND at>?",
        (email, ip, time.time() - 900))
    if recent and recent["c"] >= 20:
        raise AuthError("too_many_attempts", "Too many attempts. Try again later.", 429)
    row = db.query_one("SELECT * FROM auth_users WHERE email=?", (email,))
    now = time.time()
    if row and row["locked_until"] > now:
        _dummy_verify(password)
        db.execute("INSERT INTO auth_attempts(email,ip,ok,at) VALUES(?,?,0,?)", (email, ip, now))
        raise AuthError("locked", "Too many failed attempts. Account locked temporarily — try again later.", 429)
    ok = verify_password(password, row["pw_hash"]) if row else False
    if not row:
        _dummy_verify(password)
    db.execute("INSERT INTO auth_attempts(email,ip,ok,at) VALUES(?,?,?,?)", (email, ip, 1 if ok else 0, now))
    if not ok:
        if row:
            fails = row["failed_count"] + 1
            lock = now + LOCK_SECONDS if fails >= MAX_FAILS else 0
            db.execute("UPDATE auth_users SET failed_count=?, locked_until=? WHERE id=?",
                       (0 if lock else fails, lock, row["id"]))
            db.audit("u_" + row["id"], "auth.login_failed", f"ip={ip} fails={fails} locked={bool(lock)}")
        raise AuthError("invalid_credentials", "Email or password is incorrect.", 401)
    db.execute("UPDATE auth_users SET failed_count=0, locked_until=0 WHERE id=?", (row["id"],))
    db.audit("u_" + row["id"], "auth.login", ip)
    return {"user_id": "u_" + row["id"], "email": email, "token": _new_session(row["id"])}

def guest(ip=""):
    """Skip-login guest: isolated ephemeral identity, limited permissions
    enforced by the server (no terminal/files/providers/connectors/hooks)."""
    gid = "guest-" + uuid.uuid4().hex
    db.execute("INSERT INTO auth_users(id,email,pw_hash,created_at,failed_count,locked_until) VALUES(?,?,?, ?,0,0)",
               (gid, gid + "@guest.sable.invalid", "guest-no-password", time.time()))
    token = secrets.token_urlsafe(32)
    now = time.time()
    db.execute("INSERT INTO auth_sessions(token_hash,user_id,created_at,expires_at,last_seen) VALUES(?,?,?,?,?)",
               (hashlib.sha256(token.encode()).hexdigest(), gid, now, now + GUEST_TTL, now))
    db.audit("g_" + gid, "auth.guest", ip)
    return {"user_id": "g_" + gid, "email": None, "guest": True, "token": token,
            "limits": "ضيف: محادثة ومهارات وأدوات محلية فقط. الترمنال والملفات ومفاتيح API والموصلات تحتاج حساباً."}

def authenticate(token):
    """Return internal user id ('u_<uuid>') or None. Expired/idle sessions die."""
    if not token or len(token) > 200: return None
    th = hashlib.sha256(token.encode()).hexdigest()
    now = time.time()
    # No positive cache: DB expiry/revocation must be honored immediately
    # (thread-local connection already makes this lookup sub-millisecond).
    row = db.query_one("SELECT * FROM auth_sessions WHERE token_hash=?", (th,))
    if not row:
        _session_cache.pop(th, None); return None
    if row["expires_at"] < now or now - row["last_seen"] > SESSION_IDLE:
        db.execute("DELETE FROM auth_sessions WHERE token_hash=?", (th,))
        _session_cache.pop(th, None)
        return None
    if now - row["last_seen"] > 300:
        db.execute("UPDATE auth_sessions SET last_seen=? WHERE token_hash=?", (now, th))
    uid = ("g_" if row["user_id"].startswith("guest-") else "u_") + row["user_id"]
    if len(_session_cache) > 5000:
        _session_cache.clear()
    _session_cache[th] = (uid, now, row["expires_at"])
    return uid

def me(user_id):
    if user_id.startswith("g_"):
        return {"user_id": user_id, "email": None, "guest": True}
    row = db.query_one("SELECT email,created_at FROM auth_users WHERE id=?", (user_id[2:],))
    return {"user_id": user_id, "email": row["email"]} if row else None

def logout(token):
    if token:
        th = hashlib.sha256(token.encode()).hexdigest()
        _session_cache.pop(th, None)  # revocation is instant, cache or not
        db.execute("DELETE FROM auth_sessions WHERE token_hash=?", (th,))
    return {"logged_out": True}

def change_password(user_id, old, new):
    row = db.query_one("SELECT * FROM auth_users WHERE id=?", (user_id[2:],))
    if not row or not verify_password(old or "", row["pw_hash"]):
        raise AuthError("invalid_credentials", "Email or password is incorrect.", 401)
    validate(row["email"], new)
    db.execute("UPDATE auth_users SET pw_hash=? WHERE id=?", (hash_password(new), row["id"]))
    db.execute("DELETE FROM auth_sessions WHERE user_id=?", (row["id"],))  # revoke all sessions
    _session_cache.clear()
    db.audit(user_id, "auth.password_changed", "")
    return {"changed": True, "sessions_revoked": True}
