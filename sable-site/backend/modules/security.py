"""Sable security: path confinement, user isolation, secret redaction,
per-user envelope encryption at rest (modules/vault.py), SSRF guard,
server-bound approvals, bounded subprocess.

Encryption lives in vault.py: ChaCha20 (RFC 8439) + HMAC-SHA256
encrypt-then-MAC, HKDF key separation, random per-user DEK wrapped under a
master-derived KEK, AAD binding user+purpose+context. No AES library exists
in this environment (verified); see vault.py for the honest limits.
Keys/plaintext are never written to logs/audit (see redact()).
"""
import base64, hashlib, hmac, os, re, secrets
from pathlib import Path

from .vault import (VaultError, init_secret, encrypt, decrypt,
                    decrypt_strict, is_sealed, migrate_at_rest,
                    shred_user, rotate_master, approval_key)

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
    re.compile(r"sable2\.[A-Za-z0-9_\-]{16,}"),                    # our ciphertext
    re.compile(r"\bAIza[A-Za-z0-9_\-]{20,}\b"),                    # Google API key
    re.compile(r"\b(?:gsk|xai|pplx|hf|r8)_[A-Za-z0-9_\-]{16,}\b"),  # Groq/xAI/Perplexity/HF/Replicate
    re.compile(r"\bglpat-[A-Za-z0-9_\-]{16,}\b"),                  # GitLab PAT
    re.compile(r"(?i)\b(?:set-cookie|cookie)\s*:\s*[^\r\n]+"),
]

def redact(text, limit=2000) -> str:
    s = str(text)
    for pat in _SECRET_PATTERNS:
        s = pat.sub("[REDACTED]", s)
    return s[:limit] if limit else s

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

# ---------- SSRF guard + safe outbound HTTP ----------
import ipaddress, socket, subprocess, tempfile, urllib.error, urllib.parse, urllib.request

def private_fetch_blocked() -> bool:
    """Private/loopback outbound targets are blocked in cloud/multi-user
    mode (SABLE_REQUIRE_AUTH=1) or when explicitly requested. Local
    single-user mode may still reach the user's own LM Studio/Ollama/mock.
    SABLE_ALLOW_PRIVATE_FETCH=1 is an explicit local-dev opt-in that wins."""
    if os.environ.get("SABLE_ALLOW_PRIVATE_FETCH") == "1":
        return False
    return (os.environ.get("SABLE_REQUIRE_AUTH") == "1"
            or os.environ.get("SABLE_BLOCK_PRIVATE_FETCH") == "1")

def assert_public_url(url, allow_private=False, block_private=False):
    """Validate an outbound URL. Raises ValueError (bad URL) or
    PermissionError('ssrf_blocked: ...') for non-public targets when
    private fetching is blocked. URL credentials are always refused
    (they leak into logs/redirects)."""
    parsed = urllib.parse.urlparse(str(url or ""))
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("only http(s) URLs with a host are allowed")
    if parsed.username or parsed.password:
        raise ValueError("URLs with embedded credentials are refused")
    if allow_private:
        return parsed
    if not block_private and not private_fetch_blocked():
        return parsed
    if os.environ.get("SABLE_ALLOW_PRIVATE_FETCH") == "1":
        return parsed
    host = parsed.hostname
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80),
                                   proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        raise ValueError(f"cannot resolve host: {host}")
    if not infos:
        raise ValueError(f"cannot resolve host: {host}")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        # is_global is the real test: is_private misses CGNAT 100.64/10
        # (cloud metadata 100.100.100.200 lives there) and documentation/
        # benchmarking ranges. Anything not globally routable is refused.
        if not ip.is_global:
            raise PermissionError(f"ssrf_blocked: {host} resolves to non-public {ip}")
    return parsed

def is_local_host(host) -> bool:
    """Loopback/private literal IP or *.local / localhost name. Hostnames
    that merely resolve privately are NOT local here (DNS can lie)."""
    h = str(host or "").strip().lower().rstrip(".")
    if h in ("localhost",) or h.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private or ip.is_link_local

