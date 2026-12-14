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
import json, os, shlex, subprocess
from pathlib import Path
from . import db
from .security import redact

EVENTS = ("SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse",
          "PostToolUseFailure", "Stop")
ALLOWED_PROGRAMS = {"python3", "echo", "ls", "grep", "cat", "head", "tail", "wc", "true", "false", "date"}

def get_hooks(user):
    row = db.query_one("SELECT value FROM settings WHERE user_id=? AND key='hooks'", (user,))
    if not row:
        return {e: [] for e in EVENTS}
    try:
        data = json.loads(row["value"])
    except Exception:
        data = {}
    return {e: data.get(e) or [] for e in EVENTS}

def set_hooks(user, body):
    hooks = body.get("hooks") or {}
    if not isinstance(hooks, dict):
        raise ValueError("hooks must be an object {event: [{matcher, command}]}")
    clean = {}
    for event, items in hooks.items():
        if event not in EVENTS:
            raise ValueError(f"unknown hook event {event!r}; allowed: {EVENTS}")
        if not isinstance(items, list):
            raise ValueError(f"hooks.{event} must be a list")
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
    db.audit(user, "hooks.update", ",".join(f"{k}:{len(v)}" for k, v in clean.items()))
    return {"hooks": get_hooks(user), "events": list(EVENTS)}

def _validate_command(command):
    if any(c in command for c in [";", "&&", "||", "|", ">", "<", "`", "$("]):
        raise ValueError("hook command: shell operators are blocked; one simple command")
    parts = shlex.split(command)
    prog = os.path.basename(parts[0]) if parts else ""
    if prog not in ALLOWED_PROGRAMS:
        raise ValueError(f"hook program '{prog}' not in allowlist {sorted(ALLOWED_PROGRAMS)}")
    return parts

def run_hooks(user, workspace: Path, event, payload):
    """Run matching hooks. Returns {blocked, reason, results:[...]}."""
    results, blocked, reason = [], False, ""
    for hook in get_hooks(user).get(event, []):
        matcher = hook.get("matcher") or "*"
        tool = str(payload.get("tool") or "")
        if matcher not in ("*", "") and matcher != tool:
            continue
        try:
            parts = _validate_command(hook["command"])
            env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(workspace), "LANG": "C.UTF-8"}
            proc = subprocess.run(parts, cwd=str(workspace), env=env, timeout=5,
                                  input=json.dumps({"event": event, **payload}, ensure_ascii=False),
                                  capture_output=True, text=True)
            out = (proc.stdout or "")[:2000]
            decision = None
            try:
                parsed = json.loads(out) if out.strip().startswith("{") else {}
                decision = parsed.get("decision")
                if decision == "deny":
                    reason = str(parsed.get("reason") or "blocked by hook")
            except Exception:
                pass
            entry = {"event": event, "command": hook["command"], "exit_code": proc.returncode,
                     "output": redact(out), "decision": decision}
            if event == "PreToolUse" and (decision == "deny" or proc.returncode != 0):
                blocked = True
                reason = reason or f"hook exited {proc.returncode}"
                entry["blocked"] = True
            results.append(entry)
        except Exception as e:  # a broken hook is reported, never silently approves
            results.append({"event": event, "command": hook.get("command"), "error": str(e)[:300]})
            if event == "PreToolUse":
                blocked, reason = True, f"hook failed: {e}"
    if results:
        db.audit(user, f"hooks.{event}", f"{len(results)} hook(s) blocked={blocked}")
    return {"blocked": blocked, "reason": reason, "results": results}
