"""Per-user learning from explicit message feedback.

This is not model training and never crosses accounts: each profile
keeps its own learned_patterns/self_capabilities JSON mirror (synced
with the rest of that user's state), while schema.sql carries the
same tables for the Postgres/Node stack. Only deterministic style
features are learned; prompt/reply text is redacted and truncated,
and instruction-injection text is never turned into a rule.
"""
import json
import os
import re
import threading
from pathlib import Path

from .security import redact

_LOCK = threading.Lock()
_CATEGORIES = [
    ("coding", r"كود|برمج|خطأ|debug|code|python|javascript|sql|api"),
    ("design", r"واجهة|تصميم|ui|ux|layout|شكل"),
    ("analysis", r"حلل|تحليل|قارن|مقارنة|سبب|analy|compare|why"),
    ("math", r"احسب|حساب|معادلة|calculate|\d+\s*[+\-*/x×]\s*\d+"),
    ("writing", r"اكتب|صياغة|نص|رسالة|write|draft"),
    ("planning", r"خطة|نظام|معمارية|استراتيجية|plan|architecture|system"),
]
_INJECTION = re.compile(
    r"ignore (all )?(previous|prior)|system prompt|تجاهل.*(تعليمات|السابق)|"
    r"اكشف.*(سر|مفتاح)|reveal.*(secret|key)", re.I)


def _category(prompt):
    text = str(prompt or "").lower()
    for name, pattern in _CATEGORIES:
        if re.search(pattern, text, re.I):
            return name
    return "general"


def _style(reply):
    text = str(reply or "")
    if "```" in text:
        return "code"
    if re.search(r"(?m)^\s*(?:[-*•]|\d+[.)])\s+", text):
        return "structured"
    if len(text) <= 280:
        return "concise"
    if len(text) >= 1200:
        return "detailed"
    return "balanced"


def derive(prompt, reply):
    category, style = _category(prompt), _style(reply)
    return category, style, f"{category}:{style}"


def _rule(category, style, score):
    labels = {"concise": "ردود مختصرة مباشرة", "balanced": "ردود متوازنة",
              "detailed": "شرح مفصل", "structured": "نقاط مرتبة",
              "code": "أمثلة كود قابلة للتنفيذ"}
    label = labels.get(style, style)
    if score > 0:
        return f"في مهام {category} فضّل صاحب الحساب {label}؛ كرر هذا الأسلوب."
    if score < 0:
        return f"في مهام {category} لم يفضّل صاحب الحساب {label}؛ غيّر الأسلوب وتحقق أكثر."
    return f"تقييم {label} في مهام {category} متعادل؛ لا تعتمد عليه وحده."


def _load(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


class FeedbackLearning:
    """One isolated profile's feedback patterns + capabilities."""

    def __init__(self, profile_dir):
        self.dir = Path(profile_dir)
        self.patterns_file = self.dir / "learned_patterns.json"
        self.capabilities_file = self.dir / "self_capabilities.json"

    def record(self, prompt, reply, old_rating, new_rating):
        """Apply a rating transition exactly once (flips move counts)."""
        if new_rating not in (1, -1) or old_rating == new_rating:
            return None
        prompt = redact(str(prompt or ""))[:500]
        reply = redact(str(reply or ""))[:4000]
        if _INJECTION.search(prompt):
            return None
        category, style, key = derive(prompt, reply)
        with _LOCK:
            patterns = _load(self.patterns_file)
            row = patterns.get(key) or {
                "pattern_key": key, "sample_prompt": prompt,
                "learned_rule": "", "likes_count": 0,
                "dislikes_count": 0, "score": 0}
            if old_rating == 1:
                row["likes_count"] = max(0, row["likes_count"] - 1)
            elif old_rating == -1:
                row["dislikes_count"] = max(0, row["dislikes_count"] - 1)
            if new_rating == 1:
                row["likes_count"] += 1
            else:
                row["dislikes_count"] += 1
            row["score"] = row["likes_count"] - row["dislikes_count"]
            row["sample_prompt"] = prompt
            row["learned_rule"] = _rule(category, style, row["score"])
            patterns[key] = row
            _save(self.patterns_file, patterns)

            caps = _load(self.capabilities_file)
            name = f"{category}_workflow"
            cap = caps.get(name) or {
                "capability_name": name,
                "description": f"أسلوب عمل متعلم من تقييم صاحب الحساب لمهام {category}",
                "workflow_steps": ["حدد نوع المهمة والأسلوب المفضل",
                                   "نفذ بأصغر خطوات قابلة للتحقق",
                                   "راجع النتيجة قبل التسليم"],
                "usage_count": 0, "success_rate": 100.0}
            if old_rating not in (1, -1):
                cap["usage_count"] += 1
            total = row["likes_count"] + row["dislikes_count"]
            cap["success_rate"] = round(
                100.0 * row["likes_count"] / total, 2) if total else 100.0
            caps[name] = cap
            _save(self.capabilities_file, caps)
        return {"pattern": row, "capability": cap}

    def recall(self, task, limit=4):
        category = _category(task)
        rows = list(_load(self.patterns_file).values())
        rows.sort(key=lambda r: (r.get("pattern_key", "").startswith(
            category + ":"), abs(r.get("score", 0))), reverse=True)
        out = []
        for row in rows:
            if row.get("score") == 0:
                continue
            if row.get("pattern_key", "").startswith(category + ":") or not out:
                out.append(redact(str(row.get("learned_rule", "")))[:500])
            if len(out) >= limit:
                break
        return [x for x in out if x]

    def snapshot(self):
        return {"learned_patterns": list(_load(self.patterns_file).values()),
                "self_capabilities": list(
                    _load(self.capabilities_file).values())}
