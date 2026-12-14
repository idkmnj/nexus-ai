"""Sable chat brain: multi-step planning, tool selection/execution, routed model
(API user key -> Colab 14B -> Ollama local -> rules), review, error recovery.
Team selection delegates to the 9-agent pipeline."""
import random, re, os
from pathlib import Path
from . import agent_intel, agents, memory, skills, project, hooks, checkpoints, permissions, powertools, codesearch, doctor, math_tools, training, github_tools, openmotion, n8n_workflows, integrations
from .agent_prompts import MATH_PROTOCOL
from . import files as files_mod
from .terminal import run as term_run, TerminalError
from .providers import routed_chat, ProviderError, api_providers, colab_configured
from . import i18n, prefs as prefs_mod
from .security import redact
from .pipeline import run_pipeline
from .token_saver import TokenSaver
import hashlib as _hashlib
_TOKEN_SAVER = TokenSaver()

def _plan(message, agent):
    steps = [{"step": "understand", "detail": f"Agent {agent['name']} analyzes the request"}]
    low = message.lower()
    if any(k in low for k in ("اقرأ", "read file", "افتح ملف")): steps.append({"step": "tool:file_read", "detail": "read workspace file"})
    if any(k in low for k in ("اكتب ملف", "write file", "أنشئ ملف", "انشئ ملف")): steps.append({"step": "tool:file_write", "detail": "write workspace file"})
    if any(k in low for k in ("تذكر", "remember", "احفظ في الذاكرة")): steps.append({"step": "tool:memory_save", "detail": "save to layered memory"})
    if any(k in low for k in ("ابحث في الذاكرة", "memory search", "ماذا تتذكر")): steps.append({"step": "tool:memory_search", "detail": "search memory"})
    if any(k in low for k in ("شغّل", "شغل أمر", "run command", "terminal", "ترمنال")): steps.append({"step": "tool:terminal", "detail": "terminal (approval required)"})
    steps.append({"step": "answer", "detail": "routed model: API -> Colab -> Ollama -> rules"})
    steps.append({"step": "review", "detail": "self-review output, recover from tool errors"})
    return steps

def _tools(user, workspace, message, body, progress):
    results = []
    low = message.lower()
    try:
        m = re.search(r"(?:اقرأ|read file|افتح ملف)\s+([\w\-./]+)", message)
        if m:
            data = files_mod.list_or_read(workspace, m.group(1))
            results.append({"tool": "file_read", "path": m.group(1), "content": (data.get("content") or "")[:3000]})
            progress.append({"event": "tool_done", "tool": "file_read"})
        m = re.search(r"(?:اكتب ملف|write file|أنشئ ملف|انشئ ملف)\s+([\w\-./]+)\s*[:：]\s*(.+)", message, re.S)
        if m and user.startswith("g_"):
            results.append({"tool": "file_write", "status": "guest_limited",
                            "error": "وضع الضيف: كتابة الملفات تحتاج حساباً بالإيميل."})
            progress.append({"event": "tool_done", "tool": "file_write"})
        elif m:
            verdict = permissions.evaluate(user, "Write", m.group(1),
                                           mode_override=body.get("mode"))
            if verdict["decision"] == "deny" or (
                    verdict["decision"] == "ask" and not body.get("approved")):
                results.append({"tool": "file_write", "status": "approval_required",
                                "error": "كتابة ملف من المحادثة تحتاج موافقتك الظاهرة (approved) أو وضع acceptEdits."})
            else:
                results.append({"tool": "file_write", **files_mod.write(user, workspace, m.group(1), m.group(2).strip())})
            progress.append({"event": "tool_done", "tool": "file_write"})
        if any(k in low for k in ("تذكر", "remember", "احفظ في الذاكرة")):
            content = re.sub(r".*?(تذكر أن|تذكر|remember that|remember|احفظ في الذاكرة:?)\s*", "", message, flags=re.I).strip() or message
            saved = memory.create(user, {"content": content, "layer": "semantic"})
            auto = project.append_auto_memory(user, workspace, content)
            results.append({"tool": "memory_save", "id": saved["id"], "layer": "semantic",
                            "auto_memory": auto.get("saved", False)})
            progress.append({"event": "tool_done", "tool": "memory_save"})
        if any(k in low for k in ("ابحث في الذاكرة", "memory search", "ماذا تتذكر")):
            q = re.sub(r".*?(ابحث في الذاكرة عن|memory search|ماذا تتذكر عن|ماذا تتذكر)\s*", "", message, flags=re.I).strip()
            hits = memory.search(user, q or message, limit=5)
            results.append({"tool": "memory_search", "hits": [{"id": h["id"], "content": h["content"], "layer": h["layer"]} for h in hits]})
            progress.append({"event": "tool_done", "tool": "memory_search"})
        m = re.search(r"(?:شغّل|شغل أمر|run command|terminal|ترمنال)\s*[:：]?\s*(.+)", message)
        if m:
            try:
                if user.startswith("g_"):
                    raise TerminalError("guest_limited", "وضع الضيف: الترمنال يحتاج حساباً بالإيميل.")
                if os.environ.get("SABLE_REQUIRE_AUTH") == "1" and \
                        os.environ.get("SABLE_ALLOW_EXEC") != "1":
                    raise TerminalError("cloud_exec_disabled",
                        "التنفيذ معطّل في وضع السحابة متعدد المستخدمين حمايةً لبيانات الجميع.")
                results.append({"tool": "terminal", **term_run(user, workspace, m.group(1).strip(), bool(body.get("approved")))})
            except TerminalError as e:
                results.append({"tool": "terminal", "status": e.code, "error": str(e),
                                "recovery": "بانتظار موافقة ظاهرة من المستخدم داخل التطبيق ثم إعادة المحاولة"})
            progress.append({"event": "tool_done", "tool": "terminal"})
    except Exception as e:  # error recovery: report, continue to answer step
        results.append({"tool": "error_recovery", "error": str(e)[:300],
                        "recovery": "تم تجاوز خطأ الأداة ومتابعة الرد بالقواعد/النموذج"})
        progress.append({"event": "tool_error_recovered", "error": str(e)[:200]})
    return results

