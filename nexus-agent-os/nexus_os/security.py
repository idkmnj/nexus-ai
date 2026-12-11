"""Security helpers: secret redaction, dangerous-command detection,
SSRF guard for server-side fetches, and a small rate limiter."""
import ipaddress
import re
import threading
import time
from urllib.parse import urlparse

_SECRET_PATTERNS = [
    re.compile(r"(nx_live_[A-Za-z0-9_\-]{16,})"),        # NEXUS system API token
    re.compile(r"(sk-[A-Za-z0-9_\-]{16,})"),
    re.compile(r"(gsk_[A-Za-z0-9_\-]{16,})"),
    re.compile(r"(ghp_[A-Za-z0-9_\-]{16,})"),
    re.compile(r"(AIza[A-Za-z0-9_\-]{20,})"),            # Google API key
    re.compile(r"(xox[baprs]-[A-Za-z0-9\-]{10,})"),      # Slack token
    re.compile(r"(AKIA[A-Z0-9]{16})"),                    # AWS access key id
    re.compile(r"(enc:v1:[A-Za-z0-9+/=]+)"),              # vault ciphertext
    re.compile(r"(\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{6,}\b)"),  # JWT
    re.compile(r"(\b\d{8,10}:[A-Za-z0-9_\-]{30,}\b)"),  # telegram-style bot token
    re.compile(r"(\b[\w-]{24}\.[\w-]{6}\.[\w-]{27,}\b)"),  # discord bot token
    re.compile(r"(\bEAA[A-Za-z0-9]{20,}\b)"),          # whatsapp/meta token
    re.compile(r"(\bsk-ant-[A-Za-z0-9_\-]{16,}\b)"),   # anthropic key
    re.compile(r"(?i)((?:api[_-]?key|token|secret|password)\s*[:=]\s*)(\S+)"),
    re.compile(r"(?i)(authorization\s*:\s*bearer\s+)(\S+)"),
    re.compile(r"(?i)(x-api-key\s*:\s*)(\S+)"),
    # Credential-bearing URLs (Neon DATABASE_URL etc.): keep scheme/host
    # shape for debugging, never the password.
    re.compile(r"((?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis)://[^\s:/@]+:)([^\s@]+)(@)"),
    re.compile(r"((?:https?)://[^\s:/@]+:)([^\s@]+)(@)"),
]

DANGEROUS_PATTERNS = [
    r"\brm\s+(-[a-z]*r[a-z]*f|-[a-z]*f[a-z]*r)\b",
    r"\brm\s+-rf\s+/\b", r"\bmkfs\b", r"\bdd\s+.*of=/dev/",
    r":\(\)\s*\{", r"\bshutdown\b", r"\breboot\b",
    r"\bchmod\s+-R\s+777\s+/", r"\bchown\s+-R\b.*\s+/",
    r">\s*/dev/sd", r"\bcurl\b.*\|\s*(sh|bash)", r"\bwget\b.*\|\s*(sh|bash)",
    r"\bDROP\s+(TABLE|DATABASE)\b", r"\bformat\s+[a-z]:",
]
_DANGEROUS = [re.compile(p, re.IGNORECASE) for p in DANGEROUS_PATTERNS]


def redact(text: str) -> str:
    if not isinstance(text, str):
        text = str(text)
    for pat in _SECRET_PATTERNS:
        if pat.groups >= 3:
            text = pat.sub(
                lambda m: m.group(1) + "[REDACTED]" + m.group(3), text)
        elif pat.groups >= 2:
            text = pat.sub(lambda m: m.group(1) + "[REDACTED]", text)
        else:
            text = pat.sub("[REDACTED]", text)
    return text


def is_dangerous(command: str) -> bool:
    return any(p.search(command or "") for p in _DANGEROUS)


# Tiered security: safe (run) / sensitive (owner approval) / dangerous
# (approval + explicit warning; denied by default in sandboxes).
_SENSITIVE_PATTERNS = [
    r"\brm\b", r"\bmv\b", r"\bchmod\b", r"\bchown\b", r"\bsudo\b",
    r"\bkill\b", r"\bapt(-get)?\s+(install|remove)\b", r"\bpip\s+install\b",
    r"\bnpm\s+install\b", r">\s*/", r"\bgit\s+push\b", r"\bssh\b",
    r"\bscp\b", r"\bcrontab\b", r"\bsystemctl\b",
]
_SENSITIVE = [re.compile(p, re.IGNORECASE) for p in _SENSITIVE_PATTERNS]


