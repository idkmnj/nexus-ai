"""Sable permission rules: allow / ask / deny with Tool(specifier) patterns.

Original Sable implementation of the documented agentic-coding pattern:
rules are evaluated deny first, then ask, then allow; a broad deny cannot be
carved open by a narrower allow. Modes: manual (ask before sensitive tools),
acceptEdits (file writes pre-approved), plan (read-only: writes and shell
denied), dontAsk (anything that would ask is denied instead).
Rules/mode live in the settings table per user. No bypass mode by design.
"""
import fnmatch, json, re, time
from . import db

MODES = ("manual", "acceptEdits", "plan", "auto", "dontAsk")
TOOLS = ("Bash", "Write", "Read", "MCP", "WebFetch")
_RULE_RE = re.compile(r"^([A-Za-z]+)(?:\((.*)\))?$", re.S)
READONLY_BASH = {"ls", "pwd", "echo", "cat", "head", "tail", "wc", "date", "whoami", "grep", "find"}

def _get_setting(user, key, default):
    row = db.query_one("SELECT value FROM settings WHERE user_id=? AND key=?", (user, key))
    if not row:
        return default
    try:
        return json.loads(row["value"])
    except Exception:
        return row["value"]

def _set_setting(user, key, value):
    db.execute("INSERT INTO settings(user_id,key,value) VALUES(?,?,?) "
               "ON CONFLICT(user_id,key) DO UPDATE SET value=excluded.value",
               (user, key, json.dumps(value, ensure_ascii=False)))

_cache = {}  # user -> (at, state); evaluate() runs per tool call
def get_state(user):
    hit = _cache.get(user)
    if hit and time.time() - hit[0] < 5:
        st = hit[1]
        return {"mode": st["mode"], "rules": {k: list(v) for k, v in st["rules"].items()},
                "modes": list(st["modes"])}
    state = _get_state_uncached(user)
    if len(_cache) > 5000: _cache.clear()
    _cache[user] = (time.time(), state)
    return state

def _get_state_uncached(user):
    rules = _get_setting(user, "permission_rules", {"allow": [], "ask": [], "deny": []})
    if not isinstance(rules, dict):
        rules = {"allow": [], "ask": [], "deny": []}
    for k in ("allow", "ask", "deny"):
        rules.setdefault(k, [])
    mode = _get_setting(user, "permission_mode", "manual")
    return {"mode": mode if mode in MODES else "manual", "rules": rules, "modes": list(MODES)}

def set_state(user, body):
    state = get_state(user)
    if "mode" in body:
        if body["mode"] not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        state["mode"] = body["mode"]
        _set_setting(user, "permission_mode", state["mode"])
    if "rules" in body:
        rules = body["rules"] or {}
        clean = {}
        for kind in ("allow", "ask", "deny"):
            items = rules.get(kind) or []
            if not isinstance(items, list) or len(items) > 100:
                raise ValueError(f"rules.{kind} must be a list of at most 100")
            for item in items:
                if not _RULE_RE.match(str(item).strip()):
                    raise ValueError(f"invalid permission rule: {item!r} (use Tool or Tool(pattern))")
            clean[kind] = [str(i).strip() for i in items]
        state["rules"] = clean
        _set_setting(user, "permission_rules", clean)
    _cache.pop(user, None)
    db.audit(user, "permissions.update", f"mode={state['mode']} rules={state['rules']}")
    return state

def _matches(rule, tool, value):
    m = _RULE_RE.match(rule.strip())
    if not m or m.group(1) != tool:
        return False
    pattern = m.group(2)
    if pattern is None or pattern == "*":
        return True
    return fnmatch.fnmatch(str(value or ""), pattern)

def evaluate(user, tool, value="", mode_override=None):
    """Return {decision: allow|ask|deny, reason, matched_rule, mode}."""
    state = get_state(user)
    # A per-request mode claim may only make policy MORE restrictive
    # (plan/dontAsk), never relax the stored mode: body {"mode":
    # "acceptEdits"} must not turn a stored plan/manual policy into
    # pre-approved writes. Relaxing requires changing the stored mode
    # via POST /api/permissions with visible approval.
    mode = state["mode"]
    if mode_override in ("plan", "dontAsk"):
        mode = mode_override
    rules = state["rules"]
    if mode == "plan" and tool != "Read":
        return {"decision": "deny", "matched_rule": None, "mode": mode,
                "reason": "plan mode is read-only (overrides allow rules)"}
    for kind in ("deny", "ask", "allow"):  # deny > ask > allow, specificity irrelevant
        for rule in rules[kind]:
            if _matches(rule, tool, value):
                decision = kind
                if decision == "ask" and mode == "dontAsk":
                    decision = "deny"
                return {"decision": decision, "matched_rule": rule, "mode": mode,
                        "reason": f"rule {rule} -> {kind}"}
    # No rule matched: fall back to mode + tool sensitivity.
    if tool == "Read":
        return {"decision": "allow", "matched_rule": None, "mode": mode, "reason": "read-only tool"}
    if mode == "plan":
        return {"decision": "deny", "matched_rule": None, "mode": mode,
                "reason": "plan mode is read-only"}
    if tool == "Bash":
        prog = str(value).strip().split(" ")[0].split("/")[-1] if str(value).strip() else ""
        if prog in READONLY_BASH and mode == "acceptEdits":
            return {"decision": "allow", "matched_rule": None, "mode": mode,
                    "reason": "read-only command pre-approved in acceptEdits (Sable is stricter than Claude Code here: manual mode asks even for echo)"}
        decision = "deny" if mode == "dontAsk" else "ask"
        return {"decision": decision, "matched_rule": None, "mode": mode,
                "reason": "shell execution asks first"}
    if mode == "auto" and tool in ("Write", "WebFetch"):
        return {"decision": "allow", "matched_rule": None, "mode": mode,
                "reason": "auto mode pre-approves writes/web; shell and MCP still ask, deny rules still win"}
    if tool == "Write" and mode == "acceptEdits":
        return {"decision": "allow", "matched_rule": None, "mode": mode,
                "reason": "acceptEdits pre-approves file writes"}
    decision = "deny" if mode == "dontAsk" else "ask"
    return {"decision": decision, "matched_rule": None, "mode": mode,
            "reason": f"{tool} asks first in {mode} mode"}