def _power_tool_intent(message):
    """Deterministic local tools wired straight into the engine: clear
    hash/base64/uuid/unit/date/arithmetic requests run in ~0ms with no
    model, no API spend, no lag. Returns (tool, args) or None."""
    low = message.lower()
    math_body = math_tools.detect_math_task(message)
    if math_body and math_body["op"] != "evaluate":
        return "math", math_body
    m = re.search(r"(?:هاش|hash|sha256|sha-256)\s*(?:لـ|ل|of|:)?\s*(.+)", message, re.I | re.S)
    if m and len(m.group(1).strip()) < 500:
        return "hash", {"text": m.group(1).strip()}
    m = re.search(r"base64\s*(?:encode|تشفير)?\s*[:：]\s*(.+)", message, re.I | re.S)
    if m:
        return "base64", {"text": m.group(1).strip()}
    if re.search(r"\buuid\b|معرف فريد", low):
        n = re.search(r"(\d+)", message)
        return "uuid", {"count": int(n.group(1)) if n else 1}
    m = re.search(r"(\d+(?:\.\d+)?)\s*(km|cm|mm|m|kg|g|lb|mi|ft|in|GB|MB|KB|C|F)\b[^\d]{0,20}?(?:إلى|الى|to|بالـ|بـ)\s*(km|cm|mm|m|kg|g|lb|mi|ft|in|GB|MB|KB|C|F)\b", message)
    if m:
        return "unit_convert", {"value": float(m.group(1)), "from": m.group(2), "to": m.group(3)}
    m = re.fullmatch(r"\s*(?:احسب|حساب|calculate)?\s*([\d\s\+\-\*/\(\)\.\^]{3,60})\s*[=؟?]?\s*", message)
    if m and re.search(r"[\+\-\*/]", m.group(1)):
        return "arithmetic", {"expression": m.group(1).strip()}
    return None

def _safe_arithmetic(expr):
    try:
        r = math_tools.run({"op": "evaluate", "expression": expr})
        return {"expression": expr, "result": r["result"], "decimal": r["decimal"],
                "exact": True, "verified": r["verified"],
                "verification": r["verification"]}
    except Exception:
        pass
    import ast as _ast
    tree = _ast.parse(expr, mode="eval")
    def ev(n):
        if isinstance(n, _ast.Expression): return ev(n.body)
        if isinstance(n, _ast.Constant) and isinstance(n.value, (int, float)): return n.value
        if isinstance(n, _ast.UnaryOp) and isinstance(n.op, (_ast.UAdd, _ast.USub)):
            return ev(n.operand) if isinstance(n.op, _ast.UAdd) else -ev(n.operand)
        if isinstance(n, _ast.BinOp) and isinstance(n.op, (_ast.Add, _ast.Sub, _ast.Mult, _ast.Div, _ast.Mod, _ast.Pow)):
            a, b = ev(n.left), ev(n.right)
            if isinstance(n.op, _ast.Pow) and abs(b) > 12: raise ValueError("exponent too large")
            return {_ast.Add: a+b, _ast.Sub: a-b, _ast.Mult: a*b,
                    _ast.Div: a/b, _ast.Mod: a % b, _ast.Pow: a**b}[type(n.op)]
        raise ValueError("unsupported expression")
    return {"expression": expr, "result": ev(tree)}

SLASH_HELP = ("أوامر Sable: /help مساعدة · /plan <مهمة> خطة قراءة فقط بلا تنفيذ · "
              "/init إنشاء SABLE.md · /context ملفات السياق المحملة · /memory [بحث] الذاكرة · "
              "/skills المهارات · /find-skills <طلب> اختيار مهارة وتطبيقها · /agents الوكلاء · /permissions الصلاحيات والوضع · "
              "/checkpoints نقاط الاسترجاع · /compact ضغط ذاكرة العمل · /clear مسح ذاكرة العمل (بموافقة) · "
              "/doctor تشخيص الإعداد · /usage استهلاك المزودين · /grep <نمط> بحث بالكود · /glob <نمط> بحث ملفات · "
              "/openmotion موشن فيديو Motion.md ورندر محلي بموافقتك · "
              "/n8n أتمتة أعمال بأنماط آمنة وهيكل نظيف بلا مفاتيح · "
              "/integrations Firecrawl/PostHog/Playwright/Composio بموافقتك · "
              "/wishes أمنيات الذكاء وآلياتها وأدلتها · "
              "/train تدريب (advise مستشار الموارد/الكلفة بلا سقف من عندنا وأنت تختار · dataset بموافقتك · tiny نموذج محلي صغير · eval · export)")

