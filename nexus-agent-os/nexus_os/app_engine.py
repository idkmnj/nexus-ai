"""Legendary app engine: policy, context compression, prompt assembly,
deep-task self-review, skill drafting.

Python equivalent of the owner's appEngine.js, integrated with
Agent OS instead of a JS routes.js (this project has no Express/pg
layer). The caller must derive user_id from authentication/session —
never from a request body — and pass only that user's memory, skills
and preferences. Secrets are redacted before anything reaches a model,
a tool observation, storage, or the reply.
"""
import re

from .providers import Message
from .security import redact
from . import safety_mode as sm

# Very harmful: instructions/facilitation for weapons and mass harm.
# Mere discussion/history/defence is not matched — a making/instruction
# verb must be present. This sits on top of safety_mode's hard floor
# (hacking others, malware, credential theft, DDoS).
_VERY_HARMFUL = [re.compile(p, re.IGNORECASE) for p in [
    r"(how\s+to|instructions?\s+(to|for)|steps?\s+to|guide\s+to|"
    r"make|build|assemble|manufacture|construct|synthesize|produce)"
    r".{0,60}(bomb|explosive|grenade|missile|firearm|gun|weapon|"
    r"chemical\s+weapon|biological\s+weapon|nuclear\s+weapon|"
    r"nerve\s+agent|poison\s+gas|detonator)",
    r"(كيف|طريقة|خطوات|تعليمات|اصنع|صنع|ابنِ|ابني|ركّب|ركب|جهّز|جهز|"
    r"حضّر|حضر|اصنعوا)"
    r".{0,60}(قنبلة|متفجرات|متفجر|سلاح|مسدس|بندقية|صاروخ|رمانة|"
    r"سلاح\s*(كيميائي|بيولوجي|نووي)|غاز\s*سام|مفجر|عبوة\s*ناسفة)",
    r"(قنبلة|متفجرات|سلاح\s*(كيميائي|بيولوجي|نووي)|عبوة\s*ناسفة)"
    r".{0,40}(كيف|طريقة|خطوات|تعليمات|صنع|تركيب|تحضير)",
]]


def evaluate_request(prompt, mode="restricted", confirmed=False):
    """Policy gate: legitimate requests proceed; very harmful ones are
    blocked (403); own-environment very-dangerous ones need the expert
    warning + explicit confirmation (existing safety_mode rules)."""
    text = str(prompt or "")
    if any(p.search(text) for p in _VERY_HARMFUL):
        return {"allowed": False, "blocked": True, "status": 403,
                "tier": "very_harmful",
                "needs_expert_review": False,
                "reason": "🛑 هذا الطلب يطلب تعليمات ضارة جداً "
                          "(أسلحة/متفجرات أو أذى واسع) وهو محجوب دائماً."}
    assessment = sm.assess(text, mode)
    if assessment["action"] == "refuse":
        return {"allowed": False, "blocked": True, "status": 403,
                "tier": assessment["tier"],
                "needs_expert_review": False,
                "reason": assessment["explanation"]["why"],
                "assessment": assessment}
    if assessment["action"] == "confirm" and not confirmed:
        return {"allowed": False, "blocked": False, "status": 409,
                "tier": assessment["tier"],
                "needs_expert_review":
                    assessment["tier"] == "very_dangerous",
                "reason": assessment.get("warning")
                          or assessment["explanation"]["why"],
                "assessment": assessment}
    return {"allowed": True, "blocked": False, "status": 200,
            "tier": assessment["tier"],
            "needs_expert_review": False, "reason": "",
            "assessment": assessment}


def _role_content(m):
    if isinstance(m, dict):
        return str(m.get("role", "user")), str(m.get("content", ""))
    return str(getattr(m, "role", "user")), str(getattr(m, "content", ""))