def assert_https_or_local(url, what="provider base_url"):
    """Credential-bearing endpoints must be https, except a local/LAN
    endpoint in local (non require-auth) mode (LM Studio/Ollama style).
    SABLE_ALLOW_HTTP_PROVIDER=1 is an explicit operator opt-in."""
    parsed = urllib.parse.urlparse(str(url or ""))
    if parsed.scheme == "https":
        return parsed
    if parsed.scheme != "http":
        raise ValueError(f"{what} must be https")
    if os.environ.get("SABLE_ALLOW_HTTP_PROVIDER") == "1":
        return parsed
    if os.environ.get("SABLE_REQUIRE_AUTH") != "1" and is_local_host(parsed.hostname):
        return parsed
    raise ValueError(
        f"{what} must be https (http would send credentials in cleartext); "
        "http is allowed only for a local/LAN endpoint in local mode")

# ---------- server-bound approvals ----------
# approved=true in a request body is a client claim. A bound approval is
# issued by the server (POST /api/approvals), HMAC-bound to
# user+action+detail-hash, single-use, short-lived. Enforcement is opt-in
# via SABLE_REQUIRE_BOUND_APPROVALS=1 because the current frontend sends
# approved=true directly; issuing/accepting tokens works either way.
import json as _json, threading as _threading, time as _time
_APPROVAL_TTL = 300
_approval_nonces = {}  # nonce -> expiry (single-use registry)
_approval_lock = _threading.Lock()

def cloud_exec_disabled() -> bool:
    """Multi-user cloud mode: free code execution runs as the server user
    with no per-user OS sandbox, so it stays off unless the operator
    explicitly opts in (SABLE_ALLOW_EXEC=1, single trusted user). Every
    execution entry point (terminal, pipeline, hooks, git, ffmpeg render)
    must check this itself -- route-level lists are bypassable via chat."""
    return (os.environ.get("SABLE_REQUIRE_AUTH") == "1"
            and os.environ.get("SABLE_ALLOW_EXEC") != "1")

def bound_approvals_required() -> bool:
    return os.environ.get("SABLE_REQUIRE_BOUND_APPROVALS") == "1"

def exec_approval_required() -> bool:
    """Device/terminal execution needs a server-bound, single-use approval
    token (not a client-claimed approved=true) whenever multi-user auth
    mode is on, or strict bound approvals are enabled. Local single-user
    mode keeps the visible confirm() -> approved=true flow."""
    return bound_approvals_required() or os.environ.get("SABLE_REQUIRE_AUTH") == "1"

def approval_detail(body) -> str:
    """Canonical detail hash a bound approval is tied to: the request body
    minus the approval fields themselves."""
    clean = {k: v for k, v in (body or {}).items()
             if k not in ("approved", "approval_token")}
    blob = _json.dumps(clean, ensure_ascii=False, sort_keys=True,
                       separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode()).hexdigest()

def _approval_mac(user, action, detail, nonce, expiry) -> str:
    msg = f"{user}\x00{action}\x00{detail}\x00{nonce}\x00{expiry}".encode()
    return hmac.new(approval_key(), msg, hashlib.sha256).hexdigest()

def issue_approval(user, action, detail) -> dict:
    nonce = secrets.token_hex(16)
    expiry = int(_time.time()) + _APPROVAL_TTL
    with _approval_lock:
        now = _time.time()
        for n in [n for n, e in _approval_nonces.items() if e < now]:
            _approval_nonces.pop(n, None)
        if len(_approval_nonces) > 10000:
            _approval_nonces.clear()
        _approval_nonces[nonce] = expiry
    mac = _approval_mac(user, str(action)[:200], str(detail)[:500], nonce, expiry)
    return {"approval_token": f"{nonce}.{expiry}.{mac}",
            "expires_in": _APPROVAL_TTL}

def consume_approval(user, action, detail, token) -> bool:
    """Verify + burn a bound approval token. Wrong user/action/detail,
    expired, forged, or replayed tokens all fail."""
    try:
        nonce, expiry_s, mac = str(token or "").split(".", 2)
        expiry = int(expiry_s)
    except (ValueError, AttributeError):
        return False
    if expiry < _time.time():
        return False
    expect = _approval_mac(user, str(action)[:200], str(detail)[:500],
                           nonce, expiry)
    if not hmac.compare_digest(mac, expect):
        return False
    with _approval_lock:
        return _approval_nonces.pop(nonce, None) is not None

