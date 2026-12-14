"""Sable terminal: approval-gated, allowlisted commands, cwd locked to workspace,
no shell, minimal env, timeout, path-escape blocking. Every run is audited."""
import os, shlex, subprocess
from pathlib import Path
from . import db, permissions, hooks
from .security import safe_path, PathEscape, redact

ALLOWED = {"ls", "pwd", "echo", "cat", "head", "tail", "wc", "date", "whoami", "mkdir", "touch", "python3", "grep", "find"}
BLOCKED_TOKENS = {"sudo", "su", "rm", "chmod", "chown", "curl", "wget", "ssh", "nc", "dd", "mkfs", "shutdown", "reboot", "kill"}

class TerminalError(Exception):
    def __init__(self, code, message): super().__init__(message); self.code = code

def run(user, workspace: Path, command: str, approved: bool, timeout=10, mode=None):
    command = str(command or "").strip()
    if not command: raise TerminalError("empty", "command required")
    verdict = permissions.evaluate(user, "Bash", command, mode_override=mode)
    if verdict["decision"] == "deny":
        db.audit(user, "terminal.permission_denied", f"{command} :: {verdict['reason']}")
        raise TerminalError("permission_denied",
                            f"Denied by permission rules ({verdict['reason']}). Deny beats approval.")
    if verdict["decision"] == "allow":
        approved = True  # pre-approved by an explicit allow rule / mode
    if not approved:
        db.execute("INSERT INTO approvals(user_id,action,detail,approved,created_at) VALUES(?,?,?,?,?)",
                   (user, "terminal", redact(command), 0, db.now()))
        db.audit(user, "terminal.denied_no_approval", command)
        raise TerminalError("approval_required", "Terminal command needs explicit user approval (approved=true).")
    if any(c in command for c in [";", "&&", "||", "|", ">", "<", "`", "$("]):
        raise TerminalError("blocked", "Shell operators are blocked; run one simple command.")
    try: parts = shlex.split(command)
    except ValueError as e: raise TerminalError("parse", str(e))
    prog = os.path.basename(parts[0])
    if prog in BLOCKED_TOKENS or prog not in ALLOWED:
        db.audit(user, "terminal.blocked", command)
        raise TerminalError("blocked", f"Command '{prog}' is not in the allowlist {sorted(ALLOWED)}.")
    for arg in parts[1:]:
        if arg.startswith("-"): continue
        if ".." in Path(arg).parts or os.path.isabs(arg):
            try: safe_path(workspace, arg)
            except PathEscape:
                db.audit(user, "terminal.path_blocked", command)
                raise TerminalError("path_blocked", f"Path '{arg}' escapes the workspace.")
    pre = hooks.run_hooks(user, workspace, "PreToolUse", {"tool": "Bash", "command": command})
    if pre["blocked"]:
        db.audit(user, "terminal.hook_blocked", f"{command} :: {pre['reason']}")
        raise TerminalError("hook_blocked", f"Blocked by PreToolUse hook: {pre['reason']}")
    db.execute("INSERT INTO approvals(user_id,action,detail,approved,created_at) VALUES(?,?,?,?,?)",
               (user, "terminal", redact(command), 1, db.now()))
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(workspace), "LANG": "C.UTF-8"}
    try:
        proc = subprocess.run(parts, cwd=str(workspace), env=env, capture_output=True, text=True, timeout=timeout)
        out = (proc.stdout + proc.stderr)[:8000]
        db.audit(user, "terminal.run", f"{command} -> exit {proc.returncode}")
        event = "PostToolUse" if proc.returncode == 0 else "PostToolUseFailure"
        post = hooks.run_hooks(user, workspace, event,
                               {"tool": "Bash", "command": command, "exit_code": proc.returncode})
        return {"command": command, "exit_code": proc.returncode, "output": out, "cwd": str(workspace),
                "permission": verdict, "hooks": pre["results"] + post["results"]}
    except subprocess.TimeoutExpired:
        hooks.run_hooks(user, workspace, "PostToolUseFailure",
                        {"tool": "Bash", "command": command, "error": "timeout"})
        db.audit(user, "terminal.timeout", command)
        raise TerminalError("timeout", f"Command timed out after {timeout}s")
