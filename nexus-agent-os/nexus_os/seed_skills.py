"""Original seed skills (shared seed_skills.json) + skill selector.

Seeding writes SKILL.md files into the owner's own skills dir,
idempotently (existing files are never overwritten). Selector is
deterministic keyword overlap (Arabic + English), no model call,
over skills the caller already scoped to one user.
"""
import json
import re
from pathlib import Path

from .security import redact

SEED_PATH = Path(__file__).resolve().parent.parent / "seed_skills.json"


def load_seed_skills():
    return json.loads(SEED_PATH.read_text(encoding="utf-8"))


def verify_seed_skills(skills=None):
    skills = load_seed_skills() if skills is None else skills
    names, problems = set(), []
    for s in skills:
        name = s.get("name", "")
        if not re.fullmatch(r"[a-z0-9-]+", name):
            problems.append(f"bad name {name}")
        if name in names:
            problems.append(f"duplicate {name}")
        names.add(name)
        if not s.get("description") or \
                f"name: {name}" not in s.get("skill_markdown", ""):
            problems.append(f"incomplete {name}")
        if re.search(r"tiktok|instagram|تيك\s*توك|انستغرام",
                     s.get("skill_markdown", ""), re.I):
            problems.append(f"excluded platform ops {name}")
        if redact(s.get("skill_markdown", "")) != s.get("skill_markdown", ""):
            problems.append(f"secret-like content {name}")
    return {"count": len(skills), "unique": len(names),
            "ok": not problems, "problems": problems}


def seed_skills_into(skills_dir):
    """Idempotent per-user seeding; returns counts."""
    skills_dir = Path(skills_dir)
    check = verify_seed_skills()
    if not check["ok"]:
        raise ValueError(f"seed invalid: {check['problems']}")
    inserted = 0
    for s in load_seed_skills():
        target = skills_dir / s["name"] / "SKILL.md"
        if target.exists():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(s["skill_markdown"], encoding="utf-8")
        inserted += 1
    present = sum(1 for s in load_seed_skills()
                  if (skills_dir / s["name"] / "SKILL.md").exists())
    return {"seeded": inserted, "total": check["count"],
            "present": present}


# --- selector ---------------------------------------------------------------
_STOP = set(("the a an and or to of in for with on is are be "
             "في من إلى على أن إن ما لا هو هي كان هذا هذه ذلك مع عند "
             "بعد قبل أو ثم ابغي اريد أريد سوي اعمل اجعل خلي please "
             "make do").split())
_HINTS = [
    (r"كود|برمج|خطأ|debug|code|python|javascript|sql|api",
     ["coding-helper", "debugging", "code-review", "api-design"]),
    (r"قاعدة|نيون|postgres|neon|جدول|schema", ["sql-neon", "api-design"]),
    (r"واجهة|تصميم|ui|ux|html|css", ["frontend-ui"]),
    (r"اختبار|فحص|test|qa|تحقق", ["testing-qa", "code-review"]),
    (r"أمان|ثغرة|security|ssrf|اختراق", ["security-audit"]),
    (r"مصنع|معجزة|factory|بناء كامل", ["factory-build"]),
    (r"متصفح|رابط|browser|fetch|ابحث", ["safe-browser-research"]),
    (r"بايثون|python|سجن|jail", ["python-sandbox", "coding-helper"]),
    (r"بيانات|تحليل|data|ارقام|أرقام", ["data-analysis"]),
    (r"اكتب|صياغة|رسالة|نص", ["arabic-writing"]),
    (r"خطة|plan|استراتيجية", ["planning"]),
    (r"نشر|deploy|git|اصدار|إصدار", ["git-release", "testing-qa"]),
    (r"سرعة|اداء|أداء|performance|بطيء", ["performance"]),
    (r"توثيق|وثائق|docs|readme", ["documentation"]),
]


def _normalize(text):
    text = str(text or "").lower()
    text = re.sub(r"[ً-ٰٟ]", "", text)
    text = text.replace("إ", "ا").replace("أ", "ا").replace("آ", "ا")
    text = text.replace("ى", "ي").replace("ة", "ه")
    return re.sub(r"[^\w\s]+", " ", text, flags=re.UNICODE)


def _tokens(text):
    return {t for t in _normalize(text).split()
            if len(t) > 2 and t not in _STOP}


def select_skills(prompt, skills, limit=4):
    prompt_tokens = _tokens(prompt)
    hinted = {}
    for rank, (pattern, names) in enumerate(_HINTS):
        if re.search(pattern, str(prompt or ""), re.I):
            for i, name in enumerate(names):
                hinted.setdefault(name, rank * 10 + i)
    scored = []
    for s in skills or []:
        name = str(s.get("name", ""))
        hay = _tokens(f"{name.replace('-', ' ')} "
                      f"{s.get('description', '')} "
                      f"{str(s.get('skill_markdown') or s.get('body') or '')[:1500]}")
        score = len(prompt_tokens & hay)
        if name in hinted:
            score += 5
        if _normalize(name.replace("-", " ")) in _normalize(prompt):
            score += 5
        if score > 0:
            scored.append({"name": name, "score": score,
                           "description": redact(
                               str(s.get("description", "")))[:200],
                           "skill": s,
                           "_rank": hinted.get(name, 999)})
    scored.sort(key=lambda x: (-x["score"], x["_rank"], x["name"]))
    result = scored[:max(1, min(int(limit or 4), 8))]
    for item in result:
        item.pop("_rank", None)
    return result