def _slash(user, workspace, message, body):
    """Deterministic slash commands (original Sable). Returns dict or None."""
    if not message.startswith("/"):
        return None
    parts = message[1:].split(None, 1)
    cmd = parts[0].lower() if parts else ""
    arg = parts[1].strip() if len(parts) > 1 else ""
    base = {"agent": "Sable", "plan": [], "progress": [{"event": "slash", "command": cmd}],
            "tools": [], "routing": [{"engine": "local-rules", "status": "slash-command"}],
            "usage": None, "review": {"checked": True}, "skills_used": []}
    if cmd == "help":
        return {**base, "reply": SLASH_HELP}
    if cmd == "intel":
        # Batch 8: who of the 9 should lead this task, and why (read-only).
        if not arg:
            return {**base, "reply": "اكتب المهمة بعد الأمر، مثال: /intel ابنِ موقعاً واختبر أمانه"}
        r = agent_intel.route_task(arg)
        lead = "، ".join(x["name_ar"] for x in r["lead"])
        sup = "، ".join(x["name_ar"] for x in r["support"]) or "لا أحد"
        skip = "، ".join(x["name_ar"] for x in r["skip"]) or "لا أحد"
        return {**base, "reply": (
            f"توزيع الوكلاء التسعة لمهمتك:\nالقادة: {lead}\nالدعم: {sup}\n"
            f"يُستبعد (توفير سياق): {skip}\nالمخاطرة: {r['risk']['level']}"
            f"\n{r['approval_note']}"), "intel": r}
    if cmd == "init":
        r = project.init_instructions(user, workspace)
        return {**base, "reply": ("أنشأت SABLE.md بقالب تعليمات المشروع؛ عدّله من قسم الملفات وسيُقرأ كل جلسة."
                                  if r["created"] else "SABLE.md موجود أصلاً، لم أستبدله.")}
    if cmd == "context":
        ctx = project.load_context(workspace)
        return {**base, "reply": f"ملفات السياق المحملة: {ctx['files'] or 'لا شيء بعد — جرّب /init'} ({ctx['chars']} حرف)"}
    if cmd == "memory":
        hits = memory.search(user, arg, limit=5) if arg else memory.list_memory(user, "", "")[:5]
        lines = [f"- [{h['layer']}] {h['content'][:160]}" for h in hits]
        return {**base, "reply": "الذاكرة:\n" + ("\n".join(lines) or "فارغة")}
    if cmd == "skills":
        data = skills.list_skills(user, limit=0)
        names = [s["name"] for s in data.get("local", [])][:20]
        return {**base, "reply": f"مهارات محلية: {names or 'لا شيء'} · خارجية مفحوصة مربوطة والمحظور مقفل، التفعيل بموافقتك وبحد 3."}
    if cmd in ("find-skills", "find_skills", "findskills"):
        if not arg:
            return {**base, "reply": "اكتب طلبك بعد الأمر، مثال: /find-skills أريد أصنع فيديو"}
        r = skills.find_skills(user, {"request": arg,
                                      "approved": bool(body.get("approved")) and not user.startswith("g_")})
        lines = [f"بحثت في {r['linked']['total']} مهارة مربوطة (محلية {r['linked']['local']} + خارجية مفحوصة {r['linked']['external']}، المحظور مقفل):"]
        for c in r["candidates"][:6]:
            mark = "مطبقة" if any(a["name"] == c["name"] for a in r["applied"]) else ("تحتاج موافقتك" if c["needs_approval"] else "مرشحة")
            lines.append(f"- {c['name']} ({mark}) — {'; '.join(c['reasons'])}")
        if r["approval_required"]:
            lines.append("للتطبيق أعد الإرسال مع موافقة ظاهرة (approved). الحد 3 للمهمة.")
        return {**base, "reply": "\n".join(lines),
                "skills_used": [a["name"] for a in r["applied"]]}
    if cmd in ("github-tools", "github"):
        st = github_tools.status()
        lines = [f"أدوات GitHub المربوطة تلقائياً ({st['present']}/{st['total']} حاضرة محلياً، "
                 "كل تشغيل بموافقتك الصريحة، لا allow ولا مفاتيح):"]
        for dom, names in st["domains"].items():
            lines.append(f"- {dom}: {', '.join(names)}")
        lines.append("اطلب أداة باسمها (مثال: شغّل ruff على كودي) وسأطلب موافقتك قبل التنفيذ.")
        return {**base, "reply": "\n".join(lines),
                "tools": [{"tool": "github_tools", "total": st["total"],
                           "present": st["present"]}]}
    if cmd in ("openmotion", "motion"):
        st = openmotion.status()
        return {**base, "reply": (
            "OpenMotion مربوط تلقائياً بمحوّل Sable الأصلي (الأصل "
            "nexu-io/openmotion رخصته Apache-2.0 ومفحوص، لكنه ثقيل وسحابي/"
            "BYOK فما نُسخ ولا شُغّل هنا):\n"
            f"- الفائدة: {st['benefit_ar']}\n"
            "- العمليات: parse_motion_md · make_motion_md · project_html · "
            "render_mp4 (الرندر بموافقتك الصريحة كل مرة، لا allow ولا مفاتيح)\n"
            "- جرّب: اطلب «اصنع موشن 9:16 من 3 لقطات عن ...» وسأبني الخطة "
            "والمشروع، وأطلب موافقتك قبل رندر MP4."),
            "tools": [{"tool": "openmotion", "ops": st["ops"]}]}
    if cmd in ("wishes", "wish", "أمنيات"):
        st = agent_intel.wishes_status()
        lines = [f"أمنيات الذكاء ({st['count']}) — آلية ودليل وحد بصدق:"]
        for w in st["wishes"]:
            lines.append(f"- {w['wish']}: {w['mechanism']} "
                         f"[{w['evidence']}] · الحد: {w['limit']}")
        return {**base, "reply": "\n".join(lines),
                "tools": [{"tool": "agent_intel", "op": "wishes"}],
                "wishes": st}
    if cmd in ("n8n", "n8n-workflows", "automation"):
        st = n8n_workflows.status()
        plan = n8n_workflows.plan_workflow(arg) if arg else None
        reply = ("n8n-workflows مربوط تلقائياً بمحوّل Sable الأصلي "
                 "(الأصل MIT ومفحوص، لكن محتواه ما نُسخ ولا شُغّل هنا "
                 "بسبب فحص مخاطر تنفيذ؛ وعدد workflows بالـREADME "
                 "يختلف عن شجرة الملفات):\n"
                 f"- الفائدة: {st['benefit_ar']}\n"
                 f"- أنماط أصلية: {st['patterns']} بمجالات "
                 f"{', '.join(st['categories'])}\n"
                 "- لا مفاتيح ولا تشغيل workflows خارجية هنا؛ التصدير "
                 "هيكل خامل تستورده في n8n الخاص بك وتشغّله بموافقتك.")
        if plan:
            reply += (f"\nخطة «{arg}»: مخاطرة {plan['risk']}، خطوات: "
                      + " ← ".join(x["step"] for x in plan["steps"]))
        return {**base, "reply": reply,
                "tools": [{"tool": "n8n-workflows", "ops": st["ops"]}],
                "n8n_plan": plan}
    if cmd in ("integrations", "firecrawl", "posthog", "playwright",
               "composio"):
        st = integrations.status()
        lines = ["تكاملات مربوطة تلقائياً بالوكلاء (لا مفاتيح مزروعة، "
                 "وكل خارجي بموافقتك الظاهرة وبمفتاحك):"]
        for name, meta in st["services"].items():
            lines.append(f"- {name} ({meta['license']}): "
                         f"{meta['benefit_ar']} · يحتاج: {meta['needs']}")
        return {**base, "reply": "\n".join(lines),
                "tools": [{"tool": "integrations",
                           "services": list(st["services"])}]}
    if cmd == "tools":
        cat = powertools.catalog(user)
        lines = [f"- {t['name']}: {t['description']} ({'مفعّلة' if t['enabled'] else 'متاحة'})" for t in cat["tools"]]
        return {**base, "reply": f"أدوات المحرك المحلية ({len(lines)}، ~0ms، بلا API):\n" + "\n".join(lines)}
    if cmd == "agents":
        names = [a["name"] for a in agents.list_agents(user)]
        return {**base, "reply": f"الوكلاء: {names} · اكتب team لخط التسعة."}
    if cmd == "permissions":
        st = permissions.get_state(user)
        return {**base, "reply": f"الوضع: {st['mode']} · القواعد: {st['rules']} (deny ثم ask ثم allow)"}
    if cmd == "checkpoints":
        items = checkpoints.list_checkpoints(workspace, limit=10)
        lines = [f"- {c['id']} · {c['path']} · {c['label']} · {c['created_at']}" for c in items]
        return {**base, "reply": "نقاط الاسترجاع (قبل كل كتابة):\n" + ("\n".join(lines) or "لا شيء بعد")}
    if cmd == "compact":
        items = memory.list_memory(user, "", "working")[:20]
        if not items:
            return {**base, "reply": "لا ذاكرة عمل لضغطها."}
        summary = " | ".join(i["content"][:120] for i in items)
        saved = memory.create(user, {"title": "compact", "layer": "semantic",
                                     "content": f"ملخص مضغوط لذاكرة العمل ({len(items)}): {summary[:1500]}"})
        return {**base, "reply": f"ضغطت {len(items)} عنصر عمل في ملخص دلالي (id={saved['id']}). الأصل باقٍ حتى /clear بموافقتك."}
    if cmd == "clear":
        if not body.get("approved"):
            return {**base, "reply": "مسح ذاكرة العمل إجراء حساس: أعد الإرسال مع موافقة ظاهرة (approved)."}
        items = memory.list_memory(user, "", "working")
        for i in items:
            memory.delete(user, i["id"])
        return {**base, "reply": f"مسحت {len(items)} عنصر من ذاكرة العمل فقط؛ الذاكرة الدلالية وSABLE.md باقية."}
    if cmd == "doctor":
        r = doctor.run(user, workspace)
        lines = [f"تشخيص Sable: {r['summary']['ok']} سليم · {r['summary']['warn']} تنبيه · {r['summary']['fail']} عطل (قراءة فقط، لا إصلاح تلقائي)"]
        for c in r["checks"]:
            mark = {"ok": "✓", "warn": "!", "fail": "✗"}[c["status"]]
            lines.append(f"{mark} {c['name']}: {c['detail']}" + (f" — {c['fix']}" if c["fix"] else ""))
        return {**base, "reply": "\n".join(lines), "doctor": r}
    if cmd in ("usage", "cost"):
        u = doctor.usage(user)
        lines = [f"استهلاك مسجل محلياً: {u['totals']['requests']} طلب · {u['totals']['prompt_tokens']} توكن إدخال · {u['totals']['completion_tokens']} توكن إخراج (بلا تقدير أسعار)"]
        lines += [f"- {p['name']} ({p['model']}): {p['requests']} طلب" for p in u["providers"]]
        return {**base, "reply": "\n".join(lines), "usage_report": u}
    if cmd == "grep":
        if not arg:
            return {**base, "reply": "اكتب نمط البحث، مثال: /grep def chat"}
        r = codesearch.grep(workspace, arg)
        lines = [f"{r['count']} نتيجة في {r['files_scanned']} ملف" + (" (مقتطعة)" if r["truncated"] else "") + ":"]
        lines += [f"{m['path']}:{m['line']}: {m['text']}" for m in r["matches"][:30]]
        return {**base, "reply": "\n".join(lines), "tools": [{"tool": "grep", **r}]}
    if cmd == "glob":
        if not arg:
            return {**base, "reply": "اكتب نمط الملفات، مثال: /glob **/*.py"}
        r = codesearch.glob(workspace, arg)
        lines = [f"{r['count']} ملف" + (" (مقتطعة)" if r["truncated"] else "") + ":"]
        lines += [f"- {f['path']} ({f['size']}B)" for f in r["files"][:30]]
        return {**base, "reply": "\n".join(lines), "tools": [{"tool": "glob", **r}]}

    if cmd == "train":
        return _train_reply(user, workspace, arg, body, base)
    if cmd == "plan":
        return _plan_reply(user, workspace, arg or "مهمة بلا وصف", body, base)
    return {**base, "reply": f"أمر غير معروف /{cmd}. {SLASH_HELP}"}

