"""Sable MCP client: real stdio JSON-RPC (newline-delimited) per MCP spec.
Spawns the configured server process, initialize -> notifications/initialized ->
tools/list (discover) / tools/call (approval-gated). Process is always terminated."""
import json, os, select, subprocess, tempfile, time, urllib.request
from . import db
from .security import (encrypt, decrypt, assert_public_url,
                       assert_https_or_local, bound_approvals_required,
                       safe_urlopen, _rlimits)

MAX_RESPONSE_BYTES = 4 * 1024 * 1024
_ENV_BLOCKED = ("LD_PRELOAD", "LD_LIBRARY_PATH", "DYLD_INSERT_LIBRARIES",
                "PYTHONPATH", "PYTHONSTARTUP", "NODE_OPTIONS", "SABLE_SECRET")

def _clean_env(raw):
    env = raw if isinstance(raw, dict) else {}
    return {str(k)[:64]: str(v)[:4096] for k, v in list(env.items())[:50]
            if str(k).upper() not in _ENV_BLOCKED}

def _stored_env(row):
    # Sealed per user (purpose mcp-env, context=server name). No plaintext
    # fallback: a planted plaintext env must not be honoured. Legacy rows
    # are converted by vault.migrate_at_rest() at startup.
    plain = decrypt(row["user_id"], "mcp-env", row["env"] or "", row["name"])
    try:
        return _clean_env(json.loads(plain or "{}"))
    except Exception:
        return {}

class MCPError(Exception): pass

def list_servers(user):
    out = []
    for r in db.query("SELECT * FROM mcp_servers WHERE user_id=? ORDER BY id", (user,)):
        out.append({"id": r["id"], "name": r["name"], "command": r["command"], "args": json.loads(r["args"]),
                    "enabled": bool(r["enabled"]), "tools": json.loads(r["tools"]),
                    "last_discovered_at": r["last_discovered_at"]})
    return out

def add_server(user, body):
    name = str(body.get("name") or "").strip(); command = str(body.get("command") or "").strip()
    if not name or not command: raise ValueError("name and command required")
    args = body.get("args") or []
    if isinstance(args, str): args = args.split()
    if not isinstance(args, list) or len(args) > 50:
        raise ValueError("args must be a list of at most 50")
    args = [str(a)[:1000] for a in args]
    if command.startswith(("http://", "https://")):
        try:
            assert_public_url(command)
            assert_https_or_local(command, "MCP server URL")
        except PermissionError as e:
            raise ValueError(str(e))
    db.execute("INSERT INTO mcp_servers(user_id,name,command,args,env,enabled,created_at) VALUES(?,?,?,?,?,?,?) "
               "ON CONFLICT(user_id,name) DO UPDATE SET command=excluded.command,args=excluded.args,env=excluded.env,enabled=excluded.enabled",
               (user, name, command, json.dumps(args),
                encrypt(user, "mcp-env", json.dumps(_clean_env(body.get("env"))), name),
                1 if body.get("enabled", True) else 0, db.now()))
    db.audit(user, "mcp.server.save", name)
    return [s for s in list_servers(user) if s["name"] == name][0]

def set_enabled(user, sid, enabled):
    if not db.query_one("SELECT id FROM mcp_servers WHERE id=? AND user_id=?", (sid, user)): return None
    db.execute("UPDATE mcp_servers SET enabled=? WHERE id=? AND user_id=?", (1 if enabled else 0, sid, user))
    db.audit(user, "mcp.server.toggle", f"id={sid} enabled={enabled}")
    return [s for s in list_servers(user) if s["id"] == sid][0]

def _get(user, sid):
    row = db.query_one("SELECT * FROM mcp_servers WHERE id=? AND user_id=?", (sid, user))
    if not row: raise MCPError("mcp server not found")
    if not row["enabled"]: raise MCPError("mcp server is disabled")
    return row

