"""Sable doctor + usage: deterministic, read-only setup diagnostics.

Original Sable implementation closing a documented competitor gap
(Claude Code `/doctor`, Hermes `hermes doctor`): one command that says what
is actually configured/broken instead of guessing. No network probe by
default, no secrets in output (provider names/counts only, never keys),
and no auto-fix: each problem carries a suggested fix that the user
approves through the normal UI. `/usage` aggregates the per-provider token
counters Sable already records; it does not invent prices.
"""
import os
import shutil
import sys
from pathlib import Path

from . import db, hooks, permissions, project


def _check(name, status, detail, fix=""):
    return {"name": name, "status": status, "detail": detail, "fix": fix}


def usage(user):
    """Aggregate recorded provider usage for this user (no pricing claims)."""
    rows = db.query(
        "SELECT name,type,model,usage_prompt_tokens,usage_completion_tokens,"
        "usage_requests,last_error FROM providers WHERE user_id=? ORDER BY id",
        (user,))
    providers = [{"name": r["name"], "type": r["type"], "model": r["model"],
                  "prompt_tokens": r["usage_prompt_tokens"],
                  "completion_tokens": r["usage_completion_tokens"],
                  "requests": r["usage_requests"],
                  "has_last_error": bool(r["last_error"])} for r in rows]
    return {"providers": providers,
            "totals": {
                "prompt_tokens": sum(p["prompt_tokens"] for p in providers),
                "completion_tokens": sum(p["completion_tokens"] for p in providers),
                "requests": sum(p["requests"] for p in providers)},
            "note": "عدّادات مسجلة محلياً من ردود المزودين؛ بلا تقدير أسعار."}


def run(user, workspace: Path, frontend_dir=None):
    checks = []
    v = sys.version_info
    checks.append(_check(
        "python", "ok" if v >= (3, 10) else "fail",
        f"Python {v.major}.{v.minor}.{v.micro}",
        "" if v >= (3, 10) else "شغّل الباك-إند بـ Python 3.10 أو أحدث."))
    ws = Path(workspace)
    if ws.is_dir() and os.access(ws, os.W_OK):
        checks.append(_check("workspace", "ok", "مجلد المشروع موجود وقابل للكتابة"))
    else:
        checks.append(_check("workspace", "fail",
                             "مجلد المشروع غير موجود أو غير قابل للكتابة",
                             "تحقق من SABLE_WORKSPACE وصلاحيات المجلد."))
    try:
        free_gb = shutil.disk_usage(ws if ws.exists() else ".").free / 1e9
        checks.append(_check(
            "disk", "ok" if free_gb >= 1 else "warn",
            f"مساحة حرة تقريباً {free_gb:.1f}GB",
            "" if free_gb >= 1 else "حرّر مساحة؛ نقاط الاسترجاع والمهارات تستهلك قرصاً."))
    except OSError as e:
        checks.append(_check("disk", "warn", f"تعذر قياس القرص: {e}"))
    if frontend_dir is not None:
        ok = (Path(frontend_dir) / "index.html").is_file()
        checks.append(_check(
            "frontend", "ok" if ok else "fail",
            "واجهة المتصفح موجودة" if ok else "index.html غير موجود في مجلد الواجهة",
            "" if ok else "تحقق من SABLE_FRONTEND_DIR أو أعد نسخ مجلد frontend."))
    try:
        with db.connect() as c:
            integrity = c.execute("PRAGMA integrity_check").fetchone()[0]
            tables = c.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table'"
            ).fetchone()[0]
        checks.append(_check(
            "database", "ok" if integrity == "ok" else "fail",
            f"SQLite integrity={integrity}، {tables} جدول",
            "" if integrity == "ok" else "انسخ sable.db احتياطياً قبل أي إصلاح."))
    except Exception as e:
        checks.append(_check("database", "fail", f"قاعدة البيانات لا تُفتح: {e}",
                             "تحقق من SABLE_DATA_DIR وصلاحياته."))
    ctx = project.load_context(ws) if ws.is_dir() else {"files": [], "chars": 0}
    checks.append(_check(
        "project_context", "ok" if ctx["files"] else "warn",
        f"ملفات سياق محملة: {ctx['files'] or 'لا شيء'} ({ctx['chars']} حرف)",
        "" if ctx["files"] else "اكتب /init لإنشاء SABLE.md بتعليمات مشروعك."))
    state = permissions.get_state(user)
    rules = sum(len(state["rules"][k]) for k in ("allow", "ask", "deny"))
    checks.append(_check(
        "permissions", "ok",
        f"الوضع {state['mode']}، {rules} قاعدة allow/ask/deny"))
    configured_hooks = hooks.get_hooks(user)
    hook_count = sum(len(v2) for v2 in configured_hooks.values())
    checks.append(_check("hooks", "ok",
                         f"{hook_count} hook مضبوط على {len(hooks.EVENTS)} أحداث"))
    try:
        rows = db.query(
            "SELECT type, COUNT(*) AS n, SUM(api_key_enc!='') AS with_key "
            "FROM providers WHERE user_id=? GROUP BY type", (user,))
        total = sum(r["n"] for r in rows)
        with_key = sum(r["with_key"] or 0 for r in rows)
        checks.append(_check(
            "providers", "ok" if total else "warn",
            f"{total} مزود محفوظ، {with_key} بمفتاح (لا تُعرض المفاتيح)",
            "" if total else "أدخل مفتاح API بنفسك في المزودين، أو شغّل Ollama محلياً."))
    except Exception as e:
        checks.append(_check("providers", "warn", f"تعذر قراءة المزودين: {e}"))
    ck_dir = ws / ".sable" / "checkpoints"
    ck_count = len(list(ck_dir.glob("*.json"))) if ck_dir.is_dir() else 0
    checks.append(_check("checkpoints", "ok",
                         f"{ck_count} نقطة استرجاع محفوظة قبل الكتابات"))
    summary = {s: sum(1 for c in checks if c["status"] == s)
               for s in ("ok", "warn", "fail")}
    return {"ok": summary["fail"] == 0, "summary": summary, "checks": checks,
            "usage": usage(user),
            "note": "تشخيص قراءة فقط: لا إصلاح تلقائي ولا مفاتيح بالخرج."}