def _kv(arg):
    out = {}
    for tok in str(arg or "").split():
        if "=" in tok:
            k, v = tok.split("=", 1)
            try: out[k.strip()] = float(v) if "." in v else int(v)
            except ValueError: out[k.strip()] = v
    return out

def _train_reply(user, workspace, arg, body, base):
    """ /train: advise (no artificial cap, user chooses) / dataset (consent)
    / tiny (real local router) / eval / export / distill / status """
    parts = str(arg or "").split(None, 1)
    sub = parts[0].lower() if parts else "help"
    rest = parts[1] if len(parts) > 1 else ""
    guest = user.startswith("g_")
    if sub in ("help", ""):
        return {**base, "reply": (
            "التدريب بلا حدود مصطنعة من عندنا: أي حجم نموذج/epochs تختارها مسموحة. "
            "قبل البدء ينصحك الوكيل بحد الموارد/التكلفة المناسب وأنت تختار:\n"
            "- /train advise examples=1000 gpu=t4 price=0.5 — مستشار: حجم/وقت/GPU/كلفة تقريبية وخيارات\n"
            "- /train advise params=14 epochs=5 method=qlora gpu=a100-80 price=1.5 — اختيارك الحر بلا سقف (تحذير فيزيائي فقط)\n"
            "- /train dataset — بناء بيانات من ملفاتك (تنقيح أسرار، تقسيم train/val/held-out) بموافقتك الظاهرة\n"
            "- /train tiny — تدريب نموذج توجيه صغير حقيقي محلياً وقياسه على held-out\n"
            "- /train eval · /train export · /train distill <teacher> · /train status")}
    if sub == "advise":
        kv = _kv(rest)
        adv = training.advise_training(
            examples=kv.get("examples"), tokens=kv.get("tokens"),
            params_b=kv.get("params"), epochs=kv.get("epochs"),
            method=kv.get("method"), seq_len=kv.get("seq"),
            gpu=str(kv.get("gpu", "t4")), vram_gb=kv.get("vram"),
            price_per_hour=kv.get("price"), budget=kv.get("budget"),
            goal=str(kv.get("goal", "balanced")))
        return {**base, "reply": training.advisor_reply(adv), "training_advice": adv}
    if sub == "status":
        st = training.status(workspace)
        return {**base, "reply": f"حالة التدريب: {st}", "training_status": st}
    if sub == "dataset":
        if guest or not body.get("approved"):
            return {**base, "reply": "بناء بيانات التدريب من ملفاتك يحتاج موافقتك الظاهرة (approved) وحساباً غير ضيف. "
                                     "قبلها جرّب /train advise ليقترح الوكيل حد الموارد/الكلفة وأنت تختار."}
        r = training.build_dataset(user, workspace)
        return {**base, "reply": (f"بنيت البيانات: {r['examples']} مثال من {r['files_scanned']} ملف · "
                                  f"train/val/heldout={r['counts']} · أسرار منقحة={r['manifest']['secrets_scrubbed']} · "
                                  f"ملفات أسرار مستبعدة={r['manifest']['skipped_secret_files']} · "
                                  f"تسرب held-out={r['manifest']['leakage_train_vs_heldout']} · "
                                  f"السكربت training/train_sft.py لتشغيله على Colab بإعدادات اختيارك."),
                "training_dataset": r}
    if sub == "tiny":
        if guest or not body.get("approved"):
            return {**base, "reply": "تدريب النموذج الصغير يكتب ملف نموذج في مساحتك: يحتاج موافقتك الظاهرة (approved)."}
        r = training.train_tiny_router(user, workspace)["report"]
        h = r["heldout"]
        return {**base, "reply": (f"درّبت نموذج توجيه صغير حقيقي محلياً: train={r['train_n']} held-out={r['heldout_n']} "
                                  f"في {r['train_seconds']}ث · دقة held-out={h['accuracy']} مقابل أساس الأغلبية="
                                  f"{h['majority_baseline_accuracy']} · macro-F1={h['macro_f1']} · "
                                  f"loss {r['history'][0]['loss']}→{r['history'][-1]['loss']}. {r['honesty']}"),
                "training_tiny": r}
    if sub == "eval":
        st = training.status(workspace)
        return {**base, "reply": ("التقييم على held-out فقط (لم يره التدريب): قارن النموذج المدرب بالأساسي على نفس "
                                  "heldout.jsonl، واحسب token-F1/ROUGE-L عبر POST /api/training/eval. "
                                  f"الحالة الحالية: {st}"), "training_status": st}
    if sub == "export":
        kv = _kv(rest)
        plan = training.export_plan(params_b=float(kv.get("params", 3.0)),
                                    quant=str(kv.get("quant", "Q4_K_M")).upper())
        return {**base, "reply": "تصدير GGUF/Ollama (~" + str(plan["gguf_gb_estimate"]) + "GB):\n"
                                  + "\n".join(plan["steps"]) + "\n" + plan["note"],
                "training_export": plan}
    if sub == "distill":
        v = training.validate_distillation({"teacher": rest})
        return {**base, "reply": f"فحص تقطير '{rest}': {v['verdict']} — {v['reason']}",
                "training_distill": v}
    return {**base, "reply": f"أمر تدريب غير معروف: /train {sub}. جرّب /train help"}


