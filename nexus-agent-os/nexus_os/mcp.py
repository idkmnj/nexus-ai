"""MCP (Model Context Protocol) client over stdio JSON-RPC.

Connects to external MCP servers (command from config), lists their tools,
and registers them into the ToolRegistry — new integrations without
touching core code.
"""
import json
import subprocess


class MCPClient:
    def __init__(self, command):
        """command: list like ["npx", "-y", "@modelcontextprotocol/server-filesystem", "."]"""
        self.command = command
        self.proc = None
        self._id = 0

    def start(self):
        self.proc = subprocess.Popen(
            self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, bufsize=1)
        self._call("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "nexus-agent-os", "version": "1.0"},
        })
        self._notify("notifications/initialized", {})
        return self

    def _send(self, payload):
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()

    def _notify(self, method, params):
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def _call(self, method, params):
        self._id += 1
        self._send({"jsonrpc": "2.0", "id": self._id, "method": method, "params": params})
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("MCP server closed the connection")
            data = json.loads(line)
            if data.get("id") == self._id:
                if "error" in data:
                    raise RuntimeError(f"MCP error: {data['error']}")
                return data.get("result", {})

    def list_tools(self):
        return self._call("tools/list", {}).get("tools", [])

    def call_tool(self, name, arguments):
        result = self._call("tools/call", {"name": name, "arguments": arguments or {}})
        parts = [c.get("text", "") for c in result.get("content", []) if c.get("type") == "text"]
        return "\n".join(parts) or json.dumps(result)[:4000]

    def register_into(self, registry, prefix="mcp_"):
        for tool in self.list_tools():
            name = prefix + tool["name"]
            registry.register(
                name, tool.get("description", "MCP tool"),
                lambda _n=tool["name"], **kw: self.call_tool(_n, kw))
        return registry

    def stop(self):
        if self.proc:
            self.proc.terminate()
            self.proc = None
