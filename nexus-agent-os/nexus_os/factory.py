"""Factory pipeline (Python mirror of factoryPipeline.js).

Four-stage build prompt over the caller's model. Policy gate first,
secrets redacted, learned rules/capabilities only from the owner's
own store (caller passes them), history roles whitelisted, nothing
auto-saved to skills/memory.
"""
from . import app_engine as legendary
from .providers import Message
from .security import redact
from .metrics import with_retry, with_self_correction, record_metric

TRIGGERS = ("معجزة", "مصنع", "تصنيع", "ابني نظام", "ابني مشروع",
            "بناء كامل", "خط إنتاج", "factory", "pipeline", "build full")
STAGES = ["blueprint", "fabrication", "qa_check", "self_upgrade"]


def should_use_factory_mode(prompt="", requested_mode=""):
    if requested_mode in ("factory", "miracle"):
        return True
    text = str(prompt or "").lower()
    return any(t in text for t in TRIGGERS)


def factory_system_prompt(learned_rules=None, capabilities=None):
    rules = "\n".join(
        f"- {redact(str(r.get('learned_rule') or r.get('content') or r))[:500]}"
        for r in (learned_rules or [])[:4])
    caps = "\n".join(
        f"- {redact(str(c.get('capability_name') or c.get('name') or ''))[:120]}: "
        f"{redact(str(c.get('description') or ''))[:300]}"
        for c in (capabilities or [])[:4])
    parts = [
        "أنت محرك إنتاج ذاتي متكامل (Autonomous Factory Engine) يعمل ضمن نظام معزول بالكامل للمستخدم.",
        "التزم بالصرامة في حجب الأسرار وعدم تقديم أي محتوى ضار جداً أو محظور.",
        "قسّم أي مهمة كبيرة إلى 4 مراحل واضحة ومباشرة:",
        "1. مخطط التصنيع (Blueprint): الأهداف، المكونات، والمدخلات/المخرجات.",
        "2. التنفيذ والبناء (Fabrication): الحل العملي أو الكود أو الخطوات الجاهزة للتطبيق.",
        "3. فحص الجودة (QA Check): مراجعة الثغرات، الحالات الحدية، وضمان العزل والأمان.",
        "4. الترقية الذاتية (Self-Upgrade): كيف يصبح هذا النمط قدرة قابلة لإعادة الاستخدام مستقبلاً.",
    ]
    if rules:
        parts.append(f"\nقواعد متعلمة من تفاعل المستخدم:\n{rules}")
    if caps:
        parts.append(f"\nقدرات متاحة في سجل المستخدم:\n{caps}")
    return "\n".join(parts)


def run_factory_pipeline(*, user_id, prompt, history=None,
                         learned_rules=None, capabilities=None,
                         preferences=None, mode="restricted",
                         confirmed=False, call_model):
    safe_prompt = redact(str(prompt or "").strip())[:8000]
    if not safe_prompt:
        return {"ok": False, "blocked": False, "status": 400,
                "mode": "factory", "error": "prompt required"}
    check = legendary.evaluate_request(safe_prompt, mode, confirmed)
    if not check["allowed"]:
        return {"ok": False, "blocked": check["blocked"],
                "status": check["status"], "mode": "factory",
                "needs_expert_review": check["needs_expert_review"],
                "error": check["reason"]}
    messages = [Message("system", factory_system_prompt(
        learned_rules, capabilities))]
    for m in (history or [])[-6:]:
        role = m.get("role") if isinstance(m, dict) else getattr(m, "role", "")
        content = m.get("content") if isinstance(m, dict) \
            else getattr(m, "content", "")
        if str(content or "").strip():
            messages.append(Message(
                "assistant" if role == "assistant" else "user",
                redact(str(content))[:4000]))
    suffix = "\n(اجعل كل مرحلة مركزة ومختصرة بوضوح)" \
        if (preferences or {}).get("shortStyle") else ""
    messages.append(Message("user", safe_prompt + suffix))
    # LLM repair through the same call_model (caller's own key in
    # the JS stack / owner's configured provider here); bounded.
    def _run(round_no, feedback):
        msgs = messages + ([Message(
            "user", f"الرد السابق غير صالح ({feedback}). "
                    "أعد الإنتاج كاملاً بمراحل المصنع الأربع.")]
            if feedback else [])
        return with_retry(
            lambda attempt: call_model(
                {"user_id": user_id, "messages": msgs,
                 "route_mode": "deep", "pipeline_mode": "factory",
                 "repair_round": round_no}),
            name="factory_model", max_attempts=3)["result"]

    def _verify(reply, round_no):
        text = str(reply or "").strip()
        bad = not text or text.lower().startswith(("error:", "خطأ:")) \
            or len(text) < 20
        return {"ok": not bad,
                "feedback": "رد فارغ أو قصير جداً" if bad else ""}

    correction = with_self_correction(
        _run, _verify, name="factory_repair", max_rounds=2)
    raw = correction["result"]
    outcome = {"attempts": correction["rounds"],
               "healed": correction["corrected"]}
    record_metric("factory_pipeline", bool(str(raw or "").strip()))
    reply = redact(str(raw or "").strip())[:30000]
    return {"ok": bool(reply), "blocked": False, "mode": "factory",
            "stages": list(STAGES),
            "reply": reply or "تعذّر إخراج رد واضح؛ جرّب إعادة صياغة الطلب.",
            "attempts": outcome["attempts"],
            "healed": outcome["healed"]}