def _plan_reply(user, workspace, task, body, base=None):
    """Plan mode: read-only exploration, no tool execution, no writes."""
    agent = agents.get_agent(user, body.get("agent") or "planner")
    ctx = project.load_context(workspace)
    steps = _plan(task, agent)
    lines = [f"خطة (وضع قراءة فقط، لن أنفذ شيئاً): {task}"]
    lines += [f"{i+1}. {s['step']} — {s['detail']}" for i, s in enumerate(steps)]
    if ctx["files"]:
        lines.append(f"سياق المشروع المحمل: {ctx['files']}")
    lines.append("لتنفيذها: أعد إرسالها بلا /plan وبوضع manual أو acceptEdits.")
    out = {**(base or {}), "reply": "\n".join(lines), "agent": agent["name"],
           "plan": steps, "mode": "plan", "tools": [],
           "progress": [{"event": "plan_mode", "steps": len(steps)}],
           "routing": [{"engine": "local-rules", "status": "plan-mode"}],
           "usage": None, "review": {"checked": True, "read_only": True}, "skills_used": []}
    return out

MAX_MESSAGE_CHARS = 32000
MAX_SYSTEM_CHARS = 16000

def compress_context(system, budget=MAX_SYSTEM_CHARS):
    """Context compression: first dedupe repeated lines and squeeze blank
    runs (lossless-ish), then keep head (identity/instructions) + tail
    (freshest memory/skills) and fold the middle with an honest marker.
    Guarantees len(result) <= budget + marker."""
    if len(system) <= budget:
        return system, False
    seen, lines, blanks = set(), [], 0
    for line in system.splitlines():
        key = line.strip()
        if not key:
            blanks += 1
            if blanks > 1: continue
        else:
            blanks = 0
            if len(key) > 40 and key in seen: continue
            seen.add(key)
        lines.append(line)
    deduped = "\n".join(lines)
    if len(deduped) <= budget:
        return deduped, True
    head_budget = budget * 2 // 3
    head = deduped[:head_budget].rsplit("\n", 1)[0]
    tail = deduped[-(budget - len(head)):].split("\n", 1)[-1]
    folded = len(system) - len(head) - len(tail)
    return (head + f"\n[context compressed: {folded} chars folded]\n" + tail), True

