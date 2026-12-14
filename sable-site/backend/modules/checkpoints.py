"""Sable checkpoints: snapshot a file before every write so edits can be
reviewed as a diff and rewound. Original Sable implementation.
Snapshots live under workspace/.sable/checkpoints/ as JSON (content base64).
"""
import base64, difflib, json, time, uuid
from pathlib import Path
from . import db
from .security import safe_path

def _dir(workspace: Path) -> Path:
    d = workspace / ".sable" / "checkpoints"
    d.mkdir(parents=True, exist_ok=True)
    return d

def snapshot(user, workspace: Path, rel: str, label="write"):
    """Save current state of rel (or its absence). Returns checkpoint meta."""
    if rel.replace("\\", "/").startswith(".sable/"):
        return None
    p = safe_path(workspace, rel)
    existed = p.is_file()
    data = p.read_bytes() if existed else b""
    cid = f"{int(time.time()*1000)}-{uuid.uuid4().hex[:8]}"
    meta = {"id": cid, "path": rel, "existed": existed, "label": label, "user": user,
            "created_at": db.now(), "size": len(data),
            "content_base64": base64.b64encode(data).decode()}
    (_dir(workspace) / f"{cid}.json").write_text(json.dumps(meta), encoding="utf-8")
    return {k: meta[k] for k in ("id", "path", "existed", "label", "created_at", "size")}

def list_checkpoints(workspace: Path, limit=50):
    items = []
    for f in sorted(_dir(workspace).glob("*.json"), reverse=True)[:limit]:
        try:
            m = json.loads(f.read_text(encoding="utf-8"))
            items.append({k: m.get(k) for k in ("id", "path", "existed", "label", "created_at", "size")})
        except Exception:
            continue
    return items

def restore(user, workspace: Path, checkpoint_id: str):
    f = _dir(workspace) / f"{Path(checkpoint_id).name}.json"
    if not f.is_file():
        raise FileNotFoundError(f"checkpoint {checkpoint_id} not found")
    meta = json.loads(f.read_text(encoding="utf-8"))
    rel = meta["path"]
    before = snapshot(user, workspace, rel, label="pre-restore")
    p = safe_path(workspace, rel)
    if meta["existed"]:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(base64.b64decode(meta["content_base64"]))
        action = "restored"
    else:
        if p.is_file():
            p.unlink()
        action = "removed (file did not exist at checkpoint)"
    db.audit(user, "checkpoint.restore", f"{checkpoint_id} -> {rel} ({action})")
    return {"checkpoint_id": checkpoint_id, "path": rel, "action": action,
            "pre_restore_checkpoint": before["id"] if before else None}

def diff(workspace: Path, rel: str, new_content: str):
    """Unified diff preview of a pending write; writes nothing."""
    p = safe_path(workspace, rel)
    old = p.read_text(encoding="utf-8", errors="replace") if p.is_file() else ""
    lines = list(difflib.unified_diff(old.splitlines(), str(new_content).splitlines(),
                                      fromfile=f"a/{rel}", tofile=f"b/{rel}", lineterm=""))
    added = sum(1 for l in lines if l.startswith("+") and not l.startswith("+++"))
    removed = sum(1 for l in lines if l.startswith("-") and not l.startswith("---"))
    return {"path": rel, "exists": p.is_file(), "added": added, "removed": removed,
            "diff": "\n".join(lines)[:12000]}

def rollback_n(user, workspace: Path, n=1):
    """Restore the n-th most recent checkpoint (1 = latest). /rollback 1."""
    items=list_checkpoints(workspace, limit=200)
    if not items: raise FileNotFoundError("no checkpoints yet")
    if n<1 or n>len(items): raise ValueError(f"rollback {n}: only {len(items)} checkpoints")
    target=items[n-1]
    result=restore(user, workspace, target["id"])
    return {"rolled_back":n,"checkpoint":target,**result}
