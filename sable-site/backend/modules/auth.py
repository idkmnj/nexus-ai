"""Sable email auth — our own login, strongest stdlib-only setup.

Password storage: scrypt (memory-hard, Argon2-class; argon2-cffi is not
installed in this environment — verified) with OWASP parameters
n=2^17, r=8, p=1, 16-byte random salt per password, 32-byte output.
Stored format is self-describing so parameters can be raised later:
    scrypt$n=131072,r=8,p=1$<salt_b64>$<hash_b64>
Passwords are never stored or logged in plaintext. Concurrent scrypt
work is semaphore-bounded (each hash is ~128MB RAM + ~1s CPU, so an
unbounded login burst is a memory/CPU DoS); excess callers queue
briefly, then get 429 instead of OOM-ing the server.

Sessions: 256-bit random token; only its SHA-256 hash is stored, so a
database leak does not leak usable sessions. Absolute expiry 7 days
(guest 24h), idle expiry 24h. A session whose user row is gone is
invalid. Cookie: HttpOnly, SameSite=Strict, Secure on HTTPS.

Abuse: failed logins throttle per IP+email (5 fails / 15 min locks
that IP+email pair — identically for unknown emails, so lockout
cannot enumerate accounts, and an attacker cannot lock the victim
out from the victim's own IP). A much higher global threshold
(20 fails across IPs) locks the account itself against distributed
credential stuffing. Generic errors never reveal whether an email
exists, and unknown emails run a dummy scrypt verify so timing does
not reveal existence either. Blocked retries do not extend a lock.
Expired sessions/attempts/guest accounts are pruned opportunistically
so free guest minting cannot grow the database without bound.
"""
import base64, hashlib, hmac, json, math, os, re, secrets, struct, threading, time, uuid
from . import db

SCRYPT_N, SCRYPT_R, SCRYPT_P, DK_LEN = 2**17, 8, 1, 32
SESSION_TTL = 7 * 24 * 3600
SESSION_IDLE = 24 * 3600
GUEST_TTL = 24 * 3600
MAX_FAILS, LOCK_SECONDS = 5, 15 * 60          # per IP+email
GLOBAL_MAX_FAILS = 20                          # across all IPs -> account lock
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")

def _scrypt_slots():
    try:
        return max(1, min(16, int(os.environ.get("SABLE_SCRYPT_CONCURRENCY", "4"))))
    except ValueError:
        return 4

_SCRYPT_SEM = threading.BoundedSemaphore(_scrypt_slots())
_SCRYPT_WAIT = 10  # seconds queued before 429 (never unbounded RAM)

class AuthError(Exception):
    def __init__(self, code, message, status=400):
        super().__init__(message); self.code, self.status = code, status

def _scrypt(password_bytes, salt, n, r, p, dklen):
    if not _SCRYPT_SEM.acquire(timeout=_SCRYPT_WAIT):
        raise AuthError("too_many_attempts",
                        "Server busy verifying logins. Try again in a moment.", 429)
    try:
        return hashlib.scrypt(password_bytes, salt=salt, n=n, r=r, p=p,
                              dklen=dklen, maxmem=2**30)
    finally:
        _SCRYPT_SEM.release()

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

WEAK = {"password123", "1234567890", "qwerty1234", "sable12345", "letmein123"}
_WEAK_RE = re.compile(r"password|qwerty|letmein|123456|abcdef|iloveyou")

def _b64(b): return base64.b64encode(b).decode()
def _unb64(s): return base64.b64decode(s.encode())

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = _scrypt(password.encode(), salt, SCRYPT_N, SCRYPT_R, SCRYPT_P, DK_LEN)
    return f"scrypt$n={SCRYPT_N},r={SCRYPT_R},p={SCRYPT_P}${_b64(salt)}${_b64(dk)}"

def verify_password(password: str, stored: str) -> bool:
    try:
        algo, params, salt_b64, hash_b64 = stored.split("$")
        if algo != "scrypt": return False
        kv = dict(p.split("=") for p in params.split(","))
        n, r, p = int(kv["n"]), int(kv["r"]), int(kv["p"])
        salt, expect = _unb64(salt_b64), _unb64(hash_b64)
        # Sanity-clamp stored parameters: a tampered DB row must not turn
        # verify into a memory/CPU bomb (maxmem alone still allows ~1GB).
        if not (2**14 <= n <= 2**20 and n & (n - 1) == 0
                and 1 <= r <= 32 and 1 <= p <= 16
                and 8 <= len(salt) <= 64 and 16 <= len(expect) <= 64):
            return False
        dk = _scrypt(password.encode(), salt, n, r, p, len(expect))
        return hmac.compare_digest(dk, expect)
    except AuthError:
        raise
    except Exception:
        return False

