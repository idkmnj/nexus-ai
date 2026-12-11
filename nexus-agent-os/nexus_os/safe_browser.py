"""Safe browser fetch (Python mirror of safeBrowser.js).

Strong SSRF defence, no opt-out: http/https only, standard ports,
no URL credentials, every DNS answer must be public unicast
(private/loopback/link-local/metadata/CGNAT/NAT64/mapped/reserved
blocked), connection pinned to a validated IP with Host header +
TLS servername (certificate verified against the real name),
manual redirects re-validated per hop, no cookies/auth forwarded,
timeout + size cap + text content-types only, secrets redacted.
Render mode needs Playwright+Chromium; without it, it reports
unavailable instead of failing open.
"""
import html as html_mod
import http.client
import ipaddress
import os
import re
import socket
import ssl
from urllib.parse import urljoin, urlparse

from .security import redact

_BLOCKED_HOSTS = {"localhost", "metadata", "metadata.google.internal",
                  "instance-data"}


class SafeBrowserError(Exception):
    def __init__(self, message, status=400, code="blocked"):
        super().__init__(message)
        self.status, self.code = status, code


def ip_blocked(ip_text):
    try:
        ip = ipaddress.ip_address(ip_text)
    except ValueError:
        return True
    mapped = getattr(ip, "ipv4_mapped", None) or getattr(ip, "sixtofour", None)
    if mapped is not None:
        ip = mapped
    if ip in ipaddress.ip_network("100.64.0.0/10"):
        return True
    if isinstance(ip, ipaddress.IPv6Address) and \
            ip in ipaddress.ip_network("64:ff9b::/96"):
        return True
    return not ip.is_global or ip.is_private or ip.is_loopback or \
        ip.is_link_local or ip.is_multicast or ip.is_reserved or \
        ip.is_unspecified


def parse_safe_url(raw):
    parsed = urlparse(str(raw or ""))
    if parsed.scheme not in ("http", "https"):
        raise SafeBrowserError("only http/https URLs")
    if parsed.username or parsed.password:
        raise SafeBrowserError("URL credentials are not allowed")
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host or host in _BLOCKED_HOSTS or host.endswith(".localhost") \
            or host.endswith(".local") or host.endswith(".internal") \
            or host == "tiktok.com" or host.endswith(".tiktok.com") \
            or host == "instagram.com" or host.endswith(".instagram.com"):
        raise SafeBrowserError("host blocked")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if port != (443 if parsed.scheme == "https" else 80):
        raise SafeBrowserError("only standard ports 80/443")
    return parsed, host


def validate_public_url(raw, resolver=None):
    parsed, host = parse_safe_url(raw)
    try:
        ipaddress.ip_address(host)
        addresses = [host]
    except ValueError:
        resolve = resolver or (
            lambda h: [info[4][0] for info in
                       socket.getaddrinfo(h, None, proto=socket.IPPROTO_TCP)])
        try:
            addresses = list(dict.fromkeys(resolve(host)))
        except (socket.gaierror, UnicodeError):
            raise SafeBrowserError("host does not resolve", 502, "dns")
        if not addresses:
            raise SafeBrowserError("host does not resolve", 502, "dns")
    for address in addresses:
        if ip_blocked(address):
            raise SafeBrowserError(
                "private/reserved address blocked (SSRF)", 403, "ssrf")
    return parsed, host, addresses


def _pinned_request(parsed, host, address, timeout, max_bytes):
    is_https = parsed.scheme == "https"
    port = 443 if is_https else 80
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect((address, port))
        if is_https:
            context = ssl.create_default_context()
            sock = context.wrap_socket(
                sock, server_hostname=None if _is_ip(host) else host)
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
        conn.sock = sock
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        conn.request("GET", path, headers={
            "Host": parsed.netloc,
            "User-Agent": "NEXUS-SafeBrowser/1.0",
            "Accept": "text/html,application/xhtml+xml,text/plain,"
                      "application/json;q=0.9,*/*;q=0.5",
            "Accept-Encoding": "identity",
            "Connection": "close",
        })
        resp = conn.getresponse()
        body = resp.read(max_bytes + 1)
        if len(body) > max_bytes:
            raise SafeBrowserError("response too large", 502, "size")
        headers = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, headers, body
    except SafeBrowserError:
        raise
    except (OSError, ssl.SSLError, http.client.HTTPException) as e:
        raise SafeBrowserError(f"fetch failed: {redact(str(e))[:200]}",
                               502, "fetch")
    finally:
        try:
            sock.close()
        except OSError:
            pass


def _is_ip(host):
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


_TEXT_TYPES = re.compile(r"^(text/|application/(json|xml|xhtml\+xml))", re.I)


