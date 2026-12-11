"""Smart model routing: fast/cheap brain for simple turns, strong
reasoning brain for planning, coding and debugging.

Classification is deterministic (keywords AR+EN, length, code fences) so
it is testable offline and never costs a model call. The decision and its
reason are recorded on the agent (`last_route`) and emitted as an event,
so the dashboard can show *why* a brain was chosen.
"""
import re

_COMPLEX = [
    # English
    "code", "debug", "refactor", "architecture", "design", "plan",
    "analyze", "analyse", "compare", "implement", "build", "fix",
    "error", "exception", "algorithm", "optimize", "review", "research",
    "step by step", "multi-step", "deploy", "database", "api",
    # Arabic / Iraqi
    "برمجة", "كود", "صحح", "صلّح", "صلح", "خطأ", "خطة", "خطط", "حلل",
    "تحليل", "قارن", "مقارنة", "صمم", "تصميم", "ابنِ", "ابني", "طوّر",
    "طور", "راجع", "مراجعة", "ابحث", "بحث", "نفّذ", "نفذ", "مشروع",
    "قاعدة بيانات", "خوارزمية", "معمارية",
]
_SIMPLE = [
    "summarize", "summary", "translate", "hello", "hi", "thanks",
    "calculate", "what is", "who is", "when",
    "لخص", "تلخيص", "ترجم", "ترجمة", "مرحبا", "هلا", "شكرا", "احسب",
    "شنو", "منو", "متى", "وين",
]


def classify_task(task: str) -> dict:
    """Return {tier: 'fast'|'reasoning', score, reasons[]}."""
    text = (task or "").strip()
    low = text.lower()
    score, reasons = 0, []
    if "```" in text:
        score += 3
        reasons.append("contains code fence")
    if len(text) > 600:
        score += 3
        reasons.append(f"long task ({len(text)} chars)")
    elif len(text) > 220:
        score += 1
        reasons.append(f"medium task ({len(text)} chars)")
    hits = [w for w in _COMPLEX if w in low]
    if hits:
        score += min(4, len(hits))
        reasons.append("complex keywords: " + ", ".join(hits[:4]))
    if re.search(r"(^|\n)\s*(\d+[.)]|[-*])\s", text):
        score += 1
        reasons.append("multi-part list")
    simple_hits = [w for w in _SIMPLE if w in low]
    if simple_hits and not hits:
        score -= 2
        reasons.append("simple keywords: " + ", ".join(simple_hits[:3]))
    tier = "reasoning" if score >= 2 else "fast"
    return {"tier": tier, "score": score,
            "reasons": reasons or ["short plain request"]}


class SmartRouter:
    """Picks a provider per task. Falls back to whichever brain exists."""

    def __init__(self, reasoning, fast=None, enabled: bool = True):
        self.reasoning = reasoning
        self.fast = fast
        self.enabled = enabled

    def pick(self, task: str):
        decision = classify_task(task)
        if not self.enabled or self.fast is None:
            decision["tier"] = "reasoning"
            decision["reasons"].append("routing off or no fast brain configured")
            return self.reasoning, decision
        provider = self.fast if decision["tier"] == "fast" else self.reasoning
        decision["model"] = getattr(getattr(provider, "cfg", None), "model", "?")
        return provider, decision
