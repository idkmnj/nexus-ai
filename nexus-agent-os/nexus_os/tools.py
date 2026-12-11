"""Tool registry + built-in tools + execution backends.

Backends: LocalBackend (subprocess), DockerBackend and SSHBackend
(interfaces that shell out to docker/ssh CLIs when configured).
Dangerous terminal commands need approval; secrets are redacted from
all tool output before it reaches the model or logs.
"""
import ast
import hashlib
import html
import json
import operator
import os
import re
import shutil
import subprocess
import time
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path

from .security import classify_command, is_dangerous, redact, ssrf_block_reason


def _scrubbed_env(workspace: Path) -> dict:
    """Subprocesses never inherit server env (API keys live there)."""
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(workspace), "LANG": "C.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1"}


class SnapshotStore:
    """Automatic restore points before file modify/delete (rollback).

    Snapshots live in <workspace>/.nexus_snapshots/ with a JSON manifest;
    rollback restores the exact previous bytes (or removes a file that
    did not exist before, recorded as such)."""

    def __init__(self, workspace: Path, keep: int = 50):
        self.workspace = Path(workspace)
        self.dir = self.workspace / ".nexus_snapshots"
        self.keep = keep

    def _manifest_path(self):
        return self.dir / "manifest.json"

    def _load(self):
        try:
            return json.loads(self._manifest_path().read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []

    def _save(self, entries):
        self.dir.mkdir(parents=True, exist_ok=True)
        self._manifest_path().write_text(
            json.dumps(entries[-self.keep:], ensure_ascii=False, indent=1),
            encoding="utf-8")

    def snapshot(self, target: Path, reason: str) -> str:
        """Record target's current state; returns snapshot id."""
        target = Path(target)
        snap_id = uuid.uuid4().hex[:12]
        entry = {"id": snap_id, "ts": time.time(), "reason": reason,
                 "path": str(target.relative_to(self.workspace))
                 if target.is_relative_to(self.workspace) else str(target),
                 "existed": target.is_file(), "sha256": None, "blob": None}
        if entry["existed"]:
            data = target.read_bytes()
            entry["sha256"] = hashlib.sha256(data).hexdigest()
            self.dir.mkdir(parents=True, exist_ok=True)
            blob = self.dir / f"{snap_id}.blob"
            blob.write_bytes(data)
            entry["blob"] = blob.name
        entries = self._load()
        entries.append(entry)
        # prune blobs beyond keep
        for old in entries[:-self.keep]:
            blob = self._blob_path(old.get("blob"))
            if blob:
                blob.unlink(missing_ok=True)
        self._save(entries)
        return snap_id

    def _blob_path(self, blob):
        # Manifest lives in tenant-writable workspace: never trust it.
        if not isinstance(blob, str) or not re.fullmatch(r"[0-9a-f]{12}\.blob", blob):
            return None
        p = (self.dir / blob).resolve()
        return p if p.parent == self.dir.resolve() else None

    def list(self):
        return list(reversed(self._load()))

    def rollback(self, snap_id: str) -> str:
        entries = self._load()
        entry = next((e for e in entries if e["id"] == snap_id), None)
        if entry is None:
            raise KeyError(f"unknown snapshot {snap_id}")
        target = (self.workspace / entry["path"]).resolve()
        if self.workspace.resolve() not in target.parents and \
                target != self.workspace.resolve():
            raise ValueError("snapshot path escapes workspace")
        if entry["existed"]:
            target.parent.mkdir(parents=True, exist_ok=True)
            blob = self._blob_path(entry.get("blob"))
            if blob is None or not blob.is_file():
                raise ValueError("snapshot blob invalid")
            shutil.copyfile(blob, target)
            return f"Rolled back {entry['path']} to snapshot {snap_id}"
        target.unlink(missing_ok=True)
        return f"Rolled back {entry['path']} (file did not exist before)"


@dataclass
class Tool:
    name: str
    description: str
    func: object  # callable(**kwargs) -> str


class ToolRegistry:
    def __init__(self):
        self.tools = {}

    def register(self, name, description, func):
        self.tools[name] = Tool(name, description, func)
        return func

    def describe(self) -> str:
        return "\n".join(f"- {t.name}: {t.description}" for t in self.tools.values())

    def call(self, name: str, args: dict) -> str:
        if name not in self.tools:
            return f"ERROR: unknown tool {name!r}. Available: {', '.join(self.tools)}"
        try:
            result = self.tools[name].func(**(args or {}))
        except TypeError as e:
            return f"ERROR: bad arguments for {name}: {e}"
        except Exception as e:
            return f"ERROR: {name} failed: {e}"
        return redact(str(result))


# --- execution backends -----------------------------------------------------

class LocalBackend:
    name = "local"

    def run(self, command: str, cwd: Path, timeout: int = 60) -> str:
        proc = subprocess.run(command, shell=True, cwd=str(cwd),
                              capture_output=True, text=True,
                              timeout=min(int(timeout), 300),
                              env=_scrubbed_env(Path(cwd)))
        return (proc.stdout + proc.stderr).strip()[:30000] or \
            f"(exit {proc.returncode})"


class SandboxBackend:
    """bubblewrap jail for multi-tenant Web Mode: the tenant workspace is
    the only writable bind (/work), system dirs are read-only, no /etc,
    no other tenants, no network, cleared env. This is what makes
    terminal/python_exec safe to expose per-user on a shared server.
    Falls back to env-scrubbed local + path-pattern denial when bwrap is
    unavailable (documented weaker mode)."""

    name = "sandbox"

    def __init__(self):
        self.bwrap = shutil.which("bwrap")

    def _argv(self, command: str, cwd: Path):
        argv = [self.bwrap]
        for src in ("/usr", "/lib", "/lib64"):
            if Path(src).exists():
                argv += ["--ro-bind", src, src]
        argv += ["--symlink", "usr/bin", "/bin",
                 "--tmpfs", "/tmp",
                 "--bind", str(cwd), "/work", "--chdir", "/work",
                 "--unshare-user", "--unshare-net", "--unshare-ipc",
                 "--unshare-uts", "--unshare-pid", "--cap-drop", "ALL",
                 "--new-session", "--die-with-parent", "--clearenv",
                 "--setenv", "PATH", "/usr/bin:/bin",
                 "--setenv", "HOME", "/work",
                 "--setenv", "LANG", "C.UTF-8",
                 "sh", "-lc", command]
        return argv

    _ESCAPE = re.compile(
        r"(\.\./|/etc/|/home/|/root\b|~\/|\.env\b|users/|environ|"
        r"/proc/|master\.key|_registry|_bridge)")

    def run(self, command: str, cwd: Path, timeout: int = 60) -> str:
        timeout = min(int(timeout), 300)
        if self.bwrap:
            proc = subprocess.run(self._argv(command, Path(cwd)),
                                  capture_output=True, text=True,
                                  timeout=timeout)
        else:
            import os
            if os.environ.get("NEXUS_ENV") == "production" or \
                    os.environ.get("NEXUS_MULTI_TENANT") == "1":
                return ("BLOCKED: sandbox unavailable (bubblewrap missing); "
                        "terminal/python disabled in production.")
            if self._ESCAPE.search(command or ""):
                return ("BLOCKED: command references paths outside the "
                        "workspace sandbox.")
            proc = subprocess.run(command, shell=True, cwd=str(cwd),
                                  capture_output=True, text=True,
                                  timeout=timeout,
                                  env=_scrubbed_env(Path(cwd)))
        return (proc.stdout + proc.stderr).strip()[:30000] or \
            f"(exit {proc.returncode})"


class DockerBackend:
    """Runs commands in an isolated container via the docker CLI."""
    name = "docker"

    def __init__(self, image: str = "python:3.12-slim"):
        self.image = image

    def run(self, command: str, cwd: Path, timeout: int = 120) -> str:
        argv = ["docker", "run", "--rm", "-v", f"{cwd}:/work", "-w", "/work",
                self.image, "sh", "-lc", command]
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return (proc.stdout + proc.stderr).strip() or f"(exit {proc.returncode})"


class SSHBackend:
    """Runs commands on a remote host via the ssh CLI (key auth assumed)."""
    name = "ssh"

    def __init__(self, host: str):
        self.host = host

    def run(self, command: str, cwd: Path, timeout: int = 120) -> str:
        proc = subprocess.run(["ssh", self.host, command],
                              capture_output=True, text=True, timeout=timeout)
        return (proc.stdout + proc.stderr).strip() or f"(exit {proc.returncode})"


# --- safe calculator --------------------------------------------------------

_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.Pow: operator.pow, ast.Mod: operator.mod,
        ast.USub: operator.neg, ast.UAdd: operator.pos}


