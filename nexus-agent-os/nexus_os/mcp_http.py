"""MCP over HTTP with SSRF allowlist.

Only hosts on the operator allowlist (env MCP_ALLOWLIST, comma
separated exact hosts or *.suffix) may be contacted, and every
address must still pass the strong SSRF validation (public only,
pinned IP, standard ports, no credentials, no redirects).
TikTok/Instagram domains are always excluded, even if allowlisted.
Auth token comes from env MCP_AUTH_TOKEN only, never logged.
"""
import http.client
import json
import os
import socket
import ssl

from .safe_browser import SafeBrowserError, validate_public_url, _is_ip
from .security import redact

_EXCLUDED = ("tiktok.com", "instagram.com")


def allowlist(env=None):
    env = env or os.environ
    return [h.strip().lower() for h in
            str(env.get("MCP_ALLOWLIST", "")).split(",") if h.strip()]


def host_allowed(host, env=None):
    host = str(host or "").lower().rstrip(".")
    if any(host == d or host.endswith("." + d) for d in _EXCLUDED):
        return False
    for entry in allowlist(env):
        if entry.startswith("*."):
            if host.endswith(entry[1:]) and host != entry[2:]:
                return True
        elif host == entry:
            return True
    return False


def validate_mcp_url(url, env=None, resolver=None):
    parsed, host, addresses = validate_public_url(url, resolver)
    if not host_allowed(host, env):
        raise SafeBrowserError(
            "MCP host not on allowlist (MCP_ALLOWLIST)", 403, "allowlist")
    return parsed, host, addresses


class MCPHttpClient:
    def __init__(self, url, env=None, resolver=None, request_impl=None,
                 timeout=20):
        self.env = env or os.environ
        self.parsed, self.host, self.addresses = validate_mcp_url(
            url, self.env, resolver)
        self.url = url
        self.request_impl = request_impl
        self.timeout = timeout
        self._id = 0

    def _post(self, payload):
        if self.request_impl:
            return self.request_impl(payload)
        parsed, host, address = self.parsed, self.host, self.addresses[0]
        is_https = parsed.scheme == "https"
        port = 443 if is_https else 80
        family = socket.AF_INET6 if ":" in address else socket.AF_INET
        sock = socket.socket(family, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        try:
            sock.connect((address, port))
            if is_https:
                sock = ssl.create_default_context().wrap_socket(
                    sock, server_hostname=None if _is_ip(host) else host)
            conn = http.client.HTTPConnection(host, port,
                                              timeout=self.timeout)
            conn.sock = sock
            headers = {"Host": parsed.netloc,
                       "Content-Type": "application/json",
                       "Accept": "application/json",
                       "Connection": "close"}
            token = self.env.get("MCP_AUTH_TOKEN")
            if token:
                headers["Authorization"] = f"Bearer {token}"
            path = parsed.path or "/"
            if parsed.query:
                path += "?" + parsed.query
            conn.request("POST", path, body=json.dumps(payload),
                         headers=headers)
            resp = conn.getresponse()
            body = resp.read(1_000_001)
            if len(body) > 1_000_000:
                raise SafeBrowserError("MCP response too large", 502, "size")
            if resp.status in (301, 302, 303, 307, 308):
                raise SafeBrowserError("MCP redirects not followed",
                                       502, "redirect")
            if resp.status >= 400:
                raise SafeBrowserError(
                    f"MCP HTTP {resp.status}: "
                    f"{redact(body.decode('utf-8', 'replace'))[:200]}",
                    502, "mcp_http")
            return json.loads(body.decode("utf-8", "replace") or "{}")
        finally:
            try:
                sock.close()
            except OSError:
                pass

    def _call(self, method, params):
        self._id += 1
        data = self._post({"jsonrpc": "2.0", "id": self._id,
                           "method": method, "params": params or {}})
        if data.get("error"):
            raise RuntimeError(
                f"MCP error: {redact(str(data['error']))[:300]}")
        return data.get("result", {})

    def initialize(self):
        return self._call("initialize", {
            "protocolVersion": "2024-11-05", "capabilities": {},
            "clientInfo": {"name": "nexus-agent-os", "version": "1.0"}})

    def list_tools(self):
        return self._call("tools/list", {}).get("tools", [])

    def call_tool(self, name, arguments=None):
        result = self._call("tools/call", {"name": name,
                                           "arguments": arguments or {}})
        parts = [c.get("text", "") for c in result.get("content", [])
                 if c.get("type") == "text"]
        return redact("\n".join(parts) or json.dumps(result)[:4000])

    def register_into(self, registry, prefix="mcp_"):
        for tool in self.list_tools():
            name = prefix + tool["name"]
            registry.register(
                name, tool.get("description", "MCP tool"),
                lambda _n=tool["name"], **kw: self.call_tool(_n, kw))
        return registry