class _StdioClient:
    def __init__(self, row, timeout=10, cwd=None):
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), **_stored_env(row)}
        self.timeout = timeout; self._id = 0
        # cwd is the user's workspace (passed by the server), never the
        # backend directory that holds data/ and the secret file. Direct
        # module callers get a temp dir instead of inheriting server cwd.
        workdir = str(cwd) if cwd and os.path.isdir(str(cwd)) else tempfile.gettempdir()
        self.proc = subprocess.Popen([row["command"], *json.loads(row["args"])],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True, env=env,
                                     cwd=workdir, preexec_fn=_rlimits(20, 64))
    def request(self, method, params=None):
        self._id += 1; rid = self._id
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}) + "\n")
        self.proc.stdin.flush()
        deadline = time.time() + self.timeout
        while time.time() < deadline:
            ready, _, _ = select.select([self.proc.stdout], [], [], max(0, deadline - time.time()))
            if not ready: break
            line = self.proc.stdout.readline(MAX_RESPONSE_BYTES + 1)
            if len(line) > MAX_RESPONSE_BYTES:
                raise MCPError("MCP response exceeded 4MB cap")
            if not line: break
            try: msg = json.loads(line)
            except json.JSONDecodeError: continue
            if msg.get("id") == rid:
                if "error" in msg: raise MCPError(f"MCP error: {msg['error']}")
                return msg.get("result") or {}
        raise MCPError(f"MCP timeout waiting for {method}")
    def notify(self, method):
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method}) + "\n"); self.proc.stdin.flush()
    def handshake(self):
        info = self.request("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                                           "clientInfo": {"name": "sable-agent-v2", "version": "2.0.0"}})
        self.notify("notifications/initialized")
        return info
    def close(self):
        try: self.proc.terminate(); self.proc.wait(timeout=3)
        except Exception:
            try: self.proc.kill()
            except Exception: pass

def _http_rpc(row, method, params=None, notify=False):
    """Remote MCP over HTTP JSON-RPC (streamable-http style POST)."""
    url = row["command"]
    payload = {"jsonrpc": "2.0", "method": method, "params": params or {}}
    if not notify: payload["id"] = 1
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
    with safe_urlopen(req, timeout=15) as r:
        raw_bytes = r.read(MAX_RESPONSE_BYTES + 1)
        if len(raw_bytes) > MAX_RESPONSE_BYTES:
            raise MCPError("MCP response exceeded 4MB cap")
        raw = raw_bytes.decode("utf-8", "ignore")
    if notify: return {}
    for line in raw.splitlines():
        line = line[5:].strip() if line.startswith("data:") else line.strip()
        if not line: continue
        try: msg = json.loads(line)
        except Exception: continue
        if "error" in msg: raise MCPError(f"MCP error: {msg['error']}")
        return msg.get("result") or {}
    raise MCPError("empty MCP HTTP response")

def _is_http(row): return str(row["command"]).startswith(("http://", "https://"))

def discover(user, sid, approved=False, workspace=None):
    # Discover spawns the stdio server (code execution). Adding the server
    # already needed visible approval; in strict bound-approval mode each
    # discover additionally needs approved=true. The current frontend
    # sends {} (not touched in this batch), so default local mode records
    # the run in approvals/audit instead of breaking the button.
    if bound_approvals_required() and not approved:
        raise MCPError("approval_required: MCP discover spawns the server process; needs explicit user approval (approved=true)")
    db.execute("INSERT INTO approvals(user_id,action,detail,approved,created_at) VALUES(?,?,?,?,?)",
               (user, "mcp.discover", f"server={sid}", 1 if approved else 0, db.now()))
    row = _get(user, sid)
    if _is_http(row):
        info = _http_rpc(row, "initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                                             "clientInfo": {"name": "sable-code-full", "version": "1.0.0"}})
        _http_rpc(row, "notifications/initialized", notify=True)
        tools = (_http_rpc(row, "tools/list") or {}).get("tools", [])[:500]
        db.execute("UPDATE mcp_servers SET tools=?,last_discovered_at=? WHERE id=? AND user_id=?",
                   (json.dumps(tools), db.now(), sid, user))
        db.audit(user, "mcp.discover.http", f"{row['name']}: {len(tools)} tools")
        return {"server": row["name"], "transport": "http", "server_info": info.get("serverInfo", {}), "tools": tools}
    client = _StdioClient(row, cwd=workspace)
    try:
        info = client.handshake()
        tools = (client.request("tools/list") or {}).get("tools", [])[:500]
    finally: client.close()
    db.execute("UPDATE mcp_servers SET tools=?,last_discovered_at=? WHERE id=? AND user_id=?",
               (json.dumps(tools), db.now(), sid, user))
    db.audit(user, "mcp.discover", f"{row['name']}: {len(tools)} tools")
    return {"server": row["name"], "server_info": info.get("serverInfo", {}), "tools": tools}

def call_tool(user, sid, tool, arguments, approved, workspace=None):
    if not approved:
        db.execute("INSERT INTO approvals(user_id,action,detail,approved,created_at) VALUES(?,?,?,?,?)",
                   (user, "mcp.call", f"server={sid} tool={tool}", 0, db.now()))
        raise MCPError("approval_required: MCP tool call needs explicit user approval (approved=true)")
    row = _get(user, sid)
    if _is_http(row):
        _http_rpc(row, "initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                                      "clientInfo": {"name": "sable-code-full", "version": "1.0.0"}})
        _http_rpc(row, "notifications/initialized", notify=True)
        result = _http_rpc(row, "tools/call", {"name": tool, "arguments": arguments or {}})
    else:
        client = _StdioClient(row, cwd=workspace)
        try:
            client.handshake()
            result = client.request("tools/call", {"name": tool, "arguments": arguments or {}})
        finally: client.close()
    db.execute("INSERT INTO approvals(user_id,action,detail,approved,created_at) VALUES(?,?,?,?,?)",
               (user, "mcp.call", f"server={row['name']} tool={tool}", 1, db.now()))
    db.audit(user, "mcp.call", f"{row['name']}.{tool}")
    return {"server": row["name"], "tool": tool, "result": result}
