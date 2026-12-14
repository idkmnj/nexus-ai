"""Sable files: list/read/write/upload/download confined to the workspace root."""
import base64, mimetypes
from pathlib import Path
from . import db, checkpoints
from .security import safe_path, PathEscape  # noqa: F401  (re-exported for server)

MAX_BYTES = 10 * 1024 * 1024

def checkpoints_enabled(user):
    """Auto-backup before touching any file; toggled from Settings (default on)."""
    try:
        row=db.query_one("SELECT value FROM settings WHERE user_id=? AND key='checkpoints_enabled'",(user,))
        if row is None: return True
        return str(row["value"]).lower() not in ("0","false","off","no")
    except Exception:
        return True

def list_or_read(workspace: Path, rel: str):
    p = safe_path(workspace, rel or ".")
    if not p.exists(): raise FileNotFoundError(rel)
    if p.is_dir():
        entries = []
        children = []
        for child in p.iterdir():
            children.append(child)
            if len(children) >= 1000:
                break
        for child in sorted(children, key=lambda x: (not x.is_dir(), x.name.lower())):
            entries.append({"name": child.name, "path": str(child.relative_to(workspace.resolve())),
                            "is_dir": child.is_dir(), "size": child.stat().st_size if child.is_file() else None})
        return {"path": rel or ".", "is_dir": True, "entries": entries,
                "truncated": len(children) >= 1000}
    size = p.stat().st_size
    if size > MAX_BYTES:  # never load an unbounded file into memory/JSON
        return {"path": rel, "is_dir": False, "size": size, "content": None,
                "content_base64": None, "too_large": True,
                "note": f"file exceeds {MAX_BYTES // (1024*1024)}MB inline limit; use download"}
    data = p.read_bytes()
    try: content = data.decode("utf-8")
    except UnicodeDecodeError: content = None
    return {"path": rel, "is_dir": False, "size": len(data), "content": content,
            "content_base64": None if content is not None else base64.b64encode(data).decode()}

def write(user, workspace: Path, rel: str, content: str):
    p = safe_path(workspace, rel)
    if p == workspace.resolve(): raise ValueError("path must name a file")
    data = str(content).encode()
    if len(data) > MAX_BYTES: raise ValueError("file too large (10MB max)")
    preview = checkpoints.diff(workspace, rel, str(content))
    ck = checkpoints.snapshot(user, workspace, rel, label="write") if checkpoints_enabled(user) else None
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    db.audit(user, "file.write", rel)
    return {"path": rel, "size": len(data), "written": True,
            "checkpoint_id": ck["id"] if ck else None,
            "backup": {"enabled": checkpoints_enabled(user), "before_write": bool(ck),
                       "checkpoint_id": ck["id"] if ck else None},
            "diff_summary": {"added": preview["added"], "removed": preview["removed"]}}

def edit(user, workspace: Path, rel: str, old_text: str, new_text: str,
         replace_all: bool = False):
    """Surgical exact-match edit (competitor Edit-tool pattern, original code).

    Whole-file write was Sable's only edit path, which risks clobbering and
    wastes model tokens. This replaces an exact snippet: zero matches or an
    ambiguous multi-match (without replace_all) writes nothing. Checkpoint
    and diff summary mirror write()."""
    p = safe_path(workspace, rel)
    if not p.is_file():
        raise FileNotFoundError(rel)
    if not old_text:
        raise ValueError("old_text required")
    if len(str(new_text).encode()) > MAX_BYTES:
        raise ValueError("new_text too large (10MB max)")
    if p.stat().st_size > MAX_BYTES:
        raise ValueError("file too large to edit inline (10MB max)")
    content = p.read_text(encoding="utf-8")  # binary raises UnicodeDecodeError
    count = content.count(old_text)
    if count == 0:
        raise ValueError("old_text not found; nothing written")
    if count > 1 and not replace_all:
        raise ValueError(
            f"old_text matches {count} places; add context or replace_all=true")
    updated = content.replace(old_text, str(new_text)) if replace_all \
        else content.replace(old_text, str(new_text), 1)
    preview = checkpoints.diff(workspace, rel, updated)
    ck = checkpoints.snapshot(user, workspace, rel, label="edit") \
        if checkpoints_enabled(user) else None
    p.write_text(updated, encoding="utf-8")
    db.audit(user, "file.edit", f"{rel} ({count} match)")
    return {"path": rel, "edited": True, "replacements": count if replace_all else 1,
            "checkpoint_id": ck["id"] if ck else None,
            "diff_summary": {"added": preview["added"],
                             "removed": preview["removed"]}}


def upload(user, workspace: Path, rel: str, data: bytes):
    if len(data) > MAX_BYTES: raise ValueError("file too large (10MB max)")
    p = safe_path(workspace, rel)
    ck = checkpoints.snapshot(user, workspace, rel, label="upload") if checkpoints_enabled(user) else None
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    db.audit(user, "file.upload", f"{rel} ({len(data)} bytes)")
    return {"path": rel, "size": len(data), "uploaded": True,
            "checkpoint_id": ck["id"] if ck else None}

def download(workspace: Path, rel: str):
    p = safe_path(workspace, rel)
    if not p.is_file(): raise FileNotFoundError(rel)
    if p.stat().st_size > 50 * 1024 * 1024:
        raise ValueError("file too large to download inline (50MB max)")
    return p.read_bytes(), mimetypes.guess_type(p.name)[0] or "application/octet-stream", p.name
