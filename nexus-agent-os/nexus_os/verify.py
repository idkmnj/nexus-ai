"""Self-critic verification gate: before a result is delivered, check it
against the task and the actual tool log.

Two layers:
1. Deterministic checks (always on, offline, no false green): unresolved
   tool ERROR/BLOCKED not acknowledged, empty answer, claimed file
   creation without a successful file_write, stopped-early answers.
2. Optional model critic: a separate provider asked for strict JSON
   {"pass": bool, "issues": [...]}. Critic failure never blocks delivery
   by itself; deterministic issues still do.
"""
import json
import re

from .providers import Message

_ACK = ("error", "failed", "blocked", "could not", "unable",
        "خطأ", "فشل", "تعذر", "لم أستطع", "محظور", "يحتاج موافقة")
_CLAIM_FILE = ("created", "wrote", "saved the file", "أنشأت", "كتبت الملف",
               "حفظت الملف", "تم إنشاء", "تم حفظ")


def deterministic_issues(task: str, final: str, tool_log) -> list:
    issues = []
    final = (final or "").strip()
    if not final:
        issues.append("empty final answer")
        return issues
    if tool_log:
        last = str(tool_log[-1].get("result", ""))
        if last.startswith(("ERROR", "BLOCKED")) and not any(
                w in final.lower() for w in _ACK):
            issues.append(
                f"last tool ({tool_log[-1].get('tool')}) failed "
                f"({last[:120]}) but the answer does not acknowledge it")
    if re.search(r"\b(TODO|FIXME|XXX)\b|سأكمل لاحق|باقي التنفيذ", final):
        issues.append("answer contains unfinished-work markers")
    if any(w in final.lower() for w in _CLAIM_FILE):
        wrote = any(e.get("tool") == "file_write" and
                    not str(e.get("result", "")).startswith("ERROR")
                    for e in tool_log or [])
        if tool_log and not wrote:
            issues.append("answer claims a file was created/written but no "
                          "successful file_write is in the tool log")
    return issues


class VerificationGate:
    def __init__(self, critic_provider=None, enabled: bool = True):
        self.critic = critic_provider
        self.enabled = enabled

    def check(self, task: str, final: str, tool_log) -> dict:
        if not self.enabled:
            return {"ok": True, "issues": [], "critic": "disabled"}
        issues = deterministic_issues(task, final, tool_log)
        critic_state = "deterministic-only"
        # Model critic only when tools actually ran (file/code tasks),
        # so plain chat stays fast and cheap.
        if self.critic is not None and tool_log:
            try:
                log_text = "\n".join(
                    f"- {e.get('tool')}({json.dumps(e.get('args', {}), ensure_ascii=False)[:200]})"
                    f" -> {str(e.get('result', ''))[:300]}"
                    for e in tool_log[-12:])
                reply = self.critic.chat([
                    Message("system",
                            "You are a strict verifier. Reply with JSON only: "
                            '{"pass": true/false, "issues": ["..."]}. '
                            "Fail only if the answer does not match the task "
                            "or contradicts the tool results."),
                    Message("user",
                            f"Task:\n{task[:2000]}\n\nTool log:\n{log_text}\n\n"
                            f"Final answer:\n{final[:3000]}")])
                m = re.search(r"\{.*\}", reply or "", re.DOTALL)
                data = json.loads(m.group(0)) if m else {}
                critic_state = "model"
                if data.get("pass") is False:
                    issues += [str(i) for i in data.get("issues", [])][:5] or \
                              ["critic rejected the result"]
            except Exception as e:  # critic must never break delivery
                critic_state = f"critic-error: {e}"[:160]
        return {"ok": not issues, "issues": issues, "critic": critic_state}
