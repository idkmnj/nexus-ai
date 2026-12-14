"""Sable Next tools: ast-grep, Repomix, OpenSpec, Schemathesis as agent skills.

Execution goes only through the local router
(~/workspace/tools/sable-next/bin/sable-next-tools.py, override with
SABLE_NEXT_ROUTER) with fixed, allowlisted argument shapes built here --
never raw user argv, never a shell. Every run needs explicit approval
(approved=true), is confined to the user's workspace, runs with a scrubbed
environment (no API keys/tokens), a timeout, and capped/redacted output.
On hosts without the router (e.g. the cloud image) tools report
installed=false and runs fail closed with a clear error.
"""
import json, os, re, subprocess, sys, time
from pathlib import Path
from urllib.parse import urlparse
from . import db, security

ROUTER = Path(os.environ.get(
    "SABLE_NEXT_ROUTER",
    Path.home() / "workspace/tools/sable-next/bin/sable-next-tools.py"))

# skill name -> tool; roles are the 9 pipeline roles (modules/pipeline.py)
TOOLS = {
    "ast-grep": {"skill": "ast-grep-structural", "version": "0.51.4",
                 "roles": ["executor", "programmer", "code_reviewer",
                           "security_auditor", "qa_tester"],
                 "operation": "structural search (read-only, no rewrite)"},
    "repomix": {"skill": "repomix-context", "version": "1.19.0",
                "roles": ["planner", "researcher", "executor", "programmer",
                          "code_reviewer", "memory_skills", "coordinator"],
                "operation": "pack workspace subset to stdout (secret scan on)"},
    "openspec": {"skill": "openspec-planning", "version": "2.4.1",
                 "roles": ["planner", "coordinator"],
                 "operation": "list / validate specs (read-only)"},
    "schemathesis": {"skill": "schemathesis-api-testing", "version": "4.36.0",
                     "roles": ["programmer", "security_auditor", "qa_tester"],
                     "operation": "property API tests vs loopback base URL only"},
}
ROLE_TOOLS = {}
for _tool, _meta in TOOLS.items():
    for _role in _meta["roles"]:
        ROLE_TOOLS.setdefault(_role, []).append(_tool)
# invariant: at most 3 sable-next tools per agent role
assert all(len(v) <= 3 for v in ROLE_TOOLS.values()), ROLE_TOOLS

_LANGS = {"py", "python", "js", "javascript", "ts", "typescript", "tsx",
          "java", "go", "rust", "rs", "c", "cpp", "cs", "rb", "ruby",
          "php", "html", "css", "json", "yaml", "yml", "sh", "bash"}
_SECRET_GLOBS = (".env,.env.*,**/.env,**/.env.*,*.key,*.pem,*secret*,*token*,"
                 "*.db,*.sqlite,*.sqlite3,.sable_secret,**/credentials*")
_cache = {"at": 0.0, "status": None}


def _env():
    env = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL", "SYSTEMROOT")
           if k in os.environ}
    env.update(OPENSPEC_TELEMETRY="0", NO_COLOR="1", TERM="dumb",
               PYTHONDONTWRITEBYTECODE="1")
    # router resolves tool paths from ~; pin HOME to the router's own home
    # (~/workspace/tools/sable-next/bin/<router>) instead of inheriting env.
    if len(ROUTER.parents) > 4:
        env["HOME"] = str(ROUTER.parents[4])
    return env


def _router_status():
    if not ROUTER.is_file():
        return {name: {"installed": False} for name in TOOLS}
    try:
        proc = subprocess.run([sys.executable, str(ROUTER)],
                              capture_output=True, text=True, timeout=10, env=_env())
        data = json.loads(proc.stdout or "{}")
        return {name: {"installed": bool(data.get(name, {}).get("installed"))}
                for name in TOOLS}
    except Exception:
        return {name: {"installed": False} for name in TOOLS}


def status():
    now = time.time()
    if _cache["status"] is None or now - _cache["at"] > 60:
        _cache.update(at=now, status=_router_status())
    tools = []
    for name, meta in TOOLS.items():
        tools.append({"tool": name, "skill": meta["skill"],
                      "version": meta["version"], "roles": meta["roles"],
                      "operation": meta["operation"],
                      "installed": _cache["status"][name]["installed"],
                      "requires_approval": True})
    return {"tools": tools, "role_tools": ROLE_TOOLS,
            "router_present": ROUTER.is_file(),
            "rules": {"approval_required": True, "max_tools_per_role": 3,
                      "workspace_confined": True, "raw_argv": False}}


