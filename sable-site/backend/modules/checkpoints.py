"""Sable checkpoints: snapshot a file before every write so edits can be
reviewed as a diff and rewound. Original Sable implementation.
Snapshots live under workspace/.sable/checkpoints/ as JSON (content base64).
"""
import base64, difflib, json, os, time, uuid
from pathlib import Path
from . import db
from .security import safe_path

MAX_SINGLE_BYTES = 10 * 1024 * 1024
MAX_COUNT = 200
# Total byte cap per workspace: count alone allowed 200 x 10MB = 2GB.
MAX_TOTAL_BYTES = int(os.environ.get("SABLE_CHECKPOINT_MAX_BYTES",
                                     str(64 * 1024 * 1024)))

def _prune(d: Path, keep: Path):
    """Drop oldest snapshots until count and total bytes fit the caps.
    The just-written checkpoint is never pruned."""
    try:
        snaps = sorted(d.glob("*.json"), key=lambda p: (p.stat().st_mtime_ns, p.name), reverse=True)
        snaps.sort(key=lambda p: p != keep)  # just-written first, then newest
        total, kept = 0, 0
        for snap in snaps:
            try: size = snap.stat().st_size
            except OSError: continue
            if snap != keep and (kept >= MAX_COUNT
                                 or total + size > MAX_TOTAL_BYTES):
                try: snap.unlink()
                except OSError: pass
                continue
            total += size; kept += 1
    except OSError:
        pass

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
    if existed and p.stat().st_size > MAX_SINGLE_BYTES:
        return None  # never snapshot an unbounded file into memory/JSON
    data = p.read_bytes() if existed else b""
    cid = f"{int(time.time()*1000)}-{uuid.uuid4().hex[:8]}"
    meta = {"id": cid, "path": rel, "existed": existed, "label": label, "user": user,
            "created_at": db.now(), "size": len(data),
            "content_base64": base64.b64encode(data).decode()}
    d = _dir(workspace)
    target = d / f"{cid}.json"
    target.write_text(json.dumps(meta), encoding="utf-8")
    _prune(d, keep=target)
    return {k: meta[k] for k in ("id", "path", "existed", "label", "created_at", "size")}

def list_checkpoints(workspace: Path, limit=50):
    """Metadata only: parse just the JSON head (content_base64 is last),
    never load every snapshot body to list them."""
    import re as _re
    limit = max(1, min(MAX_COUNT, int(limit or 50)))
    items = []
    for f in sorted(_dir(workspace).glob("*.json"), reverse=True)[:limit]:
        try:
            with open(f, "rb") as fh:
                head = fh.read(4096).decode("utf-8", "replace")
            m = {}
            for key in ("id", "path", "label", "created_at"):
                mm = _re.search(rf'"{key}":\s*"((?:[^"\\]|\\.)*)"', head)
                m[key] = json.loads(f'"{mm.group(1)}"') if mm else None
            mm = _re.search(r'"existed":\s*(true|false)', head)
            m["existed"] = bool(mm and mm.group(1) == "true")
            mm = _re.search(r'"size":\s*(\d+)', head)
            m["size"] = int(mm.group(1)) if mm else None
            items.append(m)
        except Exception:
            continue
    return items

def restore(user, workspace: Path, checkpoint_id: str):
    f = _dir(workspace) / f"{Path(checkpoint_id).name}.json"
    if not f.is_file():
        raise FileNotFoundError(f"checkpoint {checkpoint_id} not found")
    if f.stat().st_size > MAX_SINGLE_BYTES * 2:  # base64 inflates ~4/3
        raise ValueError("checkpoint file too large to restore safely")
    meta = json.loads(f.read_text(encoding="utf-8"))
    if len(meta.get("content_base64") or "") > MAX_SINGLE_BYTES * 2:
        raise ValueError("checkpoint content too large to restore safely")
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
    if p.is_file() and p.stat().st_size > 2 * 1024 * 1024:
        return {"path": rel, "exists": True, "added": 0, "removed": 0,
                "diff": "[diff skipped: existing file over 2MB]"}
    old = p.read_text(encoding="utf-8", errors="replace") if p.is_file() else ""
    new_content = str(new_content)[:2 * 1024 * 1024]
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