def _eval(node):
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        if abs(node.value) > 1e308:
            raise ValueError("number too large")
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        left, right = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and (
                abs(right) > 1000 or (abs(left) > 1 and
                                      abs(right) * abs(left) > 100000)):
            raise ValueError("exponent too large")
        result = _OPS[type(node.op)](left, right)
        if isinstance(result, int) and result.bit_length() > 100000:
            raise ValueError("result too large")
        return result
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.operand))
    raise ValueError("unsupported expression")


def calculator(expression: str) -> str:
    return str(_eval(ast.parse(expression, mode="eval")))


# --- built-in tool set ------------------------------------------------------

def build_registry(workspace: Path, backend=None, approve=None,
                   sandbox: bool = False) -> ToolRegistry:
    """approve(command)->bool is consulted for dangerous terminal commands.
    Default: deny dangerous commands. sandbox=True (multi-tenant Web
    Mode) jails terminal/python_exec in bubblewrap + denies sensitive
    tiers outright."""
    workspace = Path(workspace)
    workspace.mkdir(parents=True, exist_ok=True)
    backend = backend or (SandboxBackend() if sandbox else LocalBackend())
    approve = approve or (lambda cmd: False)
    snapshots = SnapshotStore(workspace)
    reg = ToolRegistry()
    reg.snapshots = snapshots  # dashboard rollback UI reads this

    def _safe_path(rel: str) -> Path:
        p = (workspace / rel).resolve()
        if workspace.resolve() not in p.parents and p != workspace.resolve():
            raise ValueError("path escapes workspace")
        return p

    reg.register("calculator", "Evaluate arithmetic. Args: expression", calculator)

    def terminal(command: str, timeout: int = 60) -> str:
        tier = classify_command(command)
        if tier != "safe" and not approve(command):
            return (f"BLOCKED: {tier} command requires owner approval "
                    f"(tiered security).")
        return backend.run(command, workspace, timeout)

    reg.register("terminal", "Run a shell command in the workspace. Args: command", terminal)

    def python_exec(code: str, timeout: int = 30) -> str:
        if len(code or "") > 50000:
            return "ERROR: code too large"
        if sandbox:
            # Jail REQUIRED in multi-tenant mode: no raw fallback.
            from .safe_python import run_safe_python, JailUnavailableError
            try:
                result = run_safe_python(
                    code, work_dir=workspace,
                    timeout=min(int(timeout), 30))
            except JailUnavailableError as e:
                return f"BLOCKED: {e}"
            return result["output"] or f"(exit {result['exitCode']})"
        script = workspace / f"_sandbox_run_{uuid.uuid4().hex[:8]}.py"
        script.write_text(code, encoding="utf-8")
        try:
            return backend.run(f"python3 {script.name}", workspace,
                               min(int(timeout), 300))
        finally:
            script.unlink(missing_ok=True)

    reg.register("python_exec", "Run Python code in the workspace sandbox. Args: code", python_exec)

    def file_read(path: str) -> str:
        return _safe_path(path).read_text(encoding="utf-8")[:20000]

    def file_write(path: str, content: str) -> str:
        p = _safe_path(path)
        snap = snapshots.snapshot(p, f"before file_write {path}")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return f"Wrote {len(content)} chars to {path} (snapshot {snap})"

    def code_search(pattern: str, glob: str = "*.py") -> str:
        # A glob like ../*.py would escape the workspace via rglob.
        if "/" in glob or "\\" in glob or ".." in glob:
            return "ERROR: glob must be a plain filename pattern"
        hits = []
        for f in workspace.rglob(glob):
            if workspace.resolve() not in f.resolve().parents:
                continue
            if ".nexus_snapshots" in f.parts:
                continue
            try:
                for i, line in enumerate(f.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                    if pattern in line:
                        hits.append(f"{f.relative_to(workspace)}:{i}: {line.strip()[:160]}")
            except OSError:
                continue
        return "\n".join(hits[:100]) or "No matches."

    def file_delete(path: str) -> str:
        target = _safe_path(path)
        if target == workspace.resolve():
            raise ValueError("refusing to delete workspace root")
        if target.is_dir():
            raise ValueError("file_delete removes files only, not directories")
        snap = snapshots.snapshot(target, f"before file_delete {path}")
        target.unlink()
        return f"Deleted {path} (snapshot {snap}, rollback available)"

    reg.register("file_read", "Read a workspace file. Args: path", file_read)
    reg.register("file_write", "Write a workspace file (auto-snapshot first). Args: path, content", file_write)
    reg.register("file_delete", "Delete a workspace file (auto-snapshot first). Args: path", file_delete)
    reg.register("code_search", "Search code text. Args: pattern, glob", code_search)
    reg.register("snapshot_list", "List rollback snapshots. Args: none",
                 lambda: json.dumps(snapshots.list()[:20], ensure_ascii=False))
    reg.register("snapshot_rollback", "Restore a file from a snapshot. Args: snapshot_id",
                 lambda snapshot_id: snapshots.rollback(snapshot_id))

    def web_fetch(url: str) -> str:
        # Strong SSRF browser: public-only, pinned IP, manual
        # redirects re-validated, standard ports, no credentials.
        from .safe_browser import safe_fetch, SafeBrowserError
        try:
            page = safe_fetch(url)
        except SafeBrowserError as e:
            return f"ERROR: {e}"
        return (f"{page['title']}\n{page['text']}" if page["title"]
                else page["text"])[:12000]

    def web_search(query: str) -> str:
        url = "https://html.duckduckgo.com/html/?q=" + urllib.request.quote(query)
        return web_fetch(url)[:6000]

    reg.register("web_fetch", "Fetch a URL as clean text. Args: url", web_fetch)
    reg.register("web_search", "Search the web (snippets). Args: query", web_search)
    return reg
