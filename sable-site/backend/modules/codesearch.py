"""Sable code search: read-only grep/glob over the user's workspace.

Original Sable implementation closing a core coding-agent gap (competitors
ship first-class Grep/Glob tools; Sable previously could only read a named
file or run an approved terminal grep). Read-only, confined to the workspace
via security.safe_path, no shell, no network, no keys.

Safety bounds: VCS/agent-internal dirs skipped, binary and oversized files
skipped, file/result caps, matched lines truncated. Symlinks escaping the
workspace are never followed (resolved path must stay inside the root).
"""
import fnmatch
import re
from pathlib import Path

from .security import safe_path

SKIP_DIRS = {".git", ".sable", "__pycache__", "node_modules", ".venv", "venv",
             ".mypy_cache", ".pytest_cache", "dist", "build"}
MAX_FILES = 2000
MAX_FILE_BYTES = 512 * 1024
MAX_RESULTS = 100
MAX_GLOB_RESULTS = 200
MAX_LINE_CHARS = 300


def _iter_files(workspace: Path, base: Path):
    """Yield workspace-confined regular files under base, bounded."""
    root = workspace.resolve()
    count = 0
    stack = [base]
    while stack and count < MAX_FILES:
        current = stack.pop()
        try:
            children = sorted(current.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            continue
        for child in children:
            if count >= MAX_FILES:
                break
            if child.is_dir() and not child.is_symlink():
                if child.name not in SKIP_DIRS:
                    stack.append(child)
            elif child.is_file():
                try:
                    resolved = child.resolve()
                except OSError:
                    continue
                if root not in resolved.parents:
                    continue  # symlink escape: never read outside workspace
                count += 1
                yield child


def grep(workspace: Path, pattern, path=".", include="", case_sensitive=False,
         context=0, limit=MAX_RESULTS):
    """Search file contents. pattern is a regex; returns path:line matches."""
    pattern = str(pattern or "")
    if not pattern:
        raise ValueError("pattern required")
    if len(pattern) > 500:
        raise ValueError("pattern too long (500 chars max)")
    if re.search(r"\([^)]*[+*]\)\s*[+*{]", pattern) or "\\1" in pattern:
        raise ValueError("nested-quantifier/backreference regex refused (ReDoS safety)")
    try:
        rx = re.compile(pattern, 0 if case_sensitive else re.IGNORECASE)
    except re.error as e:
        raise ValueError(f"invalid regex: {e}")
    base = safe_path(workspace, path or ".")
    if not base.exists():
        raise FileNotFoundError(path)
    limit = max(1, min(int(limit or MAX_RESULTS), MAX_RESULTS))
    context = max(0, min(int(context or 0), 3))
    root = workspace.resolve()
    files = [base] if base.is_file() else list(_iter_files(workspace, base))
    matches, scanned, truncated = [], 0, False
    for f in files:
        rel = str(f.resolve().relative_to(root))
        if include and not fnmatch.fnmatch(rel, include) \
                and not fnmatch.fnmatch(f.name, include):
            continue
        try:
            if f.stat().st_size > MAX_FILE_BYTES:
                continue
            raw = f.read_bytes()
        except OSError:
            continue
        if b"\x00" in raw[:8192]:
            continue  # binary
        scanned += 1
        lines = raw.decode("utf-8", errors="replace").splitlines()
        for i, line in enumerate(lines):
            if rx.search(line[:4000]):
                entry = {"path": rel, "line": i + 1,
                         "text": line.strip()[:MAX_LINE_CHARS]}
                if context:
                    entry["context_before"] = [
                        lines[j].strip()[:MAX_LINE_CHARS]
                        for j in range(max(0, i - context), i)]
                    entry["context_after"] = [
                        lines[j].strip()[:MAX_LINE_CHARS]
                        for j in range(i + 1, min(len(lines), i + 1 + context))]
                matches.append(entry)
                if len(matches) >= limit:
                    truncated = True
                    break
        if truncated:
            break
    return {"pattern": pattern, "matches": matches, "count": len(matches),
            "files_scanned": scanned, "truncated": truncated}


def glob(workspace: Path, pattern, limit=MAX_GLOB_RESULTS):
    """Find files by glob pattern (e.g. '**/*.py'), confined and bounded."""
    pattern = str(pattern or "").strip()
    if not pattern:
        raise ValueError("pattern required")
    if len(pattern) > 300 or "\x00" in pattern:
        raise ValueError("invalid glob pattern")
    if pattern.startswith("/") or ".." in Path(pattern).parts:
        raise ValueError("glob pattern must stay inside the workspace")
    limit = max(1, min(int(limit or MAX_GLOB_RESULTS), MAX_GLOB_RESULTS))
    root = workspace.resolve()
    out, truncated = [], False
    for f in _iter_files(workspace, root):
        rel = str(f.resolve().relative_to(root))
        if fnmatch.fnmatch(rel, pattern) or fnmatch.fnmatch(f.name, pattern) \
                or Path(rel).match(pattern):
            try:
                size = f.stat().st_size
            except OSError:
                size = None
            out.append({"path": rel, "size": size})
            if len(out) >= limit:
                truncated = True
                break
    out.sort(key=lambda e: e["path"])
    return {"pattern": pattern, "files": out, "count": len(out),
            "truncated": truncated}
