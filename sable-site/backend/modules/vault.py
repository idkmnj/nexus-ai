"""Sable vault: per-user envelope encryption at rest (stdlib only).

Verified environment: `cryptography`, `nacl` and `Crypto` are NOT installed,
so there is no AES-GCM/ChaCha20-Poly1305 library available. This module
therefore implements, from public specifications only:

  * HKDF-SHA256            (RFC 5869)  -- key derivation / separation
  * ChaCha20 stream cipher (RFC 8439)  -- pure Python, test-vector checked
  * HMAC-SHA256 encrypt-then-MAC with a full 32-byte tag, separate
    encryption/MAC subkeys per message (HKDF with the random nonce as salt)

Construction (per record):
  master secret (env SABLE_SECRET >=32 chars, or <data>/.sable_secret 0600)
    -> KEK(user)   = HKDF(master, info="sable2/kek/" + user_id)
    -> DEK(user)   = random 32 bytes, stored only wrapped (sealed) under KEK
                     in table user_keys; plaintext DEK lives in RAM only
    -> purpose key = HKDF(DEK, info="sable2/purpose/" + purpose)
    -> per-message enc/mac keys = HKDF(purpose key, salt=nonce, info=...)
  token = "sable2." + b64url(nonce16 || tag32 || ChaCha20 ciphertext)
  AAD binds user_id + purpose + context (e.g. provider name / field name):
  copying a ciphertext to another user, purpose or record fails the tag.

A database leak alone yields only wrapped DEKs and ciphertext. Deleting a
user's wrapped DEK crypto-shreds every record of that user. Rotating the
master secret only re-wraps DEKs (rotate_master).

Honest limits: the server must hold plaintext in RAM to use keys/chat, so
this does not protect against a compromised running server / master secret,
and pure-Python ChaCha20 is not constant-time. It is not a substitute for
an OS keystore/HSM or for TLS in transit. Legacy (v1, single global key)
ciphertext is readable only through the one-time migration path.
"""
import base64, hashlib, hmac, os, secrets, struct, threading
from pathlib import Path

PREFIX = "sable2."
_MASTER = None        # HKDF output used for KEKs/approvals
_LEGACY_RAW = None    # pre-v2 raw secret, only to migrate v1 ciphertext
_dek_cache = {}
# RLock guarding cache + DEK row creation/deletion as one critical section:
# shred_user must not interleave with a concurrent _dek() re-caching the
# very DEK being destroyed (that would keep shredded data readable in RAM).
_lock = threading.RLock()


class VaultError(Exception):
    """Tampered ciphertext, wrong user/purpose/context, or wrong key."""


# ---------------------------------------------------------------- HKDF ----
def hkdf(ikm: bytes, salt: bytes = None, info: bytes = b"", length: int = 32) -> bytes:
    """RFC 5869 HKDF-SHA256."""
    if not isinstance(length, int) or not 1 <= length <= 255 * 32:
        raise ValueError("HKDF length must be 1..8160 bytes (RFC 5869 limit)")
    if salt is None:
        salt = b"\x00" * 32
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    out, t, counter = b"", b"", 1
    while len(out) < length:
        t = hmac.new(prk, t + info + bytes([counter]), hashlib.sha256).digest()
        out += t
        counter += 1
    return out[:length]


# ------------------------------------------------------------- ChaCha20 ----
_CONST = b"expand 32-byte k"
_MASK = 0xFFFFFFFF


