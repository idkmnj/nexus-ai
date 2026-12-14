"""Sable global standards layer: OpenAI-compatible API + MCP server.

OpenAI-compatible (so any OpenAI SDK/client worldwide can point at Sable):
  GET  /v1/models                 list models (sable, sable-team, + user providers)
  GET  /v1/models/{id}
  POST /v1/chat/completions       messages[] in, chat.completion out;
                                  stream=true -> SSE chat.completion.chunk
Errors use the OpenAI envelope {error:{message,type,param,code}}.
Auth is Sable's own (session cookie / Bearer session / X-Sable-User in
local mode; SABLE_REQUIRE_AUTH=1 enforces login). No key is planted:
the brain behind "sable" is still API(user key) -> Colab -> Ollama -> rules.

MCP server (Model Context Protocol, JSON-RPC 2.0 over HTTP):
  POST /api/mcp/rpc   initialize | ping | tools/list | tools/call |
                      prompts/list | resources/list | notifications/*
Tools exposed are the safe local ones (memory search/save, skills find,
deterministic power tools, doctor, time/i18n). Sensitive actions still
need approved=true inside arguments and guests stay limited; blocked
skills stay locked. Protocol versions negotiated: 2025-03-26, 2024-11-05.
"""
import json, time, uuid
from . import db, memory, skills, powertools, providers, i18n
from .security import redact

MODELS = [
    {"id": "sable", "object": "model", "owned_by": "sable",
     "description": "Sable agent: routed API(user key) -> Colab -> Ollama -> local rules/tools."},
    {"id": "sable-team", "object": "model", "owned_by": "sable",
     "description": "Sable 9-agent pipeline (planner..coordinator) with real QA."},
]
MCP_PROTOCOLS = ("2025-03-26", "2024-11-05")

def _created():
    return int(time.time())

def list_models(user):
    out = [dict(m, created=_created()) for m in MODELS]
    seen = {m["id"] for m in out}
    for p in providers.list_providers(user)["configured"]:
        if not p.get("model"):
            continue
        model_id = p["model"]
        if model_id in seen:
            # Same model id on two providers (or colliding with the
            # reserved sable/sable-team ids): the old de-dupe silently
            # hid every later registration. Namespace the colliding
            # entry as "<provider-name>::<model>" so it stays listed
            # and selectable; chat_completions parses it back.
            model_id = f"{p['name']}::{p['model']}"
            if model_id in seen:
                continue
        seen.add(model_id)
        out.append({"id": model_id, "object": "model", "created": _created(),
                    "owned_by": p["type"],
                    "description": f"User-configured provider '{p['name']}' (own key, session/encrypted)."})
    return {"object": "list", "data": out}

def get_model(user, model_id):
    for m in list_models(user)["data"]:
        if m["id"] == model_id:
            return m
    return None

def openai_error(status, message, code="invalid_request", err_type="invalid_request_error"):
    return status, {"error": {"message": redact(message)[:500], "type": err_type,
                              "param": None, "code": code}}

def _messages_to_prompt(messages):
    """OpenAI messages[] -> (system, last user text, history note)."""
    if not isinstance(messages, list) or not messages:
        raise ValueError("messages must be a non-empty array")
    system_parts, history, last_user = [], [], ""
    for m in messages[-50:]:  # bounded context window
        if not isinstance(m, dict):
            continue
        role = str(m.get("role") or "user")
        content = m.get("content")
        if isinstance(content, list):  # content parts: text only, honest skip
            content = " ".join(str(p.get("text", "")) for p in content
                               if isinstance(p, dict) and p.get("type") == "text")
        content = str(content or "")[:8000]
        if role == "system":
            system_parts.append(content)
        elif role == "user":
            if last_user:
                history.append(f"User: {last_user[:500]}")
            last_user = content
        elif role == "assistant":
            history.append(f"Assistant: {content[:500]}")
    if not last_user.strip():
        raise ValueError("a user message is required")
    system = "\n".join(system_parts)[:4000]
    if history:
        last_user = ("Conversation so far:\n" + "\n".join(history[-10:]) +
                     "\n\nLatest user message:\n" + last_user)
    return system, last_user

