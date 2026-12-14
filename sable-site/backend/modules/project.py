"""Sable project context: SABLE.md instructions + .sable/rules/*.md +
auto memory (.sable/memory/MEMORY.md), loaded into every chat session.

Original Sable implementation of the documented pattern: instructions the
user writes are context, not enforced configuration (permissions/hooks are
the enforcement layer). Auto memory is notes Sable appends from explicit
user corrections ("تذكر أن..."), capped and deduplicated.
"""
from pathlib import Path
from . import db, checkpoints
from .security import safe_path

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
    auto = _read(workspace / ".sable" / "memory" / "MEMORY.md", 4000)
    if auto:
        files.append(".sable/memory/MEMORY.md"); parts.append(f"[auto memory]\n{auto}")
    joined = "\n\n".join(parts)[:cap]
    return {"files": files, "context": joined, "chars": len(joined)}

def get_instructions(workspace: Path):
    ctx = load_context(workspace)
    return {"sable_md": _read(workspace / "SABLE.md"), "exists": (workspace / "SABLE.md").is_file(),
            "context_files": ctx["files"], "context_chars": ctx["chars"]}

def write_instructions(user, workspace: Path, content: str):
    ck = checkpoints.snapshot(user, workspace, "SABLE.md", label="instructions")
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
    mem_dir = workspace / ".sable" / "memory"
    mem_dir.mkdir(parents=True, exist_ok=True)
    f = mem_dir / "MEMORY.md"
    existing = _read(f, 20000)
    if note.lower() in existing.lower():
        return {"saved": False, "note": "موجودة أصلاً في الذاكرة التلقائية"}
    lines = [l for l in existing.splitlines() if l.strip()]
    lines.append(f"- {note}")
    lines = lines[-100:]  # cap: newest 100 notes
    f.write_text("# Sable auto memory\n" + "\n".join(
        l for l in lines if not l.startswith("# Sable auto memory")) + "\n", encoding="utf-8")
    db.audit(user, "project.auto_memory", note[:120])
    return {"saved": True, "note": note}