def html_to_text(body, base_url):
    title_match = re.search(r"<title[^>]*>(.*?)</title>", body,
                            re.I | re.S)
    title = redact(re.sub(r"\s+", " ", re.sub(
        r"<[^>]+>", " ", title_match.group(1))).strip())[:300] \
        if title_match else ""
    links = []
    for href, text in re.findall(
            r'<a\s[^>]*href\s*=\s*["\']([^"\']+)["\'][^>]*>(.*?)</a>',
            body, re.I | re.S):
        url = urljoin(base_url, href)
        if urlparse(url).scheme in ("http", "https") and len(links) < 30:
            links.append({"url": redact(url)[:500],
                          "text": re.sub(r"\s+", " ", re.sub(
                              r"<[^>]+>", " ", text)).strip()[:120]})
    text = re.sub(r"(?is)<(script|style|noscript|svg|iframe).*?</\1>",
                  " ", body)
    text = re.sub(r"(?s)<!--.*?-->", " ", text)
    text = html_mod.unescape(re.sub(r"(?s)<[^>]+>", " ", text))
    return title, redact(re.sub(r"\s+", " ", text).strip()), links


def safe_fetch(raw_url, resolver=None, request_impl=None, timeout=15,
               max_bytes=1_000_000, max_redirects=5, max_text=12000):
    current = str(raw_url or "")
    for hop in range(max_redirects + 1):
        parsed, host, addresses = validate_public_url(current, resolver)
        if request_impl:
            status, headers, body = request_impl(parsed, host, addresses)
        else:
            status, headers, body = _pinned_request(
                parsed, host, addresses[0], timeout, max_bytes)
        if status in (301, 302, 303, 307, 308) and headers.get("location"):
            if hop == max_redirects:
                raise SafeBrowserError("too many redirects", 502, "redirect")
            current = urljoin(current, headers["location"])
            continue
        ctype = headers.get("content-type", "text/html")
        if not _TEXT_TYPES.match(ctype):
            raise SafeBrowserError(
                f"content-type not allowed: {ctype.split(';')[0]}",
                415, "content_type")
        text_body = body.decode("utf-8", "replace") \
            if isinstance(body, bytes) else str(body)
        if "html" in ctype or "<" in text_body:
            title, text, links = html_to_text(text_body, current)
        else:
            title, links = "", []
            text = redact(re.sub(r"\s+", " ", text_body).strip())
        return {"ok": True, "mode": "fetch", "status": status,
                "finalUrl": redact(current), "title": title,
                "text": text[:max_text], "links": links,
                "truncated": len(text) > max_text}
    raise SafeBrowserError("too many redirects", 502, "redirect")


def playwright_status(env=None):
    env = env or os.environ
    try:
        import playwright  # noqa: F401
    except ImportError:
        return {"available": False,
                "reason": "playwright not installed (JS stack: "
                          "playwright-core; set CHROMIUM_PATH)"}
    exe = env.get("CHROMIUM_PATH") or env.get("PLAYWRIGHT_CHROMIUM_PATH")
    if exe and os.path.exists(exe):
        return {"available": True, "executablePath": exe}
    return {"available": False, "reason": "no Chromium binary"}


def safe_browse(raw_url, mode="fetch", **kwargs):
    if mode == "render":
        status = playwright_status()
        if not status["available"]:
            raise SafeBrowserError(
                f"render unavailable: {status['reason']}",
                503, "render_unavailable")
        # Python render intentionally not duplicated: JS stack owns
        # Playwright; Python fetch remains fully SSRF-safe.
        raise SafeBrowserError(
            "render via JS stack only", 503, "render_unavailable")
    return safe_fetch(raw_url, **kwargs)


def fetch_binary(raw_url, resolver=None, request_impl=None, timeout=30,
                 max_bytes=20 * 1024 * 1024, max_redirects=5,
                 allowed_prefixes=("image/",)):
    """SSRF-safe binary fetch for media generation results.

    Same public-only pinned-IP validation as safe_fetch, manual
    redirects re-validated, content-type must match an allowed
    prefix, size capped. Returns (bytes, content_type, final_url).
    """
    from urllib.parse import urljoin as _join
    current = str(raw_url or "")
    for hop in range(max_redirects + 1):
        parsed, host, addresses = validate_public_url(current, resolver)
        if request_impl:
            status, headers, body = request_impl(parsed, host, addresses)
        else:
            status, headers, body = _pinned_request(
                parsed, host, addresses[0], timeout, max_bytes)
        if status in (301, 302, 303, 307, 308) and headers.get("location"):
            if hop == max_redirects:
                raise SafeBrowserError("too many redirects", 502, "redirect")
            current = _join(current, headers["location"])
            continue
        ctype = (headers.get("content-type") or "").split(";")[0].strip()
        if allowed_prefixes and not any(
                ctype.startswith(p) for p in allowed_prefixes):
            raise SafeBrowserError(
                f"content-type not allowed: {ctype or 'missing'}",
                415, "content_type")
        if len(body) > max_bytes:
            raise SafeBrowserError("media too large", 502, "size")
        return body, ctype, redact(current)
    raise SafeBrowserError("too many redirects", 502, "redirect")