_DUMMY_HASH = None
_DUMMY_LOCK = threading.Lock()
def _dummy_verify(password):
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        with _DUMMY_LOCK:
            if _DUMMY_HASH is None:
                _DUMMY_HASH = hash_password(secrets.token_hex(16))
    verify_password(password, _DUMMY_HASH)

def normalize_email(email):
    return str(email or "").strip().lower()

def validate(email, password):
    if not valid_email(email):
        raise AuthError("invalid_input", "Enter a valid email and a password of at least 10 characters.")
    if not isinstance(password, str) or len(password) < 10 or len(password) > 256:
        raise AuthError("invalid_input", "Enter a valid email and a password of at least 10 characters.")
    low = password.lower()
    if low in WEAK or _WEAK_RE.search(low) or low == email.split("@")[0] \
            or len(set(password)) < 4 or password_entropy(password) < 28:
        raise AuthError("weak_password", "That password is too easy to guess — pick a longer, unique one.")

def password_entropy(password):
    """Rough guessing-entropy in bits: charset size x length, penalised
    for repeats and keyboard/alpha sequences. Estimate, not a promise."""
    pw = str(password or "")
    if not pw: return 0.0
    pool = 0
    if re.search(r"[a-z]", pw): pool += 26
    if re.search(r"[A-Z]", pw): pool += 26
    if re.search(r"[0-9]", pw): pool += 10
    if re.search(r"[^A-Za-z0-9]", pw): pool += 33
    bits = len(pw) * math.log2(max(pool, 2))
    bits -= 6 * len(re.findall(r"(.)\1{2,}", pw))          # aaa runs
    bits *= (len(set(pw)) / len(pw)) ** 0.5  # low alphabet = guessable
    seqs = "abcdefghijklmnopqrstuvwxyz0123456789qwertyuiopasdfghjklzxcvbnm"
    low = pw.lower()
    for i in range(len(low) - 3):
        if low[i:i+4] in seqs or low[i:i+4][::-1] in seqs:
            bits -= 8
    return round(max(0.0, bits), 1)

def _new_session(user_id, ttl=SESSION_TTL):
    token = secrets.token_urlsafe(32)
    now = time.time()
    db.execute("INSERT INTO auth_sessions(token_hash,user_id,created_at,expires_at,last_seen) VALUES(?,?,?,?,?)",
               (hashlib.sha256(token.encode()).hexdigest(), user_id, now, now + ttl, now))
    return token

# ---------- opportunistic pruning (bounded growth) ----------
_last_prune = 0.0
_prune_lock = threading.Lock()

def prune_expired(force=False):
    """Delete expired sessions, old attempts, and expired guest accounts
    (with their stored rows + wrapped DEK = crypto-shred). Registered
    users and their data are never touched. Throttled to hourly unless
    forced; returns counts. Bounded per run."""
    global _last_prune
    now = time.time()
    with _prune_lock:
        if not force and now - _last_prune < 3600:
            return {"skipped": True}
        _last_prune = now
    counts = {"sessions": 0, "attempts": 0, "guests": 0}
    try:
        counts["sessions"] = db.execute_count(
            "DELETE FROM auth_sessions WHERE expires_at<?", (now,))
        counts["attempts"] = db.execute_count(
            "DELETE FROM auth_attempts WHERE at<?", (now - 30 * 86400,))
        stale = db.query(
            "SELECT id FROM auth_users WHERE id LIKE 'guest-%' AND created_at<? "
            "AND id NOT IN (SELECT user_id FROM auth_sessions WHERE expires_at>=?) "
            "LIMIT 500", (now - GUEST_TTL, now))
        for row in stale:
            gid, uid = row["id"], "g_" + row["id"]
            for table in ("memory_items", "skills", "custom_agents",
                          "settings", "providers", "mcp_servers",
                          "connectors", "schedules", "runtime_tasks", "approvals",
                          "android_devices", "external_skill_activations",
                          "conversation_messages", "conversations"):
                try:
                    db.execute(f"DELETE FROM {table} WHERE user_id=?", (uid,))
                except Exception:
                    pass
            try:
                from .vault import shred_user
                shred_user(uid)  # wrapped DEK + RAM cache: crypto-shred
            except Exception:
                pass
            db.execute("DELETE FROM auth_sessions WHERE user_id=?", (gid,))
            counts["guests"] += db.execute_count(
                "DELETE FROM auth_users WHERE id=?", (gid,))
    except Exception:
        pass
    return counts

