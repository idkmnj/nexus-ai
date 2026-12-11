"""Encryption of secrets at rest (API keys in .env files).

Stdlib-only authenticated encryption: HMAC-SHA256 keystream (CTR-style,
random 128-bit nonce per value) + encrypt-then-MAC (128-bit tag,
constant-time verify). Stored format: ``enc:v1:<base64(nonce|tag|ct)>``.

Master key resolution (first hit wins):
  1. ``NEXUS_MASTER_KEY`` env var (base64 or hex, 32 bytes) — production.
  2. ``NEXUS_MASTER_KEY_FILE`` env var pointing at a key file.
  3. ``~/.nexus-agent-os/master.key`` (created 0600, dir 0700) — OUTSIDE
     the project tree, so leaking a tenant ``.env`` (or a project backup)
     alone does not expose keys.

Honest limit: whoever controls the server account + master key can
decrypt. This protects against .env/backup/log leaks, not a compromised
host. Losing the master key = stored API keys are unrecoverable (the
user simply re-enters them). One-way secrets (passwords, session /
pairing / device tokens) are never encrypted — they stay hashed.
"""
import base64
import hashlib
import hmac
import os
import re
import secrets
from pathlib import Path

_PREFIX = "enc:v1:"
_SECRET_NAME = re.compile(
    r"(API[_-]?KEY|_TOKEN$|_SECRET$|PASSWORD|PRIVATE[_-]?KEY)", re.IGNORECASE)
_cached_key = None


def is_secret_name(name: str) -> bool:
    return bool(_SECRET_NAME.search(name or ""))


def _decode_key(raw: str) -> bytes:
    raw = raw.strip()
    for decoder in (lambda s: base64.b64decode(s, validate=True),
                    lambda s: bytes.fromhex(s)):
        try:
            key = decoder(raw)
        except Exception:
            continue
        if len(key) >= 32:
            return key[:32]
    # Accept a long random passphrase (e.g. a platform-generated secret
    # such as Render's generateValue) by deriving the key from it.
    # Short/human-chosen strings stay rejected.
    if len(raw) >= 32:
        return hashlib.sha256(raw.encode("utf-8")).digest()
    raise ValueError("master key must decode to at least 32 bytes")


def master_key() -> bytes:
    global _cached_key
    if _cached_key is not None:
        return _cached_key
    env_key = os.environ.get("NEXUS_MASTER_KEY")
    if env_key:
        _cached_key = _decode_key(env_key)
        return _cached_key
    key_file = Path(os.environ.get(
        "NEXUS_MASTER_KEY_FILE",
        str(Path.home() / ".nexus-agent-os" / "master.key")))
    if key_file.exists():
        _cached_key = _decode_key(key_file.read_text(encoding="utf-8"))
    else:
        key = secrets.token_bytes(32)
        key_file.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(key_file.parent, 0o700)
        except OSError:
            pass
        # O_EXCL so two processes never race two different keys.
        fd = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(base64.b64encode(key).decode() + "\n")
        _cached_key = key
    return _cached_key


def _keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    out, counter = b"", 0
    while len(out) < length:
        out += hmac.new(key, b"nexus-enc-v1" + nonce +
                        counter.to_bytes(4, "big"), hashlib.sha256).digest()
        counter += 1
    return out[:length]


def encrypt(plaintext: str) -> str:
    if not plaintext or plaintext.startswith(_PREFIX):
        return plaintext
    key = master_key()
    nonce = secrets.token_bytes(16)
    data = plaintext.encode("utf-8")
    ct = bytes(a ^ b for a, b in zip(data, _keystream(key, nonce, len(data))))
    tag = hmac.new(key, b"nexus-mac-v1" + nonce + ct,
                   hashlib.sha256).digest()[:16]
    return _PREFIX + base64.b64encode(nonce + tag + ct).decode()


def decrypt(value: str) -> str:
    """Decrypt an enc:v1: value; plaintext passes through (legacy .env).
    Tampered/wrong-key values raise ValueError — never silently used."""
    if not value or not value.startswith(_PREFIX):
        return value
    try:
        blob = base64.b64decode(value[len(_PREFIX):], validate=True)
        nonce, tag, ct = blob[:16], blob[16:32], blob[32:]
    except Exception as e:
        raise ValueError("corrupt encrypted secret") from e
    key = master_key()
    expected = hmac.new(key, b"nexus-mac-v1" + nonce + ct,
                        hashlib.sha256).digest()[:16]
    if not hmac.compare_digest(tag, expected):
        raise ValueError("encrypted secret failed integrity check "
                         "(wrong master key or tampered .env)")
    data = bytes(a ^ b for a, b in zip(ct, _keystream(key, nonce, len(ct))))
    return data.decode("utf-8")


def encrypt_bytes(data: bytes) -> bytes:
    """Authenticated encryption for binary blobs (Postgres state sync).
    Returns nonce|tag|ciphertext; integrity checked on decrypt."""
    key = master_key()
    nonce = secrets.token_bytes(16)
    ct = bytes(a ^ b for a, b in zip(data, _keystream(key, nonce, len(data))))
    tag = hmac.new(key, b"nexus-mac-v1" + nonce + ct,
                   hashlib.sha256).digest()[:16]
    return nonce + tag + ct


def decrypt_bytes(blob: bytes) -> bytes:
    if len(blob) < 32:
        raise ValueError("corrupt encrypted blob")
    nonce, tag, ct = blob[:16], blob[16:32], blob[32:]
    key = master_key()
    expected = hmac.new(key, b"nexus-mac-v1" + nonce + ct,
                        hashlib.sha256).digest()[:16]
    if not hmac.compare_digest(tag, expected):
        raise ValueError("encrypted blob failed integrity check "
                         "(wrong master key or tampered data)")
    return bytes(a ^ b for a, b in zip(ct, _keystream(key, nonce, len(ct))))


def encrypt_env_file(path: Path) -> int:
    """Migrate plaintext secret values in an .env file to enc:v1: form.
    Returns how many values were encrypted. File ends up chmod 600."""
    path = Path(path)
    if not path.exists():
        return 0
    lines = path.read_text(encoding="utf-8").splitlines()
    changed, out = 0, []
    for line in lines:
        stripped = line.strip()
        if "=" in stripped and not stripped.startswith("#"):
            name, _, value = stripped.partition("=")
            name, value = name.strip(), value.strip().strip('"').strip("'")
            if is_secret_name(name) and value and \
                    not value.startswith(_PREFIX):
                out.append(f"{name}={encrypt(value)}")
                changed += 1
                continue
        out.append(line)
    if changed:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text("\n".join(out).rstrip() + "\n", encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return changed
