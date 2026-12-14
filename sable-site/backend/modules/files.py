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
        for child in sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
            entries.append({"name": child.name, "path": str(child.relative_to(workspace.resolve())),
                            "is_dir": child.is_dir(), "size": child.stat().st_size if child.is_file() else None})
        return {"path": rel or ".", "is_dir": True, "entries": entries}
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
    return p.read_bytes(), mimetypes.guess_type(p.name)[0] or "application/octet-stream", p.name
