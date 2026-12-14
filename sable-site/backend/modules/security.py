"""Sable security: path confinement, user isolation, secret redaction, encryption at rest.

Encryption: stdlib-only authenticated stream (HMAC-SHA256 keystream + HMAC tag).
The master key lives in <data_dir>/.sable_secret with mode 600 (or env SABLE_SECRET).
This protects keys at rest on the local device; it is not a substitute for an OS keystore.
Keys are never written to logs/audit (see redact()).
"""
import base64, hashlib, hmac, os, re, secrets
from pathlib import Path

_SECRET = None

def init_secret(data_dir: Path):
    global _SECRET
    env = os.environ.get("SABLE_SECRET")
    if env:
        _SECRET = hashlib.sha256(env.encode()).digest(); return
    data_dir.mkdir(parents=True, exist_ok=True)
    p = data_dir / ".sable_secret"
    if p.exists():
        _SECRET = bytes.fromhex(p.read_text().strip())
    else:
        _SECRET = secrets.token_bytes(32)
        p.write_text(_SECRET.hex())
        try: os.chmod(p, 0o600)
        except OSError: pass

def _keystream(nonce: bytes, n: int) -> bytes:
    out, counter = b"", 0
    while len(out) < n:
        out += hmac.new(_SECRET, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        counter += 1
    return out[:n]

def encrypt(plaintext: str) -> str:
    if not plaintext: return ""
    nonce = secrets.token_bytes(16)
    data = plaintext.encode()
    cipher = bytes(a ^ b for a, b in zip(data, _keystream(nonce, len(data))))
    tag = hmac.new(_SECRET, nonce + cipher, hashlib.sha256).digest()[:16]
    return base64.b64encode(nonce + tag + cipher).decode()

def decrypt(token: str) -> str:
    if not token: return ""
    try:
        raw = base64.b64decode(token)
        nonce, tag, cipher = raw[:16], raw[16:32], raw[32:]
        expect = hmac.new(_SECRET, nonce + cipher, hashlib.sha256).digest()[:16]
        if not hmac.compare_digest(tag, expect): return ""
        return bytes(a ^ b for a, b in zip(cipher, _keystream(nonce, len(cipher)))).decode()
    except Exception:
        return ""

_SECRET_PATTERNS = [
    re.compile(r"(sk-[A-Za-z0-9_\-]{8,})"),
    re.compile(r"(?i)(api[_-]?key|access[_-]?key|token|secret|password|passwd)\s*[:=]\s*\S+"),
    re.compile(r"\b\d{6,}:[A-Za-z0-9_\-]{20,}\b"),          # telegram-style bot token
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9_\-\.]{12,}"),    # Authorization header
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),           # GitHub tokens
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),                     # AWS access key id
    re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}\b"),       # Slack tokens
    re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{5,}\b"),  # JWT
    re.compile(r"(?i)(authorization|cookie)\s*[:=]\s*\S+"),
]

def redact(text) -> str:
    s = str(text)
    for pat in _SECRET_PATTERNS:
        s = pat.sub("[REDACTED]", s)
    return s[:2000]

def sanitize_user(value) -> str:
    # Dots are stripped entirely: ".." as a user id must never become a
    # parent-directory workspace (user isolation / path traversal).
    u = re.sub(r"[^A-Za-z0-9_\-]", "_", str(value or "default"))[:64].strip("_-")
    return u or "default"

class PathEscape(Exception): pass

def safe_path(root: Path, rel: str) -> Path:
    """Resolve rel inside root; raise PathEscape on traversal/absolute escape."""
    root = root.resolve()
    rel = str(rel or ".").replace("\\", "/")
    if "\x00" in rel: raise PathEscape("invalid path")
    candidate = (root / rel.lstrip("/")).resolve() if not os.path.isabs(rel) else Path(rel).resolve()
    if candidate != root and root not in candidate.parents:
        raise PathEscape("path escapes workspace")
    return candidate