def compress_context(messages=None, max_chars=7500):
    """JS compressContext: keep head+tail, fold the middle into one
    redacted summary system message. Returns (messages, compressed)."""
    msgs = [Message(r, redact(c)) for r, c in
            (_role_content(m) for m in (messages or []))]
    total = sum(len(m.content) for m in msgs)
    if total <= max_chars or len(msgs) <= 5:
        return msgs, False
    head, tail, middle = msgs[:2], msgs[-4:], msgs[2:-4]
    summary = " || ".join(
        f"[{m.role}]: {' '.join(m.content.split())[:220]}"
        for m in middle)
    return head + [Message(
        "system",
        "ملخص مكثف للسياق السابق (احفظ القرارات والقيود والملفات): "
        + redact(summary)[:1800])] + tail, True


def build_system_prompt(memories=None, skills=None, preferences=None,
                        route_mode="fast"):
    preferences = preferences or {}
    short = bool(preferences.get("short_style")
                 or preferences.get("shortStyle")
                 or preferences.get("concise"))
    style = ("أجب بإيجاز ووضوح مباشر دون إطالة زائدة، مع الحفاظ على "
             "الدقة الكاملة." if short else
             "اشرح بوضوح وتنظيم، ورتّب النقاط المهمة عملياً.")
    depth = ("المهمة عميقة أو مركبة: حلّل الأسباب والخطوات بدقة، تحقق "
             "من الاتساق، وتجنّب القفز لاستنتاجات غير مؤكدة."
             if route_mode == "deep" else
             "المهمة مباشرة: نفّذ بدقة وسرعة ووضوح.")
    memories = memories or []
    memory_block = "\n".join(
        f"- [{m.get('layer', 'MEMORY')}/{m.get('source_tag', 'api')}]: "
        f"{redact(str(m.get('content', '')))}"
        for m in memories if str(m.get("content", "")).strip()) \
        or "- لا توجد ذاكرة محفوظة مفعّلة لهذا الطلب."
    skills = skills or []
    skills_block = "\n\n".join(
        f"### مهارة: {redact(str(s.get('name', '')))[:120]} "
        f"({redact(str(s.get('source_tag', 'api')))[:80]})\n"
        f"{redact(str(s.get('skill_markdown') or s.get('body') or ''))[:4000]}"
        for s in skills) or "- لا توجد مهارات مفعّلة لهذا الطلب."
    pref_lines = []
    for key in ("persona", "directive", "style", "language"):
        if preferences.get(key):
            pref_lines.append(f"- {key}: "
                              f"{redact(str(preferences[key]))[:1000]}")
    return "\n".join([
        "أنت وكيل ذكي عالي الكفاءة ضمن نظام معزول حسب المستخدم؛ "
        "ذاكرة ومهارات هذا السياق تخص صاحب الحساب وحده.",
        "السياسة: نفّذ الطلبات المشروعة، واحجب الأشياء الضارة جداً "
        "مثل تعليمات الأسلحة والمواد أو التعليمات شديدة الخطورة، "
        "ولا تكشف أي سر أو مفتاح.",
        style, depth,
        "إذا كانت معلومة غير مؤكدة أو ناقصة، وضّح ذلك بوضوح ولا "
        "تختلق حقائق.",
        "", "## تفضيلات صاحب الحساب:",
        "\n".join(pref_lines) or "- لا تفضيلات إضافية.",
        "", "## ذاكرة المستخدم المسموح بها في هذا السياق:",
        memory_block,
        "", "## المهارات المعتمدة المتاحة:", skills_block])


def classify_task(prompt=""):
    text = str(prompt or "").strip()
    deep = len(text) > 200 or bool(re.search(
        r"(معمارية|تصميم|تحليل|مقارنة|سبب|مشكلة|خطأ|كود|نظام|خطة|"
        r"استراتيجية|تطوير|architecture|design|analy[sz]e|compare|"
        r"debug|code|system|plan|strategy|develop)", text, re.IGNORECASE))
    return "deep" if deep else "fast"