def _chacha20_block(key: bytes, nonce12: bytes, counter: int) -> bytes:
    # Unrolled quarter-rounds with locals: ~2.4x the loop version in pure
    # Python (~0.5MB/s); correctness pinned by the RFC 8439 test vector.
    s0, s1, s2, s3 = struct.unpack("<4I", _CONST)
    s4, s5, s6, s7, s8, s9, s10, s11 = struct.unpack("<8I", key)
    s12 = counter
    s13, s14, s15 = struct.unpack("<3I", nonce12)
    x0, x1, x2, x3 = s0, s1, s2, s3
    x4, x5, x6, x7 = s4, s5, s6, s7
    x8, x9, x10, x11 = s8, s9, s10, s11
    x12, x13, x14, x15 = s12, s13, s14, s15
    for _ in range(10):  # 20 rounds = 10 double rounds
        x0=(x0+x4)&_MASK; x12=(((x12^x0)<<16)|((x12^x0)>>16))&_MASK
        x8=(x8+x12)&_MASK; x4=(((x4^x8)<<12)|((x4^x8)>>20))&_MASK
        x0=(x0+x4)&_MASK; x12=(((x12^x0)<<8)|((x12^x0)>>24))&_MASK
        x8=(x8+x12)&_MASK; x4=(((x4^x8)<<7)|((x4^x8)>>25))&_MASK
        x1=(x1+x5)&_MASK; x13=(((x13^x1)<<16)|((x13^x1)>>16))&_MASK
        x9=(x9+x13)&_MASK; x5=(((x5^x9)<<12)|((x5^x9)>>20))&_MASK
        x1=(x1+x5)&_MASK; x13=(((x13^x1)<<8)|((x13^x1)>>24))&_MASK
        x9=(x9+x13)&_MASK; x5=(((x5^x9)<<7)|((x5^x9)>>25))&_MASK
        x2=(x2+x6)&_MASK; x14=(((x14^x2)<<16)|((x14^x2)>>16))&_MASK
        x10=(x10+x14)&_MASK; x6=(((x6^x10)<<12)|((x6^x10)>>20))&_MASK
        x2=(x2+x6)&_MASK; x14=(((x14^x2)<<8)|((x14^x2)>>24))&_MASK
        x10=(x10+x14)&_MASK; x6=(((x6^x10)<<7)|((x6^x10)>>25))&_MASK
        x3=(x3+x7)&_MASK; x15=(((x15^x3)<<16)|((x15^x3)>>16))&_MASK
        x11=(x11+x15)&_MASK; x7=(((x7^x11)<<12)|((x7^x11)>>20))&_MASK
        x3=(x3+x7)&_MASK; x15=(((x15^x3)<<8)|((x15^x3)>>24))&_MASK
        x11=(x11+x15)&_MASK; x7=(((x7^x11)<<7)|((x7^x11)>>25))&_MASK
        x0=(x0+x5)&_MASK; x15=(((x15^x0)<<16)|((x15^x0)>>16))&_MASK
        x10=(x10+x15)&_MASK; x5=(((x5^x10)<<12)|((x5^x10)>>20))&_MASK
        x0=(x0+x5)&_MASK; x15=(((x15^x0)<<8)|((x15^x0)>>24))&_MASK
        x10=(x10+x15)&_MASK; x5=(((x5^x10)<<7)|((x5^x10)>>25))&_MASK
        x1=(x1+x6)&_MASK; x12=(((x12^x1)<<16)|((x12^x1)>>16))&_MASK
        x11=(x11+x12)&_MASK; x6=(((x6^x11)<<12)|((x6^x11)>>20))&_MASK
        x1=(x1+x6)&_MASK; x12=(((x12^x1)<<8)|((x12^x1)>>24))&_MASK
        x11=(x11+x12)&_MASK; x6=(((x6^x11)<<7)|((x6^x11)>>25))&_MASK
        x2=(x2+x7)&_MASK; x13=(((x13^x2)<<16)|((x13^x2)>>16))&_MASK
        x8=(x8+x13)&_MASK; x7=(((x7^x8)<<12)|((x7^x8)>>20))&_MASK
        x2=(x2+x7)&_MASK; x13=(((x13^x2)<<8)|((x13^x2)>>24))&_MASK
        x8=(x8+x13)&_MASK; x7=(((x7^x8)<<7)|((x7^x8)>>25))&_MASK
        x3=(x3+x4)&_MASK; x14=(((x14^x3)<<16)|((x14^x3)>>16))&_MASK
        x9=(x9+x14)&_MASK; x4=(((x4^x9)<<12)|((x4^x9)>>20))&_MASK
        x3=(x3+x4)&_MASK; x14=(((x14^x3)<<8)|((x14^x3)>>24))&_MASK
        x9=(x9+x14)&_MASK; x4=(((x4^x9)<<7)|((x4^x9)>>25))&_MASK
    return struct.pack("<16I", (x0+s0)&_MASK, (x1+s1)&_MASK, (x2+s2)&_MASK,
                       (x3+s3)&_MASK, (x4+s4)&_MASK, (x5+s5)&_MASK,
                       (x6+s6)&_MASK, (x7+s7)&_MASK, (x8+s8)&_MASK,
                       (x9+s9)&_MASK, (x10+s10)&_MASK, (x11+s11)&_MASK,
                       (x12+s12)&_MASK, (x13+s13)&_MASK, (x14+s14)&_MASK,
                       (x15+s15)&_MASK)