def tools_for_role(role, chosen_skill_names):
    """Sable-next tools a role may use from the <=3 skills chosen for a task."""
    chosen = set(chosen_skill_names or [])
    return [t for t in ROLE_TOOLS.get(role, []) if TOOLS[t]["skill"] in chosen][:3]


def _confined(workspace, rel):
    path = security.safe_path(Path(workspace), str(rel or "."))
    if not path.exists():
        raise ValueError(f"path not found in workspace: {rel}")
    return path


def _argv(tool, workspace, body):
    """Fixed argument shapes only; user input fills validated slots."""
    if tool == "ast-grep":
        pattern = str(body.get("pattern") or "").strip()
        if not pattern or len(pattern) > 300 or "\x00" in pattern:
            raise ValueError("pattern required (max 300 chars)")
        lang = str(body.get("lang") or "py").lower()
        if lang not in _LANGS:
            raise ValueError(f"lang not allowed: {lang}")
        target = _confined(workspace, body.get("path", "."))
        return ["run", "--pattern", pattern, "--lang", lang,
                "--json=compact", str(target)], 30
    if tool == "repomix":
        target = _confined(workspace, body.get("path", "."))
        if not target.is_dir():
            raise ValueError("repomix path must be a workspace directory")
        return [str(target), "--stdout", "--style", "plain", "--compress",
                "--ignore", _SECRET_GLOBS, "--token-budget", "20000"], 60
    if tool == "openspec":
        op = str(body.get("operation") or "list").lower()
        if op not in ("list", "validate"):
            raise ValueError("openspec operation must be list or validate (read-only)")
        target = _confined(workspace, body.get("path", "."))
        if not target.is_dir():
            raise ValueError("openspec path must be a workspace directory")
        args = ["list"] if op == "list" else ["validate", "--all", "--no-interactive"]
        return (args, 60, target)
    if tool == "schemathesis":
        schema = _confined(workspace, body.get("path", ""))
        if not schema.is_file() or schema.suffix.lower() not in (".json", ".yaml", ".yml"):
            raise ValueError("schemathesis path must be an OpenAPI .json/.yaml file in workspace")
        base = str(body.get("base_url") or "").strip()
        parsed = urlparse(base)
        if parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("schemathesis base_url must be loopback http (127.0.0.1/localhost)")
        examples = max(1, min(20, int(body.get("max_examples") or 10)))
        return ["run", str(schema), "--url", base, "--max-examples", str(examples),
                "--phases", "examples,coverage",
                "--checks", "not_a_server_error,status_code_conformance"], 90
    raise ValueError(f"unknown sable-next tool: {tool}")


def run(user, workspace, body):
    tool = str(body.get("tool") or "").strip()
    if tool not in TOOLS:
        raise ValueError(f"unknown sable-next tool: {tool}")
    if not body.get("approved"):
        raise PermissionError(
            "approval_required: running a sable-next tool needs explicit approval (approved=true)")
    role = str(body.get("role") or "").strip()
    if role and tool not in ROLE_TOOLS.get(role, []):
        raise PermissionError(f"tool {tool} is not assigned to role {role}")
    if not ROUTER.is_file():
        raise RuntimeError("sable-next router not installed on this host")
    if not _router_status()[tool]["installed"]:
        raise RuntimeError(f"sable-next tool not installed on this host: {tool}")
    built = _argv(tool, workspace, body)
    args, timeout = built[0], built[1]
    cwd = str(built[2]) if len(built) > 2 else str(workspace)
    started = time.perf_counter()
    try:
        proc = subprocess.run([sys.executable, str(ROUTER), "run", tool, *args],
                              capture_output=True, text=True, timeout=timeout,
                              env=_env(), cwd=cwd)
        code, out, err = proc.returncode, proc.stdout or "", proc.stderr or ""
    except subprocess.TimeoutExpired:
        code, out, err = 124, "", f"timeout after {timeout}s"
    ms = round((time.perf_counter() - started) * 1000, 1)
    db.audit(user, "sable_next.run", f"tool={tool} role={role or '-'} exit={code} ms={ms}")
    return {"tool": tool, "skill": TOOLS[tool]["skill"], "role": role or None,
            "exit_code": code, "duration_ms": ms,
            "output": security.redact(out[:20000]) if len(out) <= 2000
                      else _redact_long(out),
            "stderr": security.redact(err[:2000]),
            "truncated": len(out) > 20000}


def _redact_long(text):
    # security.redact caps at 2000 chars; apply its patterns to a longer cap.
    out = text[:20000]
    for pat in security._SECRET_PATTERNS:
        out = pat.sub("[REDACTED]", out)
    return out