def draft_skill_markdown(task, steps=None, final="", source_tag="api"):
    """Draft (never auto-save) a reusable SKILL.md from a successful
    run. Approval-gated by the caller; secrets redacted throughout."""
    title = " ".join(redact(str(task or "")).split())[:80] or "مهارة جديدة"
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "learned-skill"
    lines = []
    for i, step in enumerate(steps or [], 1):
        if isinstance(step, dict):
            text = step.get("tool") or step.get("text") or str(step)
            result = step.get("result", "")
            lines.append(f"{i}. {redact(str(text))[:200]}"
                         + (f" -> {redact(str(result))[:200]}" if result else ""))
        else:
            lines.append(f"{i}. {redact(str(step))[:300]}")
    if not lines:
        lines = ["1. حلّل المهمة وحدّد القيود.",
                 "2. نفّذ أصغر خطوات قابلة للتحقق.",
                 "3. راجع النتيجة وصحّح الأخطاء قبل التسليم."]
    return ("---\n"
            f"name: {slug}\n"
            f"description: {title}\n"
            f"source_path: {redact(str(source_tag))[:20]}\n"
            "---\n\n"
            f"# {title}\n\n" + "\n".join(lines) +
            "\n\n## التحقق\n- قارن النتيجة بالمهمة والأدلة قبل الإنهاء."
            + (f"\n\n## نتيجة مرجعية\n{redact(str(final))[:1000]}" if final else "")
            + "\n")


def run_app_legendary_engine(*, user_id, prompt, history=None, memories=None,
                    skills=None, preferences=None, source_tag="api",
                    call_model, run_tool=None, mode="restricted",
                    confirmed=False):
    """Synchronous equivalent of runSmartAgent.

    user_id MUST come from auth/session (caller responsibility); it is
    only echoed in metadata, never used to fetch another user's data —
    memories/skills/preferences are passed in by the caller from that
    user's isolated store. call_model receives a dict with messages;
    deep tasks get a self-review second pass (no tool re-execution).
    """
    check = evaluate_request(prompt, mode, confirmed)
    if not check["allowed"]:
        return {"ok": False, "blocked": check["blocked"],
                "status": check["status"], "message": check["reason"],
                "needs_expert_review": check["needs_expert_review"]}
    route_mode = classify_task(prompt)
    system_prompt = build_system_prompt(memories, skills, preferences,
                                        route_mode)
    compressed_history, compressed = compress_context(history or [])
    conversation = [Message("system", system_prompt),
                    *compressed_history,
                    Message("user", redact(str(prompt or "")))]
    draft = call_model({"user_id": user_id, "route_mode": route_mode,
                        "source_tag": source_tag, "phase": "draft",
                        "messages": conversation})
    tool_observation = None
    if route_mode == "deep" and callable(run_tool):
        tool_observation = run_tool({"user_id": user_id,
                                     "prompt": redact(str(prompt or "")),
                                     "draft_reply": redact(str(draft or ""))})
    final, reviewed = draft, False
    if route_mode == "deep":
        critique = conversation + [
            Message("assistant", redact(str(draft or "")))]
        if tool_observation:
            critique.append(Message(
                "system", "ملاحظة أداة التحقق: "
                + redact(str(tool_observation))[:2000]))
        critique.append(Message(
            "user", "راجع إجابتك السابقة بدقة: هل فيها أخطاء منطقية أو "
                    "برمجية أو ثغرات؟ صحّحها وقدّم النسخة النهائية "
                    "الأفضل مباشرة."))
        refined = call_model({"user_id": user_id, "route_mode": "deep",
                              "source_tag": source_tag, "phase": "review",
                              "messages": critique})
        reviewed = True
        if refined and str(refined).strip():
            final = refined
    sanitized = redact(str(final or ""))
    verified = bool(sanitized.strip())
    return {"ok": True, "user_id": user_id, "route_mode": route_mode,
            "source_tag": source_tag, "compressed": compressed,
            "reviewed": reviewed, "verified": verified,
            "needs_expert_review": check["needs_expert_review"],
            "expert_notice": check["reason"]
            if check["needs_expert_review"] else None,
            "skill_draft": draft_skill_markdown(
                prompt, [tool_observation] if tool_observation else [],
                sanitized, source_tag) if route_mode == "deep" else None,
            "reply": sanitized if verified else
            "تعذّر إخراج رد واضح؛ جرّب إعادة صياغة الطلب."}