_SENSITIVE_HEADERS = ("authorization", "x-api-key", "x-goog-api-key", "cookie")

class _GuardedRedirect(urllib.request.HTTPRedirectHandler):
    """Re-check every redirect hop against the SSRF guard and never forward
    credential headers to a different host (key-leak via open redirect)."""
    def __init__(self, allow_private=False, block_private=False):
        self._allow_private = allow_private
        self._block_private = block_private
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never downgrade https -> http: credential headers would travel
        # in cleartext even to the same host.
        if (urllib.parse.urlparse(req.full_url).scheme == "https"
                and urllib.parse.urlparse(newurl).scheme != "https"):
            raise PermissionError("ssrf_blocked: https downgrade redirect refused")
        assert_public_url(newurl, allow_private=self._allow_private,
                          block_private=self._block_private)
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is not None:
            old_host = urllib.parse.urlparse(req.full_url).hostname
            new_host = urllib.parse.urlparse(newurl).hostname
            if old_host != new_host:
                for h in list(new_req.headers):
                    if h.lower() in _SENSITIVE_HEADERS:
                        del new_req.headers[h]
                for h in list(new_req.unredirected_hdrs):
                    if h.lower() in _SENSITIVE_HEADERS:
                        del new_req.unredirected_hdrs[h]
        return new_req

def safe_urlopen(req, timeout=30, allow_private=False, block_private=False):
    """urlopen with SSRF-checked redirects + credential stripping."""
    assert_public_url(req.full_url, allow_private=allow_private,
                      block_private=block_private)
    opener = urllib.request.build_opener(
        _GuardedRedirect(allow_private, block_private))
    return opener.open(req, timeout=timeout)

_SECRET_KEY_RE = re.compile(r"(?i)api[_-]?key|access[_-]?key|token|secret|password|passwd|authorization|cookie")

def strip_secrets(obj, _depth=0):
    """Deep-copy obj with secret-shaped keys removed (for payloads that get
    persisted, e.g. runtime task/schedule rows)."""
    if _depth > 6:
        return None
    if isinstance(obj, dict):
        return {k: strip_secrets(v, _depth + 1) for k, v in obj.items()
                if not _SECRET_KEY_RE.search(str(k))}
    if isinstance(obj, list):
        return [strip_secrets(v, _depth + 1) for v in obj[:100]]
    if isinstance(obj, str):
        return obj[:20000]
    return obj

# ---------- bounded subprocess ----------
def _rlimits(cpu_seconds=20, file_mb=64, mem_mb=None):
    def apply():
        try:
            import resource
            resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds + 5))
            resource.setrlimit(resource.RLIMIT_FSIZE, (file_mb * 1024 * 1024,) * 2)
            if mem_mb:  # only for Python children; Go/Node reserve >4GB VA
                resource.setrlimit(resource.RLIMIT_AS, (mem_mb * 1024 * 1024,) * 2)
            resource.setrlimit(resource.RLIMIT_NOFILE, (256, 256))
        except Exception:
            pass
    return apply

def run_capped(argv, cwd=None, env=None, timeout=10, input_text=None,
               cap=65536, cpu_seconds=20, mem_mb=None, merge_stderr=True):
    """Run argv (no shell) capturing at most `cap` bytes of combined output
    via a temp file, so a command printing gigabytes cannot OOM the
    backend. Returns (returncode, output_text, truncated). Raises
    subprocess.TimeoutExpired on timeout (process killed)."""
    with tempfile.TemporaryFile() as sink, tempfile.TemporaryFile() as err_sink:
        proc = subprocess.Popen(argv, cwd=cwd, env=env,
                                stdin=subprocess.PIPE if input_text is not None else subprocess.DEVNULL,
                                stdout=sink,
                                stderr=subprocess.STDOUT if merge_stderr else err_sink,
                                text=True,
                                preexec_fn=_rlimits(cpu_seconds, 64, mem_mb))
        try:
            proc.communicate(input=input_text, timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            try: proc.wait(timeout=3)
            except Exception: pass
            raise
        size = sink.tell()
        sink.seek(0)
        out = sink.read(cap).decode("utf-8", "replace") if isinstance(sink.read(0), bytes) else ""
        # TemporaryFile opened binary by default; read bytes then decode.
        return proc.returncode, out, size > cap