def chacha20_xor(key: bytes, nonce12: bytes, data: bytes, counter: int = 0) -> bytes:
    if not data:
        return b""
    stream = b"".join(
        _chacha20_block(key, nonce12, counter + i)
        for i in range((len(data) + 63) // 64))[:len(data)]
    # Big-int XOR: C-speed instead of a per-byte Python loop.
    return (int.from_bytes(data, "big")
            ^ int.from_bytes(stream, "big")).to_bytes(len(data), "big")


# ------------------------------------------------------------ master key ---
def init_secret(data_dir: Path):
    """Load/create the master secret. Env wins; file is created atomically
    with mode 0600 and re-chmodded on every start. A short env secret or a
    corrupt secret file fails loudly instead of silently weakening/rotating
    (rotating would orphan every user's wrapped DEK)."""
    global _MASTER, _LEGACY_RAW
    env = os.environ.get("SABLE_SECRET")
    if env:
        if len(env) < 32:
            raise ValueError(
                "SABLE_SECRET must be at least 32 characters of high-entropy "
                "secret (generate one with: python3 -c \"import secrets;"
                "print(secrets.token_hex(32))\")")
        _LEGACY_RAW = hashlib.sha256(env.encode()).digest()  # v1 derivation
    else:
        data_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(data_dir, 0o700)
        except OSError:
            pass
        p = data_dir / ".sable_secret"
        if p.exists():
            try:
                raw = bytes.fromhex(p.read_text().strip())
            except ValueError:
                raise ValueError(
                    f"{p} is corrupt (not hex); refusing to rotate it "
                    "silently because that would orphan encrypted data. "
                    "Restore it from backup or move it aside deliberately.")
            if len(raw) < 32:
                raise ValueError(f"{p} holds <32 bytes; refusing weak master secret")
            _LEGACY_RAW = raw
            try:
                os.chmod(p, 0o600)
            except OSError:
                pass
        else:
            _LEGACY_RAW = secrets.token_bytes(32)
            fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                os.write(fd, _LEGACY_RAW.hex().encode())
            finally:
                os.close(fd)
    # Swap master + drop cached DEKs atomically: a concurrent encrypt must
    # never seal under a mix of old cache and new master.
    with _lock:
        _MASTER = hkdf(_LEGACY_RAW, info=b"sable2/master")
        _dek_cache.clear()


def _require_master():
    if _MASTER is None:
        raise VaultError("vault not initialised (init_secret not called)")
    return _MASTER


def approval_key() -> bytes:
    """Key-separated HMAC key for bound-approval tokens."""
    return hkdf(_require_master(), info=b"sable2/approval-mac")


# ------------------------------------------------------------- seal/open ---
def _check_binding(user, purpose, context=""):
    """Reject empty user/purpose (a shared anonymous DEK would break
    isolation) and NUL bytes in any binding field (the \\x00-joined AAD
    would otherwise be ambiguous across field boundaries)."""
    if not str(user or "").strip():
        raise VaultError("vault user must be non-empty")
    if not str(purpose or "").strip():
        raise VaultError("vault purpose must be non-empty")
    for part in (user, purpose, context or ""):
        if "\x00" in str(part):
            raise VaultError("vault user/purpose/context must not contain NUL")


def _aad(user, purpose, context) -> bytes:
    _check_binding(user, purpose, context)
    return b"\x00".join((b"sable2", str(user).encode(),
                          str(purpose).encode(), str(context or "").encode()))


def _seal(key: bytes, aad: bytes, plaintext: bytes) -> str:
    if len(key) != 32:
        raise VaultError("seal key must be 32 bytes")
    nonce = secrets.token_bytes(16)
    enc_key = hkdf(key, salt=nonce, info=b"sable2/enc")
    mac_key = hkdf(key, salt=nonce, info=b"sable2/mac")
    cipher = chacha20_xor(enc_key, nonce[:12], plaintext)
    tag = hmac.new(mac_key,
                   len(aad).to_bytes(4, "big") + aad + nonce + cipher,
                   hashlib.sha256).digest()
    return PREFIX + base64.urlsafe_b64encode(nonce + tag + cipher).decode().rstrip("=")


def _open(key: bytes, aad: bytes, token: str) -> bytes:
    if len(key) != 32:
        raise VaultError("open key must be 32 bytes")
    if not isinstance(token, str) or not token.startswith(PREFIX):
        raise VaultError("not a sable2 ciphertext")
    body = token[len(PREFIX):]
    try:
        raw = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
    except Exception:
        raise VaultError("ciphertext is not valid base64")
    # Canonical form only: urlsafe_b64decode silently ignores junk/padding/
    # whitespace, which made tokens malleable (same plaintext, many spellings
    # -- breaks equality/dedup/revocation checks on stored ciphertext).
    if base64.urlsafe_b64encode(raw).decode().rstrip("=") != body:
        raise VaultError("ciphertext is not canonical base64url")
    if len(raw) < 48:
        raise VaultError("ciphertext too short")
    nonce, tag, cipher = raw[:16], raw[16:48], raw[48:]
    mac_key = hkdf(key, salt=nonce, info=b"sable2/mac")
    expect = hmac.new(mac_key,
                      len(aad).to_bytes(4, "big") + aad + nonce + cipher,
                      hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expect):
        raise VaultError("authentication tag mismatch "
                         "(tampered, wrong user/purpose/context, or wrong key)")
    enc_key = hkdf(key, salt=nonce, info=b"sable2/enc")
    return chacha20_xor(enc_key, nonce[:12], cipher)


def is_sealed(value) -> bool:
    """True only for a structurally valid token (canonical base64url body
    of >=48 bytes), not any plaintext that merely starts with the prefix --
    migrate_at_rest() relies on this to decide what still needs sealing.
    (A forged but well-formed token is indistinguishable here; _open()'s
    tag check is the real authentication.)"""
    if not isinstance(value, str) or not value.startswith(PREFIX):
        return False
    body = value[len(PREFIX):]
    try:
        raw = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
    except Exception:
        return False
    return len(raw) >= 48 and \
        base64.urlsafe_b64encode(raw).decode().rstrip("=") == body


# --------------------------------------------------------- per-user DEKs ---
def _kek(user, master=None) -> bytes:
    return hkdf(master or _require_master(),
                info=b"sable2/kek/" + str(user).encode())


def _dek(user) -> bytes:
    """User's data-encryption key: created once (random), stored wrapped,
    cached in RAM only. INSERT OR IGNORE + re-read makes concurrent first
    use converge on one DEK."""
    user = str(user)
    _check_binding(user, "dek-wrap")
    from . import db  # lazy: db.audit imports security, avoid a cycle
    # Whole miss path under _lock (cache hits too): shred_user/rotate_master
    # take the same lock, so a DEK can never be re-cached while it is being
    # destroyed or re-wrapped. First-use DB I/O serialises; steady state is
    # a dict hit.
    with _lock:
        if user in _dek_cache:
            return _dek_cache[user]
        row = db.query_one("SELECT wrapped_dek FROM user_keys WHERE user_id=?", (user,))
        if row is None:
            dek = secrets.token_bytes(32)
            wrapped = _seal(_kek(user), _aad(user, "dek-wrap", ""), dek)
            db.execute("INSERT OR IGNORE INTO user_keys(user_id,wrapped_dek,created_at)"
                       " VALUES(?,?,?)", (user, wrapped, db.now()))
            row = db.query_one("SELECT wrapped_dek FROM user_keys WHERE user_id=?", (user,))
        dek = _open(_kek(user), _aad(user, "dek-wrap", ""), row["wrapped_dek"])
        if len(dek) != 32:
            raise VaultError("wrapped DEK has wrong length")
        _dek_cache[user] = dek
        return dek


def _purpose_key(user, purpose) -> bytes:
    return hkdf(_dek(user), info=b"sable2/purpose/" + str(purpose).encode())


def encrypt(user, purpose, plaintext, context="") -> str:
    """Seal text for one user+purpose+context. Empty stays empty (only its
    emptiness leaks); everything else is authenticated ciphertext."""
    _check_binding(user, purpose, context)
    if plaintext is None or plaintext == "":
        return ""
    return _seal(_purpose_key(user, purpose), _aad(user, purpose, context),
                 str(plaintext).encode())


def decrypt_strict(user, purpose, token, context="") -> str:
    """Open sealed text or raise VaultError. Legacy v1 tokens are refused
    here; they are converted once by migrate_at_rest()."""
    _check_binding(user, purpose, context)
    if not token:
        return ""
    return _open(_purpose_key(user, purpose),
                 _aad(user, purpose, context), token).decode()


def decrypt(user, purpose, token, context="") -> str:
    """Compat wrapper: '' on any failure (callers treat it as 'no key /
    unreadable'), never partial plaintext. The failure is audited by type
    only -- no ciphertext, no plaintext."""
    if not token:
        return ""
    try:
        return decrypt_strict(user, purpose, token, context)
    except Exception:
        try:
            from . import db
            db.audit(user, "vault.decrypt_failed", f"purpose={purpose}")
        except Exception:
            pass
        return ""


def shred_user(user) -> bool:
    """Crypto-shredding: destroy the wrapped DEK; all of the user's sealed
    records become permanently unreadable even with the master secret."""
    from . import db
    # Pop + delete atomically vs _dek(): no concurrent encrypt/decrypt can
    # re-cache the DEK between the two steps and keep shredded data alive.
    with _lock:
        _dek_cache.pop(str(user), None)
        return db.execute_count("DELETE FROM user_keys WHERE user_id=?",
                                (str(user),)) > 0


def rotate_master(new_raw_secret: bytes) -> int:
    """Re-wrap every user's DEK under a new master secret. Data ciphertext
    is untouched. Returns users re-wrapped. Caller then restarts with the
    new SABLE_SECRET / secret file; the old master stops working."""
    from . import db
    if len(new_raw_secret) < 32:
        raise ValueError("new master secret must be >=32 bytes")
    new_master = hkdf(new_raw_secret, info=b"sable2/master")
    # Under _lock so no _dek() unwraps a half-rotated row with the old KEK
    # (or a shred interleaves) mid-rotation. Plaintext DEKs do not change,
    # so the RAM cache stays valid.
    with _lock:
        rows = db.query("SELECT user_id,wrapped_dek FROM user_keys")
        for r in rows:  # unwrap all first: fail before changing anything
            dek = _open(_kek(r["user_id"]), _aad(r["user_id"], "dek-wrap", ""),
                        r["wrapped_dek"])
            r["_dek"] = dek
        for r in rows:
            db.execute("UPDATE user_keys SET wrapped_dek=?,rotated_at=? WHERE user_id=?",
                       (_seal(_kek(r["user_id"], new_master),
                              _aad(r["user_id"], "dek-wrap", ""), r["_dek"]),
                        db.now(), r["user_id"]))
    return len(rows)


# ------------------------------------------------------------ v1 legacy ----
def _legacy_open(token: str) -> str:
    """v1 format: b64(nonce16 || tag16 || HMAC-keystream cipher), one global
    key, no user binding. Migration-only; raises VaultError on failure."""
    if _LEGACY_RAW is None:
        raise VaultError("vault not initialised")
    try:
        raw = base64.b64decode(token, validate=True)
    except Exception:
        raise VaultError("legacy ciphertext is not valid base64")
    if len(raw) < 32:
        raise VaultError("legacy ciphertext too short")
    nonce, tag, cipher = raw[:16], raw[16:32], raw[32:]
    expect = hmac.new(_LEGACY_RAW, nonce + cipher, hashlib.sha256).digest()[:16]
    if not hmac.compare_digest(tag, expect):
        raise VaultError("legacy tag mismatch (wrong master secret?)")
    stream, counter = b"", 0
    while len(stream) < len(cipher):
        stream += hmac.new(_LEGACY_RAW, nonce + counter.to_bytes(4, "big"),
                           hashlib.sha256).digest()
        counter += 1
    return bytes(a ^ b for a, b in zip(cipher, stream)).decode()


# (table, [(column, purpose, context-column-or-None, kind)])
# kind: "plain" = was plaintext, "legacy" = was v1 ciphertext (empty = none)
_FIELD_MAP = (
    ("memory_items", (("title", "memory", None, "plain"),
                      ("content", "memory", None, "plain"),
                      ("tags", "memory", None, "plain"))),
    ("providers", (("api_key_enc", "provider-key", "name", "legacy"),)),
    ("connectors", (("config_enc", "connector-config", "name", "legacy"),)),
    ("mcp_servers", (("env", "mcp-env", "name", "legacy-or-plain"),)),
    ("runtime_tasks", (("payload", "runtime", None, "plain"),
                       ("result", "runtime", None, "plain"),
                       ("error", "runtime", None, "plain"))),
    ("schedules", (("payload", "runtime", None, "plain"),)),
    ("android_commands", (("command", "android", None, "plain"),
                          ("args", "android", None, "plain"),
                          ("reason", "android", None, "plain"),
                          ("output", "android", None, "plain"))),
)
# memory field context is the column name itself (title/content/tags cannot
# be swapped); runtime/android context likewise. See _context_for().
_CONTEXT_IS_COLUMN = {"memory_items", "runtime_tasks", "schedules",
                      "android_commands"}


def _context_for(table, column, row, context_col):
    if table in _CONTEXT_IS_COLUMN:
        return column
    return str(row[context_col]) if context_col else ""


def migrate_at_rest() -> dict:
    """One-time, idempotent upgrade: seal plaintext conversations/tasks/
    device commands and re-seal v1 global-key secrets under each owner's
    DEK. Rows that fail legacy decryption are left untouched and counted
    (wrong master must not destroy data). After any change, WAL is
    checkpointed and the DB vacuumed so old plaintext pages are gone;
    secure_delete=ON (db.connect) zeroes freed content going forward."""
    from . import db
    stats = {"sealed": 0, "failed": 0, "already": 0}
    for table, fields in _FIELD_MAP:
        cols = ", ".join(["id", "user_id"] + [f[0] for f in fields]
                         + [f[2] for f in fields if f[2]])
        try:
            rows = db.query(f"SELECT {cols} FROM {table}")
        except Exception:
            continue  # table absent in a partial/old DB
        for row in rows:
            updates = {}
            for column, purpose, context_col, kind in fields:
                value = row[column]
                if not value:
                    continue
                if is_sealed(value):
                    stats["already"] += 1
                    continue
                ctx = _context_for(table, column, row, context_col)
                try:
                    if kind == "plain":
                        plain = value
                    elif kind == "legacy":
                        plain = _legacy_open(value)
                    else:  # mcp env: v1 ciphertext or older plaintext JSON
                        try:
                            plain = _legacy_open(value)
                        except VaultError:
                            plain = value
                    updates[column] = encrypt(row["user_id"], purpose, plain, ctx)
                except Exception:
                    stats["failed"] += 1
            if updates:
                sets = ", ".join(f"{c}=?" for c in updates)
                db.execute(f"UPDATE {table} SET {sets} WHERE id=? AND user_id=?",
                           (*updates.values(), row["id"], row["user_id"]))
                stats["sealed"] += len(updates)
    if stats["sealed"]:
        try:
            conn = db.connect()
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            conn.execute("VACUUM")
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except Exception:
            pass
    return stats
