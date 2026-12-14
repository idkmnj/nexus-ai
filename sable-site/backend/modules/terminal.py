"""Sable terminal: approval-gated, allowlisted commands, cwd locked to the
user's workspace, no shell, minimal env (no secrets inherited), timeout and
output caps, path-escape blocking. Audit/approvals store only a SHA-256
fingerprint of the command, never its text (it may contain a secret).
Honest limit: an approved python3 workspace script is arbitrary code as the
server user -- approval is the boundary, this is not an OS sandbox; in
multi-user cloud mode execution stays off unless the operator opts in."""
import hashlib, os, shlex, subprocess
from pathlib import Path
from . import db, permissions, hooks
from .security import safe_path, PathEscape, redact, run_capped, cloud_exec_disabled

ALLOWED = {"ls", "pwd", "echo", "cat", "head", "tail", "wc", "date", "whoami", "mkdir", "touch", "python3", "grep", "find"}
BLOCKED_TOKENS = {"sudo", "su", "rm", "chmod", "chown", "curl", "wget", "ssh", "nc", "dd", "mkfs", "shutdown", "reboot", "kill"}

MAX_COMMAND_CHARS = 2000

def _fp(command):
    return "sha256:" + hashlib.sha256(command.encode()).hexdigest()[:16]

class TerminalError(Exception):
    def __init__(self, code, message): super().__init__(message); self.code = code

def run(user, workspace: Path, command: str, approved: bool, timeout=10, mode=None):
    if cloud_exec_disabled():
        raise TerminalError("cloud_exec_disabled",
                            "Terminal execution is disabled in cloud multi-user mode.")
    command = str(command or "").strip()
    if not command: raise TerminalError("empty", "command required")
    if len(command) > MAX_COMMAND_CHARS:
        raise TerminalError("blocked", f"command too long (max {MAX_COMMAND_CHARS} chars)")
    timeout = max(1, min(int(timeout or 10), 30))
    verdict = permissions.evaluate(user, "Bash", command, mode_override=mode)
    if verdict["decision"] == "deny":
        db.audit(user, "terminal.permission_denied", f"{_fp(command)} :: {verdict['reason']}")
        raise TerminalError("permission_denied",
                            f"Denied by permission rules ({verdict['reason']}). Deny beats approval.")
    if verdict["decision"] == "allow":
        approved = True  # pre-approved by an explicit allow rule / mode
    if not approved:
        db.execute("INSERT INTO approvals(user_id,action,detail,approved,created_at) VALUES(?,?,?,?,?)",
                   (user, "terminal", _fp(command), 0, db.now()))
        db.audit(user, "terminal.denied_no_approval", _fp(command))
        raise TerminalError("approval_required", "Terminal command needs explicit user approval (approved=true).")
    if any(c in command for c in [";", "&&", "||", "|", ">", "<", "`", "$("]):
        raise TerminalError("blocked", "Shell operators are blocked; run one simple command.")
    try: parts = shlex.split(command)
    except ValueError as e: raise TerminalError("parse", str(e))
    # Bare program name only: "/tmp/evil/cat" must not ride the allowlist
    # (basename matching executed any binary named like an allowed tool).
    if "/" in parts[0] or "\\" in parts[0]:
        db.audit(user, "terminal.blocked", _fp(command))
        raise TerminalError("blocked", "Program must be a bare allowlisted name, not a path.")
    prog = parts[0]
    if prog in BLOCKED_TOKENS or prog not in ALLOWED:
        db.audit(user, "terminal.blocked", _fp(command))
        raise TerminalError("blocked", f"Command '{prog}' is not in the allowlist {sorted(ALLOWED)}.")
    # Exec-escape flags: inline code / find -exec turn an allowlisted
    # program into arbitrary shell. Scripts inside the workspace still run.
    if prog == "python3" and any(
            a == "-" or (a.startswith("-") and not a.startswith("--")
                         and ("c" in a[1:] or "m" in a[1:]))
            for a in parts[1:]):
        db.audit(user, "terminal.blocked", _fp(command))
        raise TerminalError("blocked", "python3 inline code (-c/-m) is blocked; write a workspace script and run it.")
    if prog == "find" and any(a in ("-exec", "-execdir", "-delete", "-fprint",
                                    "-fprintf", "-fls", "-ok", "-okdir") for a in parts[1:]):
        db.audit(user, "terminal.blocked", _fp(command))
        raise TerminalError("blocked", "find -exec/-delete style flags are blocked.")
    if prog == "grep" and any(a in ("-f", "--file") or a.startswith("--file=") for a in parts[1:]):
        db.audit(user, "terminal.blocked", _fp(command))
        raise TerminalError("blocked", "grep -f/--file (reading patterns from arbitrary files) is blocked.")
    if prog == "grep" and any(a in ("-R", "--dereference-recursive")
                              or a.startswith("--dereference") for a in parts[1:]):
        raise TerminalError("blocked", "grep -R (symlink-following) is blocked.")
    if prog == "find" and any(a in ("-L", "-H") for a in parts[1:]):
        raise TerminalError("blocked", "find -L/-H (symlink-following) is blocked.")
    if prog == "python3":
        scripts = [a for a in parts[1:] if not a.startswith("-")]
        if not scripts or not scripts[0].endswith(".py"):
            raise TerminalError("blocked", "python3 runs only a workspace .py script.")
    if any(".sable_secret" in a or a.endswith("sable.db") or "sable.db-" in a
           for a in parts[1:]):
        db.audit(user, "terminal.blocked", _fp(command))
        raise TerminalError("blocked", "secret/database files are never terminal-readable.")
    for arg in parts[1:]:
        if arg.startswith("-"): continue
        if ".." in Path(arg).parts or os.path.isabs(arg) or "/" in arg:
            try: safe_path(workspace, arg)
            except PathEscape:
                db.audit(user, "terminal.path_blocked", _fp(command))
                raise TerminalError("path_blocked", f"Path '{arg}' escapes the workspace.")
    pre = hooks.run_hooks(user, workspace, "PreToolUse", {"tool": "Bash", "command": command})
    if pre["blocked"]:
        db.audit(user, "terminal.hook_blocked", f"{_fp(command)} :: {pre['reason']}")
        raise TerminalError("hook_blocked", f"Blocked by PreToolUse hook: {pre['reason']}")
    db.execute("INSERT INTO approvals(user_id,action,detail,approved,created_at) VALUES(?,?,?,?,?)",
               (user, "terminal", _fp(command), 1, db.now()))
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(workspace), "LANG": "C.UTF-8"}
    try:
        rc, out, truncated = run_capped(parts, cwd=str(workspace), env=env,
                                        timeout=timeout, cap=65536, mem_mb=1024)
        out = redact(out[:8000]) + ("\n[output truncated]" if truncated else "")
        db.audit(user, "terminal.run", f"{_fp(command)} -> exit {rc}")
        event = "PostToolUse" if rc == 0 else "PostToolUseFailure"
        post = hooks.run_hooks(user, workspace, event,
                               {"tool": "Bash", "command": command, "exit_code": rc})
        return {"command": command, "exit_code": rc, "output": out, "cwd": str(workspace),
                "permission": verdict, "hooks": pre["results"] + post["results"]}
    except subprocess.TimeoutExpired:
        hooks.run_hooks(user, workspace, "PostToolUseFailure",
                        {"tool": "Bash", "command": command, "error": "timeout"})
        db.audit(user, "terminal.timeout", _fp(command))
        raise TerminalError("timeout", f"Command timed out after {timeout}s")