def register(email, password, ip=""):
    email = normalize_email(email)
    validate(email, password)
    prune_expired()
    existing = db.query_one("SELECT id FROM auth_users WHERE email=?", (email,))
    if existing:
        # Generic failure: never confirm the email is already registered.
        _dummy_verify(password)
        db.audit("auth", "auth.register_duplicate_blocked", ip)
        raise AuthError("registration_failed", "Registration could not be completed. Try signing in instead.", 400)
    uid = uuid.uuid4().hex
    try:
        db.execute("INSERT INTO auth_users(id,email,pw_hash,created_at,failed_count,locked_until) VALUES(?,?,?,?,0,0)",
                   (uid, email, hash_password(password), time.time()))
    except Exception:  # concurrent duplicate registration (UNIQUE email)
        _dummy_verify(password)
        raise AuthError("registration_failed", "Registration could not be completed. Try signing in instead.", 400)
    # Clear pre-registration failure history: an attacker must not be
    # able to pre-lock an email before its owner registers it.
    db.execute("DELETE FROM auth_attempts WHERE email=?", (email,))
    db.audit("u_" + uid, "auth.register", ip)
    return {"user_id": "u_" + uid, "email": email, "token": _new_session(uid)}

def _ip_email_fails(email, ip, now):
    """Fails for this IP+email in the lock window, since last success.
    Counted identically whether or not the account exists."""
    row = db.query_one(
        "SELECT COUNT(*) c FROM auth_attempts WHERE email=? AND ip=? AND ok=0 "
        "AND at>? AND at>COALESCE((SELECT MAX(at) FROM auth_attempts "
        "WHERE email=? AND ip=? AND ok=1),0)",
        (email, ip, now - LOCK_SECONDS, email, ip))
    return row["c"] if row else 0

def _locked_error():
    return AuthError("locked",
                     "Too many failed attempts. Locked temporarily — try again later.", 429)

def login(email, password, ip="", totp_code=None):
    email = normalize_email(email)
    if not isinstance(password, str) or len(password) > 256:
        raise AuthError("invalid_credentials", "Email or password is incorrect.", 401)
    now = time.time()
    row = db.query_one("SELECT * FROM auth_users WHERE email=?", (email,))
    # Per IP+email lock first: same answer for real and unknown emails
    # (no enumeration), and the victim's own IP is unaffected by an
    # attacker's failures. Blocked retries insert no attempt row, so
    # retrying cannot extend the lock.
    if _ip_email_fails(email, ip, now) >= MAX_FAILS:
        _dummy_verify(password)
        raise _locked_error()
    if row and row["locked_until"] > now:
        _dummy_verify(password)
        raise _locked_error()
    ok = verify_password(password, row["pw_hash"]) if row else False
    if not row:
        _dummy_verify(password)
    db.execute("INSERT INTO auth_attempts(email,ip,ok,at) VALUES(?,?,?,?)", (email, ip, 1 if ok else 0, now))
    if not ok:
        if row:
            # Atomic increment: concurrent failures must not lose counts
            # (read-modify-write let parallel stuffing skip the lock).
            db.execute("UPDATE auth_users SET failed_count=failed_count+1 WHERE id=?",
                       (row["id"],))
            fails = db.query_one("SELECT failed_count FROM auth_users WHERE id=?",
                                 (row["id"],))["failed_count"]
            lock = now + LOCK_SECONDS if fails >= GLOBAL_MAX_FAILS else 0
            if lock:
                db.execute("UPDATE auth_users SET failed_count=0, locked_until=? WHERE id=?",
                           (lock, row["id"]))
            db.audit("u_" + row["id"], "auth.login_failed", f"ip={ip} fails={fails} locked={bool(lock)}")
        raise AuthError("invalid_credentials", "Email or password is incorrect.", 401)
    # Second factor (batch 8): only revealed AFTER the password verifies,
    # so it cannot enumerate accounts. Wrong/missing code counts as a
    # failed attempt for the same IP+email throttle.
    if row.get("totp_enabled"):
        if not _totp_check(row, totp_code):
            db.execute("INSERT INTO auth_attempts(email,ip,ok,at) VALUES(?,?,0,?)",
                       (email, ip, now))
            db.audit("u_" + row["id"], "auth.totp_failed", f"ip={ip}")
            code = "totp_required" if not totp_code else "totp_invalid"
            raise AuthError(code, "Enter the 6-digit code from your "
                            "authenticator app (or a recovery code).", 401)
    db.execute("UPDATE auth_users SET failed_count=0, locked_until=0 WHERE id=?", (row["id"],))
    db.execute("DELETE FROM auth_attempts WHERE email=? AND ip=? AND ok=0", (email, ip))
    db.audit("u_" + row["id"], "auth.login", ip)
    return {"user_id": "u_" + row["id"], "email": email, "token": _new_session(row["id"])}