def chat_completions(user, workspace, body, chat_fn):
    """Returns (status, payload_dict_or_sse_bytes, is_sse)."""
    try:
        system, message = _messages_to_prompt(body.get("messages"))
    except ValueError as e:
        status, payload = openai_error(400, str(e))
        return status, payload, False
    model = str(body.get("model") or "sable")
    chat_body = {"message": message, "locale": body.get("locale"),
                 "timezone": body.get("timezone")}
    if system:
        chat_body["system_extra"] = system
    if model == "sable-team":
        chat_body["team"] = True
    elif "::" in model:
        # Namespaced id from list_models for a colliding model id:
        # "<provider-name>::<model>" selects that exact provider.
        _prov, _model = model.split("::", 1)
        chat_body["provider"] = _prov
        chat_body["model"] = _model
    elif model != "sable":
        chat_body["model"] = model  # provider model override (user's own config)
    for k in ("temperature", "max_tokens", "approved", "agent", "mode"):
        if body.get(k) is not None:
            chat_body[k] = body[k]
    try:
        result = chat_fn(user, workspace, chat_body)
    except ValueError as e:
        status, payload = openai_error(400, str(e))
        return status, payload, False
    except PermissionError as e:
        status, payload = openai_error(403, str(e), code="approval_required",
                                       err_type="permission_error")
        return status, payload, False
    reply = str(result.get("reply") or "")
    usage = result.get("usage") or {}
    pt = int(usage.get("prompt_tokens") or 0)
    ct = int(usage.get("completion_tokens") or 0)
    cid = "chatcmpl-" + uuid.uuid4().hex[:24]
    db.audit(user, "openai.chat_completions",
             f"model={model} stream={bool(body.get('stream'))} engine={usage.get('provider', 'local')}")
    if body.get("stream"):
        chunks = []
        def chunk(delta, finish=None):
            return {"id": cid, "object": "chat.completion.chunk", "created": _created(),
                    "model": model,
                    "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
        chunks.append(chunk({"role": "assistant", "content": ""}))
        for i in range(0, len(reply), 40):
            chunks.append(chunk({"content": reply[i:i + 40]}))
        chunks.append(chunk({}, finish="stop"))
        sse = "".join(f"data: {json.dumps(c, ensure_ascii=False)}\n\n" for c in chunks)
        sse += "data: [DONE]\n\n"
        return 200, sse.encode(), True
    return 200, {
        "id": cid, "object": "chat.completion", "created": _created(), "model": model,
        "choices": [{"index": 0, "finish_reason": "stop",
                     "message": {"role": "assistant", "content": reply}}],
        "usage": {"prompt_tokens": pt, "completion_tokens": ct, "total_tokens": pt + ct},
        "sable": {"routing": result.get("routing"), "skills_used": result.get("skills_used"),
                  "review": result.get("review")},
    }, False

# ---------------- MCP server ----------------

def _mcp_tools():
    return [
        {"name": "sable_memory_search", "description": "Search this user's layered memory (isolated per user).",
         "inputSchema": {"type": "object", "properties": {
             "query": {"type": "string"}, "limit": {"type": "integer", "default": 5}},
             "required": ["query"]}},
        {"name": "sable_memory_save", "description": "Save a fact to this user's memory. Needs approved=true.",
         "inputSchema": {"type": "object", "properties": {
             "content": {"type": "string"}, "layer": {"type": "string", "default": "semantic"},
             "approved": {"type": "boolean"}}, "required": ["content", "approved"]}},
        {"name": "sable_skills_find", "description": "Find/apply up to 3 clean skills for a request. Blocked skills are locked forever; external activation needs approved=true.",
         "inputSchema": {"type": "object", "properties": {
             "request": {"type": "string"}, "approved": {"type": "boolean"}},
             "required": ["request"]}},
        {"name": "sable_power_tool", "description": "Run a deterministic local power tool (hash, base64, uuid, unit_convert, ...). No exec, no network.",
         "inputSchema": {"type": "object", "properties": {
             "name": {"type": "string"}, "args": {"type": "object"}}, "required": ["name"]}},
        {"name": "sable_time", "description": "Current time in an IANA timezone (storage stays UTC).",
         "inputSchema": {"type": "object", "properties": {"timezone": {"type": "string"}}}},
        {"name": "sable_engine_status", "description": "Live engine routing state: API(user key) -> Colab -> Ollama -> rules.",
         "inputSchema": {"type": "object", "properties": {}}},
    ]

def _rpc_result(rid, result):
    return {"jsonrpc": "2.0", "id": rid, "result": result}

def _rpc_error(rid, code, message):
    return {"jsonrpc": "2.0", "id": rid,
            "error": {"code": code, "message": redact(message)[:500]}}

def mcp_rpc(user, workspace, body, chat_fn=None):
    """One JSON-RPC 2.0 request -> response dict (None for notifications)."""
    if not isinstance(body, dict) or body.get("jsonrpc") != "2.0":
        return _rpc_error(None, -32600, "Invalid Request: jsonrpc 2.0 required")
    method, rid = str(body.get("method") or ""), body.get("id")
    params = body.get("params") or {}
    if method.startswith("notifications/"):
        return None
    try:
        if method == "initialize":
            want = str(params.get("protocolVersion") or "")
            proto = want if want in MCP_PROTOCOLS else MCP_PROTOCOLS[0]
            return _rpc_result(rid, {
                "protocolVersion": proto,
                "capabilities": {"tools": {"listChanged": False},
                                 "prompts": {}, "resources": {}},
                "serverInfo": {"name": "sable", "version": "2.0.0"},
                "instructions": "Sable tools: per-user memory/skills/power tools. "
                                "Sensitive actions need approved=true; blocked skills locked."})
        if method == "ping":
            return _rpc_result(rid, {})
        if method == "tools/list":
            return _rpc_result(rid, {"tools": _mcp_tools()})
        if method == "prompts/list":
            return _rpc_result(rid, {"prompts": [
                {"name": "sable_team_task", "description": "Run a task through the 9-agent pipeline.",
                 "arguments": [{"name": "task", "required": True}]}]})
        if method == "resources/list":
            return _rpc_result(rid, {"resources": [
                {"uri": "sable://engine/status", "name": "Engine status",
                 "mimeType": "application/json"},
                {"uri": "sable://i18n", "name": "Locales and timezones",
                 "mimeType": "application/json"}]})
        if method == "resources/read":
            uri = str(params.get("uri") or "")
            if uri == "sable://engine/status":
                data = providers.engine_status(user)
            elif uri == "sable://i18n":
                data = i18n.locale_info()
            else:
                return _rpc_error(rid, -32602, f"unknown resource: {uri}")
            return _rpc_result(rid, {"contents": [{"uri": uri, "mimeType": "application/json",
                                     "text": json.dumps(data, ensure_ascii=False)}]})
        if method == "tools/call":
            name = str(params.get("name") or "")
            args = params.get("arguments") or {}
            if not isinstance(args, dict):
                return _rpc_error(rid, -32602, "arguments must be an object")
            guest = user.startswith("g_")
            if name == "sable_memory_search":
                out = {"items": memory.search(user, str(args.get("query") or ""),
                                              limit=int(args.get("limit") or 5))}
            elif name == "sable_memory_save":
                if guest:
                    return _rpc_error(rid, -32001, "guest_limited: sign in to save memory via MCP")
                if not args.get("approved"):
                    return _rpc_error(rid, -32001, "approval_required: approved=true needed")
                out = memory.create(user, {"content": str(args.get("content") or ""),
                                           "layer": args.get("layer") or "semantic"})
            elif name == "sable_skills_find":
                out = skills.find_skills(user, {"request": str(args.get("request") or ""),
                                                "approved": bool(args.get("approved")) and not guest})
            elif name == "sable_power_tool":
                out = powertools.run(user, {"name": str(args.get("name") or ""),
                                            "args": args.get("args") or {}})
            elif name == "sable_time":
                out = i18n.now_in(args.get("timezone"))
            elif name == "sable_engine_status":
                out = providers.engine_status(user)
            else:
                return _rpc_error(rid, -32602, f"unknown tool: {name}")
            db.audit(user, "mcp.tools_call", name)
            return _rpc_result(rid, {"content": [{"type": "text",
                                     "text": json.dumps(out, ensure_ascii=False, default=str)[:8000]}],
                                     "isError": False})
        return _rpc_error(rid, -32601, f"Method not found: {method}")
    except PermissionError as e:
        return _rpc_error(rid, -32001, str(e))
    except ValueError as e:
        return _rpc_error(rid, -32602, str(e))
    except Exception as e:  # error recovery: JSON-RPC error, never a crash
        return _rpc_error(rid, -32603, f"{type(e).__name__}: {e}")
