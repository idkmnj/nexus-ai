"""Safe Python execution — bubblewrap jail REQUIRED (mirror of
safePython.js). No fallback: without bwrap, execution is refused.
No network, no /etc, no home, clearenv, read-only system, only the
caller's workspace at /work, namespaces + cap-drop + new session.
Argv execution (python3 -I script), never a shell.
"""
import os
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

from .security import redact


class JailUnavailableError(Exception):
    status, code = 503, "jail_unavailable"


def jail_status():
    bwrap = shutil.which(os.environ.get("BWRAP_PATH", "bwrap"))
    return {"available": bool(bwrap), "required": True,
            "engine": "bubblewrap" if bwrap else None}


def _argv(bwrap, work_dir, script_name):
    argv = [bwrap]
    for src in ("/usr", "/lib", "/lib64"):
        if Path(src).exists():
            argv += ["--ro-bind", src, src]
    argv += ["--symlink", "usr/bin", "/bin", "--tmpfs", "/tmp",
             "--bind", str(work_dir), "/work", "--chdir", "/work",
             "--unshare-user", "--unshare-net", "--unshare-ipc",
             "--unshare-uts", "--unshare-pid", "--cap-drop", "ALL",
             "--new-session", "--die-with-parent", "--clearenv",
             "--setenv", "PATH", "/usr/bin:/bin",
             "--setenv", "HOME", "/work",
             "--setenv", "LANG", "C.UTF-8",
             "--setenv", "PYTHONDONTWRITEBYTECODE", "1",
             "/usr/bin/python3", "-I", f"/work/{script_name}"]
    return argv


def run_safe_python(code, work_dir=None, timeout=10, max_output=20000):
    source = str(code or "")
    if not source.strip():
        err = ValueError("code required")
        err.status = 400
        raise err
    if len(source) > 50000:
        err = ValueError("code too large")
        err.status = 413
        raise err
    bwrap = shutil.which(os.environ.get("BWRAP_PATH", "bwrap"))
    if not bwrap:
        raise JailUnavailableError(
            "python jail unavailable (bubblewrap required)")
    own_dir = work_dir is None
    directory = Path(work_dir) if work_dir else Path(
        tempfile.mkdtemp(prefix="nexus-py-"))
    directory.mkdir(parents=True, exist_ok=True)
    script_name = f"_run_{uuid.uuid4().hex[:8]}.py"
    script = directory / script_name
    script.write_text(source, encoding="utf-8")
    timeout = min(max(int(timeout or 10), 1), 30)
    try:
        try:
            proc = subprocess.run(
                _argv(bwrap, directory, script_name),
                capture_output=True, text=True, timeout=timeout)
            output = (proc.stdout + proc.stderr).strip()
            return {"ok": proc.returncode == 0,
                    "exitCode": proc.returncode, "timedOut": False,
                    "truncated": len(output) > max_output,
                    "output": redact(output[:max_output]),
                    "jail": "bubblewrap"}
        except subprocess.TimeoutExpired as e:
            output = ((e.stdout or b"") + (e.stderr or b""))
            if isinstance(output, bytes):
                output = output.decode("utf-8", "replace")
            return {"ok": False, "exitCode": None, "timedOut": True,
                    "truncated": False,
                    "output": redact(output.strip()[:max_output]),
                    "jail": "bubblewrap"}
        except OSError as e:
            raise JailUnavailableError(
                f"jail failed to start: {redact(str(e))[:200]}")
    finally:
        script.unlink(missing_ok=True)
        if own_dir:
            shutil.rmtree(directory, ignore_errors=True)