def guest(ip=""):
    """Skip-login guest: isolated ephemeral identity, limited permissions
    enforced by the server (no terminal/files/providers/connectors/hooks)."""
    prune_expired()
    gid = "guest-" + uuid.uuid4().hex
    db.execute("INSERT INTO auth_users(id,email,pw_hash,created_at,failed_count,locked_until) VALUES(?,?,?, ?,0,0)",
               (gid, gid + "@guest.sable.invalid", "guest-no-password", time.time()))
    token = _new_session(gid, ttl=GUEST_TTL)
    db.audit("g_" + gid, "auth.guest", ip)
    return {"user_id": "g_" + gid, "email": None, "guest": True, "token": token,
            "limits": "ضيف: محادثة ومهارات وأدوات محلية فقط. الترمنال والملفات ومفاتيح API والموصلات تحتاج حساباً."}

def authenticate(token):
    """Return internal user id ('u_<uuid>' / 'g_guest-<uuid>') or None.
    Expired/idle sessions die; a session whose user row is gone dies."""
    if not token or not isinstance(token, str) or len(token) > 200: return None
    th = hashlib.sha256(token.encode()).hexdigest()
    now = time.time()
    # No positive cache: DB expiry/revocation must be honored immediately
    # (thread-local connection already makes this lookup sub-millisecond).
    row = db.query_one(
        "SELECT s.* FROM auth_sessions s JOIN auth_users u ON u.id=s.user_id "
        "WHERE s.token_hash=?", (th,))
    if not row:
        # Orphan/forged: clean up any orphan row so it cannot revive.
        db.execute("DELETE FROM auth_sessions WHERE token_hash=?", (th,))
        return None
    if row["expires_at"] < now or now - row["last_seen"] > SESSION_IDLE:
        db.execute("DELETE FROM auth_sessions WHERE token_hash=?", (th,))
        return None
    if now - row["last_seen"] > 300:
        db.execute("UPDATE auth_sessions SET last_seen=? WHERE token_hash=?", (now, th))
    return ("g_" if row["user_id"].startswith("guest-") else "u_") + row["user_id"]

def me(user_id):
    if user_id.startswith("g_"):
        return {"user_id": user_id, "email": None, "guest": True}
    row = db.query_one("SELECT email,created_at FROM auth_users WHERE id=?", (user_id[2:],))
    return {"user_id": user_id, "email": row["email"], "guest": False} if row else None

def logout(token):
    if token and isinstance(token, str):
        th = hashlib.sha256(token.encode()).hexdigest()
        db.execute("DELETE FROM auth_sessions WHERE token_hash=?", (th,))
    return {"logged_out": True}