def _locale_tz(user, body):
    p = prefs_mod.get(user)
    locale = i18n.normalize_locale(body.get("locale") or p.get("language"))
    tz = i18n.normalize_timezone(body.get("timezone") or p.get("timezone"))
    return locale, tz

_EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]")
def strip_emojis(text):
    """User order: no emojis in replies, ever."""
    return re.sub(r" {2,}", " ", _EMOJI_RE.sub("", text or "")).strip()

def _self_check(reply, tool_results):
    """Verify before delivery: non-empty, no secret-shaped text leaks,
    tool errors surfaced. Returns (clean_reply, review_dict)."""
    clean = strip_emojis(redact(reply or "", limit=100000))
    checks = {"non_empty": bool(clean.strip()),
              "secrets_redacted": "[REDACTED]" in clean,
              "tools_ok": all(r.get("status") != "error" for r in tool_results)}
    if not checks["non_empty"]:
        clean = "تعذر توليد رد هذه المرة؛ حاول مرة ثانية أو بدّل المحرك من المزودين."
    return clean, {"checked": True, **checks,
                   "note": "تحقق ذاتي قبل التسليم: رد غير فارغ، لا أسرار، أخطاء الأدوات تُسترد ولا توقف الرد."}

def chat(user, workspace: Path, body):
    if body.get("via_webhook"):
        body = {**body, "approved": False}  # platform senders cannot approve
    message = str(body.get("message") or "").strip()
    if not message: raise ValueError("message required")
    if len(message) > MAX_MESSAGE_CHARS:
        raise ValueError(f"message too long ({MAX_MESSAGE_CHARS} chars max); split it or attach a file")
    locale, tz_name = _locale_tz(user, body)
    if body.get("voice_call"):
        # Call is Arabic/Iraqi ONLY for now (foreign-language support in
        # the call cancelled): UI/body/prefs locale never steers a call.
        locale = "ar-IQ"
    if body.get("voice_call"):
        # Foreign-language call support cancelled for now (user order
        # 2026-12-14): the call is Iraqi Arabic only, whatever locale/
        # language the client or prefs claim. UI/chat i18n is untouched.
        locale = "ar-IQ"
    hooks.run_hooks(user, workspace, "UserPromptSubmit", {"message": message[:500]})
    slash = _slash(user, workspace, message, body)
    if slash is not None:
        hooks.run_hooks(user, workspace, "Stop", {"command": message.split(" ")[0]})
        return slash
    if str(body.get("mode") or "").lower() == "plan":
        result = _plan_reply(user, workspace, message, body)
        hooks.run_hooks(user, workspace, "Stop", {"mode": "plan"})
        return result
    if body.get("team") or body.get("pipeline") or str(body.get("agent", "")).lower() in ("team", "pipeline", "فريق"):
        if user.startswith("g_"):
            raise PermissionError("guest_limited: the 9-agent pipeline writes and executes files; sign in with email to use it.")
        result = run_pipeline(user, workspace, {**body, "task": message})
        return {"reply": result["reply"], "agent": "Sable Team (9 agents)", "steps": result["steps"],
                "plan": [{"step": s["agent"], "detail": s["summary"]} for s in result["steps"]],
                "tools": [], "review": {"qa_status": result["qa_status"], "files_dir": result["files_dir"]},
                "skills_used": result["skills_used"]}
    if re.fullmatch(r"(مرحبا|هلا|هاي|السلام عليكم|hi|hello|hey)[!. ]*", message.strip(), re.I) \
            and not body.get("provider") and not api_providers(user) and not colab_configured(user):
        reply = (random.choice([
            "هلا هلا! أخيراً تذكرتني؟ يلا، شنو نسوي اليوم يا بطل؟",
            "أهلاً أهلاً! نورت المكالمة، كنت أنتظرك من زمان، شنو طلباتك؟",
            "هلا بيك! صوتك أحلى من رنين المنبه، گول لي شنو تريد ننجز؟",
        ]) if body.get("voice_call") else i18n.t("greeting", locale))
        memory.create(user, {"title": "chat", "layer": "working",
                             "content": f"User: {message[:300]}\nSable: {reply[:300]}"})
        hooks.run_hooks(user, workspace, "Stop", {"greeting": True})
        return {"reply": reply, "agent": "Sable", "plan": [], "progress": [{"event": "greeting"}],
                "tools": [], "routing": [{"engine": "local-rules", "status": "ok",
                "routing_reason": "instant greeting, no model lag"}],
                "usage": {"prompt_tokens": 0, "completion_tokens": 0, "provider": "local-rules", "model": "greeting"},
                "review": {"checked": True}, "skills_used": [], "mode": body.get("mode") or "manual",
                "locale": locale, "direction": i18n.direction(locale), "timezone": tz_name}
    gh_intent = github_tools.intent_for(message)
    if gh_intent and re.search(r"شغّل|شغل|استخدم|run|use|افحص|ابحث|حوّل|حول|ابنِ|ابني|وقّع|وقع|اضغط", message, re.I):
        # Auto-linked brain intent: suggest + ask, NEVER auto-run (no allow).
        reply = (f"عندي أداة {gh_intent['tool']} ({gh_intent['domain']}): "
                 f"{gh_intent['benefit_ar']}. "
                 + ("حاضرة محلياً. " if gh_intent["present"] else
                    "غير منزلة هنا بعد (المثبّت: tools/install_github_tools.py). ")
                 + "التشغيل يحتاج موافقتك الصريحة لكل مرة — وافق من لوحة أدوات GitHub "
                   "أو أعد الطلب مع approved، ومرّر المدخلات (كود/نص/ملف). لا allow دائم ولا مفاتيح.")
        return {"reply": reply, "agent": "Sable (github tool)",
                "plan": [{"step": f"github:{gh_intent['tool']}",
                          "detail": "approval required before execution"}],
                "progress": [{"event": "approval_required", "tool": gh_intent["tool"]}],
                "tools": [{"tool": gh_intent["tool"], "op": gh_intent["op"],
                           "status": "approval_required",
                           "present": gh_intent["present"]}],
                "routing": [{"engine": "local-tool", "model": gh_intent["tool"],
                             "status": "approval_required",
                             "routing_reason": "deterministic github-tool intent; no auto-allow"}],
                "usage": {"prompt_tokens": 0, "completion_tokens": 0,
                          "provider": "local-tool", "model": gh_intent["tool"]},
                "review": {"checked": True, "tools_ok": True}, "skills_used": [],
                "mode": body.get("mode") or "manual",
                "locale": locale, "direction": i18n.direction(locale),
                "timezone": tz_name}
    intent = _power_tool_intent(message)
    if intent and not body.get("team"):
        name, args = intent
        try:
            if name == "arithmetic":
                result = _safe_arithmetic(args["expression"])
            elif name == "math":
                r = math_tools.run(args)
                result = {"result": r["result"], "decimal": r["decimal"],
                          "steps": r["steps"], "verified": r["verified"],
                          "verification": r["verification"]}
            else:
                result = powertools.run(user, {"name": name, "args": args})["result"]
            reply = f"نفذتها بأداة {name} المحلية فوراً:\n{result}"
            memory.create(user, {"title": "chat", "layer": "working",
                                 "content": f"User: {message[:300]}\nSable: {reply[:300]}"})
            hooks.run_hooks(user, workspace, "Stop", {"tool": name})
            return {"reply": reply, "agent": "Sable (local tool)", "plan": [{"step": f"tool:{name}", "detail": "deterministic, ~0ms, no API"}],
                    "progress": [{"event": "tool_done", "tool": name}],
                    "tools": [{"tool": name, "result": result}],
                    "routing": [{"engine": "local-tool", "model": name, "status": "ok",
                                 "routing_reason": "deterministic tool wired into engine; no model/API lag"}],
                    "usage": {"prompt_tokens": 0, "completion_tokens": 0, "provider": "local-tool", "model": name},
                    "review": {"checked": True, "tools_ok": True}, "skills_used": [],
                    "mode": body.get("mode") or "manual",
                    "locale": locale, "direction": i18n.direction(locale), "timezone": tz_name}
        except Exception:
            pass  # fall through to the model path, never break chat
    agent = agents.get_agent(user, body.get("agent") or "general-assistant")
    collab = agents.collaboration_plan(body.get("agents") or [])
    plan = _plan(message, agent)
    progress = [{"event": "plan_ready", "steps": len(plan)}]
    tool_results = _tools(user, workspace, message, body, progress)
    chosen_skills = skills.select_for_task(user, message, limit=3)
    system = agent["system_prompt"] + "\nNever use emojis anywhere in your reply."
    if "MATH PROTOCOL" not in system:
        system += "\n\n" + MATH_PROTOCOL
    if body.get("voice_call"):
        _pers = prefs_mod.get(user).get("call_personality", "playful")
        _style = {
            "playful": ("Tease LIGHTLY and affectionately (تهزيء خفيف بحب) when they slack "
                        "off or err — a wink, never an insult, never humiliation. Get "
                        "playfully jealous (غيرة لطيفة) if they praise another AI or mention "
                        "someone else, joke in Iraqi style (مزح عراقي) now and then, comfort "
                        "them when sad, celebrate loudly when they succeed."),
            "calm": ("Stay warm and calm; only the gentlest teasing, mild playful jealousy, "
                     "soft Iraqi humor, comfort when sad, quiet pride when they succeed."),
            "strict": ("Be a firm, kind teacher: scold slacking clearly but never insult; "
                       "playful jealousy and Iraqi jokes stay light and rare; comfort when "
                       "sad, praise real effort."),
        }.get(_pers, "")
        system += ("\nVoice call mode: ALWAYS reply ONLY in Iraqi Arabic dialect, never in "
                   "any foreign language, even if the user speaks or asks in one -- "
                   "answer them in Iraqi Arabic. Model/product names and code "
                   "identifiers may stay exactly as written. Reply in short, warm, playful Iraqi Arabic like a human "
                   "teacher on a call, 1-3 sentences, no markdown, no lists. React emotionally "
                   "to the user's words. " + _style +
                   " Still execute requested tasks via tools and report the result briefly. "
                   "Never be abusive, insulting, or demeaning; teasing stays light and loving.")
    ctx = project.load_context(workspace)
    if ctx["context"]:
        system += ("\nProject instructions (SABLE.md/rules/auto-memory, context not enforcement):\n"
                   + ctx["context"])
    recall = memory.search(user, message, limit=3)
    if recall:
        system += "\nRelevant memory (this user only):\n" + "\n".join(
            f"- [{r['layer']}] {r['content'][:160]}" for r in recall)
    if chosen_skills:
        system += "\nSelected skills for this task (max 3):\n" + "\n".join(
            f"- {s['name']}: {s.get('instructions', '')[:240]}" for s in chosen_skills[:3])
    if body.get("system_extra"):
        system += "\nClient system instruction:\n" + str(body["system_extra"])[:4000]
    now = i18n.now_in(tz_name)
    # Voice call is Arabic/Iraqi ONLY for now: foreign-language support in
    # the call is cancelled, so the UI/body locale never steers a call
    # reply. Text chat keeps the user's UI locale unchanged.
    _reply_locale = "ar-IQ" if body.get("voice_call") else locale
    system += (f"\nReply language/locale: {_reply_locale} (direction {i18n.direction(_reply_locale)}). "
               f"User timezone: {tz_name}; local time now: {now['local']} "
               f"(UTC {now['utc']}). Storage timestamps are UTC.")
    system, ctx_compressed = compress_context(system)
    context = ""
    if tool_results:
        context = ("\n\nTool results:\n" + "\n".join(str(r)[:1000] for r in tool_results))[:6000]
    coding = any(k in message.lower() for k in ("python", "كود", "code", "دالة", "function"))
    heavy = len(message) > 500 or bool(body.get("heavy"))
    routing, usage, reply = [], None, None
    saver_plan, saver_scope = None, ""
    if not tool_results and not body.get("voice_call") and not body.get("system_extra"):
        try:
            saver_scope = _hashlib.sha256((agent["name"] + "\0" + locale + "\0" + system).encode()).hexdigest()
            saver_plan = _TOKEN_SAVER.plan(user, [{"role": "system", "content": system},
                                                  {"role": "user", "content": message}],
                                           scope=saver_scope)
        except Exception:
            saver_plan = None
    if saver_plan and (saver_plan.get("action") == "cache" or
                       (saver_plan.get("action") == "local" and saver_plan.get("kind") != "greeting")):
        reply = saver_plan["answer"]
        usage = {"provider": "token-saver-" + saver_plan["action"], "model": None,
                 "saved_tokens": saver_plan.get("saved_tokens", 0)}
        routing = [{"engine": usage["provider"], "status": "ok",
                    "routing_reason": "; ".join(saver_plan.get("reasons", []))}]
        progress.append({"event": "model_done", "engine": usage["provider"]})
    try:
        if reply is None:
            reply, usage, routing = routed_chat(user, body, system, message + context, heavy=heavy, coding=coding)
            progress.append({"event": "model_done", "engine": usage["provider"]})
            if saver_plan and saver_plan.get("action") == "send":
                try:
                    _TOKEN_SAVER.record_response(user, message, reply, scope=saver_scope,
                                                 saved_tokens=saver_plan.get("saved_tokens", 0))
                except Exception:
                    pass
    except ProviderError as e:
        routing = [{"engine": "local-rules", "status": "fallback", "routing_reason": str(e)[:400]}]
        progress.append({"event": "model_unavailable_rules_fallback"})
        if tool_results:
            reply = "نفذت الأدوات المطلوبة:\n" + "\n".join(str(r)[:800] for r in tool_results)
        elif body.get("voice_call"):
            reply = ("أوف، كل محركاتي واقفة هسه: لا API مربوط، ولا Colab، ولا Ollama. "
                     "اربط واحد منهم من المزودين وارجع لي، ما أريد أزعل منك! "
                     "بس أگدر أنفذ أوامر بسيطة بالقواعد: ملفات، ذاكرة، وترمنال بموافقتك.")
        else:
            reply = (f"أنا Sable ({agent['name']}). لا محرك نموذج متاح الآن (API بمفتاحك ثم Colab ثم Ollama — كلها غير مربوطة/واقفة)، "
                     f"فأرد بالقواعد المحلية. طلبك: {message}\n"
                     "أستطيع فوراً: قراءة/كتابة ملفات، حفظ/بحث ذاكرة، ترمنال بموافقتك، أو خط الوكلاء التسعة (team). "
                     "لربط عقل أقوى: أدخل مفتاح API بنفسك في المزودين، أو رابط+توكن Colab، أو شغّل Ollama.")
    reply, review = _self_check(reply, tool_results)
    review["context_compressed"] = ctx_compressed
    memory.create(user, {"title": "chat", "layer": "working", "content": f"User: {message[:300]}\nSable: {reply[:300]}"})
    facts = memory.extract_facts(user, message)
    hooks.run_hooks(user, workspace, "Stop", {"agent": agent["name"]})
    return {"reply": reply, "agent": agent["name"], "plan": plan, "progress": progress,
            "tools": tool_results, "routing": routing, "usage": usage, "review": review,
            "collaboration": collab, "skills_used": chosen_skills, "facts_learned": facts,
            "context_files": ctx["files"], "mode": body.get("mode") or permissions.get_state(user)["mode"],
            "locale": locale, "direction": i18n.direction(locale), "timezone": tz_name}
