"""Sable project context: SABLE.md instructions + .sable/rules/*.md +
auto memory (.sable/memory/MEMORY.md), loaded into every chat session.

Original Sable implementation of the documented pattern: instructions the
user writes are context, not enforced configuration (permissions/hooks are
the enforcement layer). Auto memory is notes Sable appends from explicit
user corrections ("تذكر أن..."), capped and deduplicated.
"""
import hashlib
from pathlib import Path
from . import db, checkpoints
from .security import safe_path, encrypt, decrypt, is_sealed, sanitize_user

def _auto_notes(user, workspace):
    """Auto-memory notes are sealed per user in MEMORY.md (one sable2 token
    per line); legacy plaintext lines are migrated on first read. SABLE.md
    itself stays a plain user-authored file by design."""
    f = workspace / ".sable" / "memory" / "MEMORY.md"
    raw = _read(f, 100000)
    if not raw:
        return [], f
    notes, migrated = [], False
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        token = line[2:].strip() if line.startswith("- ") else line
        if is_sealed(token):
            plain = decrypt(user, "auto-memory", token, "note")
            if plain:
                notes.append(plain)
        else:  # legacy plaintext note -> seal it now
            notes.append(token)
            migrated = True
    if migrated:
        _write_auto(user, f, notes)
    return notes, f

def _write_auto(user, f, notes):
    f.parent.mkdir(parents=True, exist_ok=True)
    body = "# Sable auto memory (sealed per user)\n" + "\n".join(
        "- " + encrypt(user, "auto-memory", n, "note") for n in notes[-100:]) + "\n"
    f.write_text(body, encoding="utf-8")
    try:
        import os; os.chmod(f, 0o600)
    except OSError:
        pass

TEMPLATE = """# SABLE.md — تعليمات المشروع
<!-- يُقرأ في بداية كل جلسة. اكتب هنا ما لا تريد إعادة شرحه كل مرة. -->

## أوامر البناء والاختبار
- (مثال) الاختبار: python3 -m unittest

## قواعد المشروع
- (مثال) الرد بالعربية العراقية قصير ومباشر.
"""

def _read(p: Path, cap=8000):
    try:
        return p.read_text(encoding="utf-8", errors="replace")[:cap] if p.is_file() else ""
    except OSError:
        return ""

def load_context(workspace: Path, cap=12000):
    files, parts = [], []
    main = workspace / "SABLE.md"
    text = _read(main)
    if text:
        files.append("SABLE.md"); parts.append(f"[SABLE.md]\n{text}")
    rules_dir = workspace / ".sable" / "rules"
    if rules_dir.is_dir():
        for f in sorted(rules_dir.glob("*.md")):
            t = _read(f, 3000)
            if t:
                files.append(f".sable/rules/{f.name}"); parts.append(f"[rule {f.name}]\n{t}")
    notes, _ = _auto_notes(sanitize_user(workspace.name), workspace)
    if notes:
        files.append(".sable/memory/MEMORY.md")
        parts.append("[auto memory]\n" + "\n".join("- " + n for n in notes)[:4000])
    joined = "\n\n".join(parts)[:cap]
    return {"files": files, "context": joined, "chars": len(joined)}

def get_instructions(workspace: Path):
    ctx = load_context(workspace)
    return {"sable_md": _read(workspace / "SABLE.md"), "exists": (workspace / "SABLE.md").is_file(),
            "context_files": ctx["files"], "context_chars": ctx["chars"]}

def write_instructions(user, workspace: Path, content: str):
    ck = checkpoints.snapshot(user, workspace, "SABLE.md", label="instructions")
    if len(str(content)) > 65536:
        raise ValueError("project instructions too large (64KB max)")
    (workspace / "SABLE.md").write_text(str(content), encoding="utf-8")
    db.audit(user, "project.instructions_write", f"{len(str(content))} chars")
    return {"written": True, "checkpoint_id": ck["id"] if ck else None,
            **get_instructions(workspace)}

def init_instructions(user, workspace: Path):
    if (workspace / "SABLE.md").is_file():
        return {"created": False, "note": "SABLE.md موجود أصلاً، لم يُستبدل", **get_instructions(workspace)}
    checkpoints.snapshot(user, workspace, "SABLE.md", label="init")
    (workspace / "SABLE.md").write_text(TEMPLATE, encoding="utf-8")
    db.audit(user, "project.init", "SABLE.md template created")
    return {"created": True, **get_instructions(workspace)}

def append_auto_memory(user, workspace: Path, note: str):
    note = " ".join(str(note).split())[:300]
    if not note:
        return {"saved": False}
    user = sanitize_user(user)
    notes, f = _auto_notes(user, workspace)
    if note.lower() in [n.lower() for n in notes]:
        return {"saved": False, "note": "موجودة أصلاً في الذاكرة التلقائية"}
    notes.append(note)
    _write_auto(user, f, notes)
    db.audit(user, "project.auto_memory",
             "sha256:" + hashlib.sha256(note.encode()).hexdigest()[:16])
    return {"saved": True, "note": note}