def change_password(user_id, old, new, ip=""):
    if user_id.startswith("g_"):
        raise AuthError("guest_limited",
                        "وضع الضيف محدود: تغيير كلمة السر يحتاج حساباً بالإيميل.", 403)
    row = db.query_one("SELECT * FROM auth_users WHERE id=?", (user_id[2:],))
    if not row:
        raise AuthError("invalid_credentials", "Email or password is incorrect.", 401)
    now = time.time()
    # Same per-IP throttle as login: a stolen session must not get
    # unlimited old-password guesses to take the account over.
    if _ip_email_fails(row["email"], ip, now) >= MAX_FAILS:
        _dummy_verify(old or "")
        raise _locked_error()
    if not isinstance(old, str) or len(old) > 256 \
            or not verify_password(old, row["pw_hash"]):
        db.execute("INSERT INTO auth_attempts(email,ip,ok,at) VALUES(?,?,0,?)",
                   (row["email"], ip, now))
        db.audit(user_id, "auth.password_change_failed", f"ip={ip}")
        raise AuthError("invalid_credentials", "Email or password is incorrect.", 401)
    validate(row["email"], new)
    if new == old:
        raise AuthError("weak_password", "New password must differ from the current one.")
    db.execute("UPDATE auth_users SET pw_hash=?, failed_count=0, locked_until=0 WHERE id=?",
               (hash_password(new), row["id"]))
    # Revoke every session (other devices die), then issue a fresh
    # rotated session for this device so the user is not kicked out.
    db.execute("DELETE FROM auth_sessions WHERE user_id=?", (row["id"],))
    db.execute("DELETE FROM auth_attempts WHERE email=? AND ip=? AND ok=0",
               (row["email"], ip))
    db.audit(user_id, "auth.password_changed", "")
    return {"changed": True, "sessions_revoked": True,
            "token": _new_session(row["id"])}


# ---------- TOTP two-factor (RFC 6238) + recovery codes (batch 8) ----------
# Secret is sealed in the per-user vault (purpose "totp"); recovery codes
# are stored only as SHA-256 hashes and shown once. Replay: a counter at
# or below the last accepted one never verifies again.
def _totp_at(secret_b32, counter):
    key = base64.b32decode(secret_b32)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    off = digest[-1] & 0x0F
    return str((struct.unpack(">I", digest[off:off+4])[0] & 0x7FFFFFFF)
               % 1000000).zfill(6)

def _totp_secret(row):
    from .security import decrypt
    return decrypt("u_" + row["id"], "totp", row.get("totp_enc") or "", "secret")

def _totp_check(row, code):
    code = str(code or "").strip().replace(" ", "").replace("-", "")
    if not code:
        return False
    if len(code) == 6 and code.isdigit():
        secret = _totp_secret(row)
        if not secret:
            return False
        now_counter = int(time.time()) // 30
        for counter in (now_counter - 1, now_counter, now_counter + 1):
            if counter <= int(row.get("totp_last_counter") or -1):
                continue  # replay of an already-used code
            if hmac.compare_digest(_totp_at(secret, counter), code):
                db.execute("UPDATE auth_users SET totp_last_counter=? WHERE id=?",
                           (counter, row["id"]))
                return True
        return False
    # Recovery code: single-use, hash-only at rest.
    try:
        hashes = json.loads(row.get("recovery_hashes") or "[]")
    except Exception:
        hashes = []
    digest = hashlib.sha256(code.upper().encode()).hexdigest()
    for h in hashes:
        if hmac.compare_digest(h, digest):
            hashes.remove(h)
            db.execute("UPDATE auth_users SET recovery_hashes=? WHERE id=?",
                       (json.dumps(hashes), row["id"]))
            db.audit("u_" + row["id"], "auth.recovery_code_used",
                     f"remaining={len(hashes)}")
            return True
    return False

def _registered_row(user_id):
    if str(user_id).startswith("g_"):
        raise AuthError("guest_limited",
                        "وضع الضيف محدود: هذه الميزة تحتاج حساباً بالإيميل.", 403)
    row = db.query_one("SELECT * FROM auth_users WHERE id=?", (str(user_id)[2:],))
    if not row:
        raise AuthError("invalid_credentials", "Email or password is incorrect.", 401)
    return row

def totp_status(user_id):
    row = _registered_row(user_id)
    try:
        remaining = len(json.loads(row.get("recovery_hashes") or "[]"))
    except Exception:
        remaining = 0
    return {"totp_enabled": bool(row.get("totp_enabled")),
            "recovery_codes_remaining": remaining if row.get("totp_enabled") else 0}