def classify_command(command: str) -> str:
    """Return 'safe' | 'sensitive' | 'dangerous'."""
    if is_dangerous(command):
        return "dangerous"
    if any(p.search(command or "") for p in _SENSITIVE):
        return "sensitive"
    return "safe"


# --- SSRF guard -------------------------------------------------------------
# Server-side fetches (web_fetch, provider Base URL) must never reach cloud
# metadata / link-local services. Loopback/private stay allowed because
# local models (Ollama/vLLM on 127.0.0.1) are a headline feature; set
# NEXUS_BLOCK_PRIVATE_URLS=1 in multi-tenant production to block those too.
_METADATA_HOSTS = {"metadata.google.internal", "metadata", "instance-data"}


def ssrf_block_reason(url: str):
    """Return a reason string if the URL targets a forbidden host."""
    import os
    try:
        parsed = urlparse(url or "")
    except ValueError:
        return "bad url"
    if parsed.scheme not in ("http", "https"):
        return "only http/https URLs"
    host = (parsed.hostname or "").lower()
    if not host:
        return "missing host"
    if host in _METADATA_HOSTS:
        return "cloud metadata host blocked"
    block_private = os.environ.get("NEXUS_BLOCK_PRIVATE_URLS") == "1"
    if host == "localhost" or host.endswith(".localhost"):
        # Name form of loopback: must obey the same policy as 127.0.0.1
        # (previously a bypass when private URLs were blocked).
        return ("private/loopback address blocked by server policy"
                if block_private else None)
    ips = []
    try:
        ips = [ipaddress.ip_address(host)]
    except ValueError:
        # DNS name: resolve and judge the actual addresses, so a public
        # name pointing at metadata/private space is refused too.
        # (Residual TOCTOU/rebinding between check and connect remains;
        # NEXUS_SSRF_DNS_CHECK=0 opts out on offline/air-gapped hosts.)
        if os.environ.get("NEXUS_SSRF_DNS_CHECK") != "0":
            import socket
            try:
                infos = socket.getaddrinfo(host, None)
            except (socket.gaierror, UnicodeError):
                infos = []  # unresolvable: the fetch itself will fail
            for info in infos:
                try:
                    ips.append(ipaddress.ip_address(info[4][0]))
                except ValueError:
                    pass
    for ip in ips:
        mapped = getattr(ip, "ipv4_mapped", None) or getattr(ip, "sixtofour", None)
        if mapped is not None:
            ip = mapped
        if ip in ipaddress.ip_network("100.64.0.0/10") or \
                ip in ipaddress.ip_network("64:ff9b::/96"):
            return "CGNAT/NAT64 address blocked"
        if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
            return "link-local/metadata address blocked"
        if str(ip) in ("100.100.100.200", "fd00:ec2::254"):
            return "cloud metadata address blocked"
        # 198.18.0.0/15 is the benchmarking range many fake-IP DNS
        # proxies answer with for PUBLIC names; it is not LAN space.
        if block_private and ip not in ipaddress.ip_network("198.18.0.0/15") \
                and (ip.is_private or ip.is_loopback):
            return "private/loopback address blocked by server policy"
    return None


class RateLimiter:
    """Sliding-window limiter for auth/pairing attempts (in-memory).

    Keyed by e.g. username or 'pairing'. After max_hits failures inside
    the window, further attempts are refused until the window slides."""

    def __init__(self, max_hits: int = 10, window: float = 600):
        self.max_hits, self.window = max_hits, window
        self._hits = {}
        self._lock = threading.Lock()

    def _prune(self, key, now):
        hits = [t for t in self._hits.get(key, []) if now - t < self.window]
        self._hits[key] = hits
        return hits

    def allowed(self, key: str) -> bool:
        with self._lock:
            return len(self._prune(key, time.time())) < self.max_hits

    def record_failure(self, key: str):
        with self._lock:
            self._prune(key, time.time()).append(time.time())

    def reset(self, key: str):
        with self._lock:
            self._hits.pop(key, None)
