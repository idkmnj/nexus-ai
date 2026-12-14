"""Sable lifecycle hooks: user-configured commands at agent lifecycle points.

Original Sable implementation. Events: SessionStart, UserPromptSubmit,
PreToolUse (can block), PostToolUse, PostToolUseFailure, Stop.
A hook receives JSON context on stdin and may print
{"decision": "deny", "reason": "..."} or exit non-zero to block PreToolUse.
Silence never approves: normal permission flow still applies.
Hook commands are restricted (no shell operators, small program allowlist,
cwd locked to workspace, minimal env, 5s timeout) and configuring hooks
requires explicit user approval at the API layer.
"""
import json, os, shlex, subprocess, time
from pathlib import Path
from . import db
from .security import redact, run_capped, cloud_exec_disabled

EVENTS = ("SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse",
          "PostToolUseFailure", "Stop")
ALLOWED_PROGRAMS = {"python3", "echo", "ls", "grep", "cat", "head", "tail", "wc", "true", "false", "date"}

_cache = {}  # user -> (at, hooks); run_hooks fires 2-3x per chat
def get_hooks(user):
    hit = _cache.get(user)
    if hit and time.time() - hit[0] < 5:
        return hit[1]
    row = db.query_one("SELECT value FROM settings WHERE user_id=? AND key='hooks'", (user,))
    if not row:
        result = {e: [] for e in EVENTS}
    else:
        try:
            data = json.loads(row["value"])
        except Exception:
            data = {}
        result = {e: data.get(e) or [] for e in EVENTS}
    if len(_cache) > 5000: _cache.clear()
    _cache[user] = (time.time(), result)
    return result

def set_hooks(user, body):
    hooks = body.get("hooks") or {}
    if not isinstance(hooks, dict):
        raise ValueError("hooks must be an object {event: [{matcher, command}]}")
    clean = {}
    for event, items in hooks.items():
        if event not in EVENTS:
            raise ValueError(f"unknown hook event {event!r}; allowed: {EVENTS}")
        if not isinstance(items, list) or len(items) > 20:
            raise ValueError(f"hooks.{event} must be a list of at most 20")
        clean[event] = []
        for item in items:
            command = str((item or {}).get("command") or "").strip()
            matcher = str((item or {}).get("matcher") or "*")
            if not command:
                raise ValueError("each hook needs a command")
            _validate_command(command)
            clean[event].append({"matcher": matcher, "command": command})
    db.execute("INSERT INTO settings(user_id,key,value) VALUES(?,?,?) "
               "ON CONFLICT(user_id,key) DO UPDATE SET value=excluded.value",
               (user, "hooks", json.dumps(clean, ensure_ascii=False)))
    _cache.pop(user, None)
    db.audit(user, "hooks.update", ",".join(f"{k}:{len(v)}" for k, v in clean.items()))
    return {"hooks": get_hooks(user), "events": list(EVENTS)}

def _validate_command(command):
    if any(c in command for c in [";", "&&", "||", "|", ">", "<", "`", "$("]):
        raise ValueError("hook command: shell operators are blocked; one simple command")
    parts = shlex.split(command)
    if parts and ("/" in parts[0] or "\\" in parts[0]):
        raise ValueError("hook program must be a bare allowlisted name, not a path")
    prog = parts[0] if parts else ""
    if prog not in ALLOWED_PROGRAMS:
        raise ValueError(f"hook program '{prog}' not in allowlist {sorted(ALLOWED_PROGRAMS)}")
    if prog == "python3" and any(
            a == "-" or (a.startswith("-") and not a.startswith("--")
                         and ("c" in a[1:] or "m" in a[1:]))
            for a in parts[1:]):
        raise ValueError("hook python3 inline/stdin code (-c/-m/-) is blocked; use a workspace script")
    if any(".." in Path(a).parts or os.path.isabs(a) for a in parts[1:] if not a.startswith("-")):
        raise ValueError("hook command paths must stay inside the workspace")
    return parts

def run_hooks(user, workspace: Path, event, payload):
    """Run matching hooks. Returns {blocked, reason, results:[...]}."""
    results, blocked, reason = [], False, ""
    configured = get_hooks(user).get(event, [])
    if configured and cloud_exec_disabled():
        # Hooks are code execution: never run them in cloud multi-user
        # mode, even if configured earlier in local mode. PreToolUse
        # fails closed so the guarded action does not proceed unhooked.
        return {"blocked": event == "PreToolUse",
                "reason": "cloud_exec_disabled: hooks do not run in cloud multi-user mode",
                "results": []}
    for hook in configured:
        matcher = hook.get("matcher") or "*"
        tool = str(payload.get("tool") or "")
        if matcher not in ("*", "") and matcher != tool:
            continue
        try:
            parts = _validate_command(hook["command"])
            env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(workspace), "LANG": "C.UTF-8"}
            rc, out, _trunc = run_capped(
                parts, cwd=str(workspace), env=env, timeout=5, cap=8192, mem_mb=1024,
                input_text=json.dumps({"event": event, **payload}, ensure_ascii=False))
            out = out[:2000]
            decision = None
            try:
                parsed = json.loads(out) if out.strip().startswith("{") else {}
                decision = parsed.get("decision")
                if decision == "deny":
                    reason = str(parsed.get("reason") or "blocked by hook")
            except Exception:
                pass
            entry = {"event": event, "command": hook["command"], "exit_code": rc,
                     "output": redact(out), "decision": decision}
            if event == "PreToolUse" and (decision == "deny" or rc != 0):
                blocked = True
                reason = reason or f"hook exited {rc}"
                entry["blocked"] = True
            results.append(entry)
        except Exception as e:  # a broken hook is reported, never silently approves
            results.append({"event": event, "command": hook.get("command"), "error": str(e)[:300]})
            if event == "PreToolUse":
                blocked, reason = True, f"hook failed: {e}"
    if results:
        db.audit(user, f"hooks.{event}", f"{len(results)} hook(s) blocked={blocked}")
    return {"blocked": blocked, "reason": reason, "results": results}