def totp_setup(user_id):
    """Start enrolment: returns the secret ONCE to the signed-in owner.
    Not enabled until totp_confirm proves the authenticator works."""
    from .security import encrypt
    row = _registered_row(user_id)
    if row.get("totp_enabled"):
        raise AuthError("totp_already_enabled",
                        "Two-factor is already on. Disable it first to re-enrol.", 409)
    secret = base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")
    db.execute("UPDATE auth_users SET totp_enc=?, totp_enabled=0, "
               "totp_last_counter=-1 WHERE id=?",
               (encrypt(user_id, "totp", secret, "secret"), row["id"]))
    db.audit(user_id, "auth.totp_setup_started", "")
    return {"secret": secret,
            "otpauth": (f"otpauth://totp/Sable:{row['email']}"
                        f"?secret={secret}&issuer=Sable&digits=6&period=30"),
            "note": "أدخل السر في تطبيق المصادقة ثم أكّد برمز 6 أرقام. "
                    "السر يظهر مرة واحدة ويُحفظ مشفراً بخزنتك."}

def totp_confirm(user_id, code):
    row = _registered_row(user_id)
    if row.get("totp_enabled"):
        raise AuthError("totp_already_enabled", "Two-factor is already on.", 409)
    if not row.get("totp_enc") or not _totp_check(row, code):
        raise AuthError("totp_invalid", "That code did not verify. Try again.", 401)
    codes = ["-".join(secrets.token_hex(2).upper() for _ in range(2))
             for _ in range(8)]
    hashes = [hashlib.sha256(c.replace("-", "").encode()).hexdigest()
              for c in codes]
    db.execute("UPDATE auth_users SET totp_enabled=1, recovery_hashes=? WHERE id=?",
               (json.dumps(hashes), row["id"]))
    db.audit(user_id, "auth.totp_enabled", "")
    return {"totp_enabled": True, "recovery_codes": codes,
            "note": "احفظ أكواد الاسترداد بمكان آمن — تظهر مرة واحدة فقط، "
                    "وكل كود يعمل مرة واحدة."}

def totp_disable(user_id, password, code, ip=""):
    row = _registered_row(user_id)
    if not row.get("totp_enabled"):
        return {"totp_enabled": False}
    if not isinstance(password, str) or len(password) > 256 \
            or not verify_password(password, row["pw_hash"]) \
            or not _totp_check(row, code):
        db.audit(user_id, "auth.totp_disable_failed", f"ip={ip}")
        raise AuthError("invalid_credentials",
                        "Password or code is incorrect.", 401)
    db.execute("UPDATE auth_users SET totp_enc='', totp_enabled=0, "
               "recovery_hashes='[]', totp_last_counter=-1 WHERE id=?",
               (row["id"],))
    db.audit(user_id, "auth.totp_disabled", "")
    return {"totp_enabled": False}

# ---------- session management (batch 8) ----------
def list_sessions(user_id, current_token=""):
    row = _registered_row(user_id) if not str(user_id).startswith("g_") else None
    raw_id = row["id"] if row else str(user_id)[2:]
    cur = hashlib.sha256(str(current_token).encode()).hexdigest() \
        if current_token else ""
    out = []
    for s in db.query("SELECT token_hash,created_at,expires_at,last_seen "
                      "FROM auth_sessions WHERE user_id=? "
                      "ORDER BY last_seen DESC", (raw_id,)):
        out.append({"id": s["token_hash"][:12],
                    "created_at": s["created_at"],
                    "last_seen": s["last_seen"],
                    "expires_at": s["expires_at"],
                    "current": hmac.compare_digest(s["token_hash"], cur)})
    return {"sessions": out, "count": len(out)}

def revoke_sessions(user_id, current_token="", session_id=None):
    """Revoke one other session by its 12-char id, or all others.
    The current session is never revoked here (use logout)."""
    raw_id = str(user_id)[2:]
    cur = hashlib.sha256(str(current_token).encode()).hexdigest() \
        if current_token else ""
    if session_id:
        sid = str(session_id)[:12]
        rows = db.query("SELECT token_hash FROM auth_sessions WHERE user_id=?",
                        (raw_id,))
        target = [r["token_hash"] for r in rows
                  if r["token_hash"].startswith(sid)
                  and not hmac.compare_digest(r["token_hash"], cur)]
        n = sum(db.execute_count(
            "DELETE FROM auth_sessions WHERE token_hash=?", (t,))
            for t in target)
    else:
        n = db.execute_count(
            "DELETE FROM auth_sessions WHERE user_id=? AND token_hash!=?",
            (raw_id, cur))
    db.audit(user_id, "auth.sessions_revoked", f"revoked={n}")
    return {"revoked": n}
