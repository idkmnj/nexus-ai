"""Sable power tools — maximum capability, zero lag, zero danger.

Curated lightweight tools implemented with the Python standard library only:
no downloads, no installs, no code execution, no network, no filesystem.
Every tool is a pure function with hard input-size limits, so agents get
strong deterministic utilities (the things small models get wrong: hashes,
diffs, dates, units, JSON, CSV stats, regex, cron) at ~0ms and 0 risk.

Deliberately REJECTED as heavy/dangerous for this layer: arbitrary code
exec, shell, network fetch, browser automation installs, model downloads.
Those stay behind their existing approval-gated modules.
"""
import base64, csv, difflib, hashlib, io, json, re, statistics, uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse, parse_qs
from . import db

MAX_INPUT = 200_000  # chars; anything bigger is refused, never processed

def _s(v, name="text"):
    v = "" if v is None else str(v)
    if len(v) > MAX_INPUT: raise ValueError(f"{name} too large (max {MAX_INPUT} chars)")
    return v

def _text_stats(a):
    t = _s(a.get("text")); words = t.split()
    return {"chars": len(t), "words": len(words), "lines": t.count("\n") + (1 if t else 0),
            "sentences": len(re.findall(r"[.!?؟]+", t)),
            "reading_minutes": round(len(words) / 200, 2),
            "top_words": sorted(((w, words.count(w)) for w in set(words)),
                                 key=lambda x: -x[1])[:10]}

def _diff(a):
    old, new = _s(a.get("old"), "old").splitlines(), _s(a.get("new"), "new").splitlines()
    lines = list(difflib.unified_diff(old, new, lineterm="", n=3))
    return {"diff": "\n".join(lines), "added": sum(1 for l in lines if l.startswith("+") and not l.startswith("+++")),
            "removed": sum(1 for l in lines if l.startswith("-") and not l.startswith("---")),
            "similarity": round(difflib.SequenceMatcher(None, old, new).ratio(), 4)}

def _json_tool(a):
    raw = _s(a.get("text"))
    try: obj = json.loads(raw)
    except Exception as e: return {"valid": False, "error": str(e)[:300]}
    return {"valid": True, "type": type(obj).__name__,
            "pretty": json.dumps(obj, ensure_ascii=False, indent=2)[:MAX_INPUT],
            "keys": list(obj)[:100] if isinstance(obj, dict) else None,
            "length": len(obj) if hasattr(obj, "__len__") else None}

def _regex_test(a):
    pat, t = _s(a.get("pattern"), "pattern")[:500], _s(a.get("text"))
    if re.search(r"\(\?P|\(\?\(|\\[1-9]", pat): raise ValueError("backreferences/conditionals refused (ReDoS safety)")
    try: rx = re.compile(pat)
    except re.error as e: return {"valid": False, "error": str(e)[:200]}
    ms = list(rx.finditer(t))[:100]
    return {"valid": True, "matches": [m.group(0)[:200] for m in ms], "count": len(ms)}

def _hash(a):
    data = _s(a.get("text")).encode()
    return {h: hashlib.new(h, data).hexdigest() for h in ("sha256", "sha512", "sha1", "md5")}

def _uuid(a):
    n = max(1, min(int(a.get("count") or 1), 100))
    return {"uuids": [str(uuid.uuid4()) for _ in range(n)]}

def _date_calc(a):
    base = a.get("date") or datetime.now(timezone.utc).isoformat()
    try: dt = datetime.fromisoformat(str(base).replace("Z", "+00:00"))
    except Exception: raise ValueError("date must be ISO format, e.g. 2026-12-14T15:00:00")
    days = float(a.get("add_days") or 0); hours = float(a.get("add_hours") or 0)
    out = dt + timedelta(days=days, hours=hours)
    res = {"input": dt.isoformat(), "result": out.isoformat(), "weekday": out.strftime("%A")}
    if a.get("until"):
        until = datetime.fromisoformat(str(a["until"]).replace("Z", "+00:00"))
        res["diff_days"] = round((until - dt).total_seconds() / 86400, 3)
    return res

_UNITS = {  # to base: m, kg, s, bytes
 "mm": ("m", .001), "cm": ("m", .01), "m": ("m", 1), "km": ("m", 1000),
 "in": ("m", .0254), "ft": ("m", .3048), "mi": ("m", 1609.344),
 "g": ("kg", .001), "kg": ("kg", 1), "lb": ("kg", .45359237), "t": ("kg", 1000),
 "s": ("s", 1), "min": ("s", 60), "h": ("s", 3600), "day": ("s", 86400),
 "B": ("B", 1), "KB": ("B", 1000), "MB": ("B", 1000**2), "GB": ("B", 1000**3),
 "KiB": ("B", 1024), "MiB": ("B", 1024**2), "GiB": ("B", 1024**3)}
def _unit_convert(a):
    v, src, dst = float(a.get("value")), str(a.get("from")), str(a.get("to"))
    if src in ("C", "F", "K") and dst in ("C", "F", "K"):
        c = v if src == "C" else (v - 32) * 5 / 9 if src == "F" else v - 273.15
        out = c if dst == "C" else c * 9 / 5 + 32 if dst == "F" else c + 273.15
        return {"value": v, "from": src, "to": dst, "result": round(out, 6)}
    if src not in _UNITS or dst not in _UNITS or _UNITS[src][0] != _UNITS[dst][0]:
        raise ValueError(f"cannot convert {src} -> {dst}")
    return {"value": v, "from": src, "to": dst,
            "result": v * _UNITS[src][1] / _UNITS[dst][1]}

def _csv_stats(a):
    rows = list(csv.DictReader(io.StringIO(_s(a.get("text")))))[:5000]
    if not rows: return {"rows": 0, "columns": {}}
    cols = {}
    for col in rows[0]:
        nums = []
        for r in rows:
            try: nums.append(float(r[col]))
            except Exception: pass
        cols[col] = ({"count": len(nums), "min": min(nums), "max": max(nums),
                      "mean": round(statistics.fmean(nums), 6),
                      "median": statistics.median(nums)} if nums
                     else {"count": len(rows), "distinct": len({r[col] for r in rows})})
    return {"rows": len(rows), "columns": cols}

def _url_parse(a):
    u = urlparse(_s(a.get("url"), "url")[:4000])
    return {"scheme": u.scheme, "host": u.hostname, "port": u.port, "path": u.path,
            "query": {k: v for k, v in parse_qs(u.query).items()}, "fragment": u.fragment}

def _color(a):
    v = _s(a.get("value"), "value").strip()
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})", v)
    if m:
        h = m.group(1); r, g, b = (int(h[i:i+2], 16) for i in (0, 2, 4))
    else:
        m = re.fullmatch(r"rgb\((\d+),\s*(\d+),\s*(\d+)\)", v)
        if not m: raise ValueError("give #rrggbb or rgb(r,g,b)")
        r, g, b = (min(255, int(x)) for x in m.groups())
    return {"hex": f"#{r:02x}{g:02x}{b:02x}", "rgb": [r, g, b],
            "hsl": list(__import__("colorsys").rgb_to_hls(r/255, g/255, b/255))}

def _base64(a):
    t = _s(a.get("text"))
    if a.get("decode"):
        return {"decoded": base64.b64decode(t, validate=True).decode(errors="replace")[:MAX_INPUT]}
    return {"encoded": base64.b64encode(t.encode()).decode()}

_CRON_NAMES = ["minute", "hour", "day-of-month", "month", "day-of-week"]
def _cron_explain(a):
    parts = _s(a.get("expression"), "expression").split()
    if len(parts) != 5: raise ValueError("cron needs 5 fields: minute hour day month weekday")
    desc = []
    for name, p in zip(_CRON_NAMES, parts):
        if not re.fullmatch(r"[\d\*/,\-]+", p): raise ValueError(f"bad cron field: {p}")
        desc.append(f"{name}: {'every' if p == '*' else p}")
    return {"expression": " ".join(parts), "fields": desc}

def _semver(a):
    def parse(v):
        m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)(?:-([\w.]+))?", str(v).strip())
        if not m: raise ValueError(f"bad semver: {v}")
        return tuple(int(x) for x in m.groups()[:3]), m.group(4) or ""
    (va, pa), (vb, pb) = parse(a.get("a")), parse(a.get("b"))
    cmp = (va > vb) - (va < vb) or ((pa == "") > (pb == "")) - ((pa == "") < (pb == ""))
    return {"a": a.get("a"), "b": a.get("b"),
            "result": "a newer" if cmp > 0 else "b newer" if cmp < 0 else "equal"}

def _similarity(a):
    x, y = _s(a.get("a"), "a"), _s(a.get("b"), "b")
    return {"similarity": round(difflib.SequenceMatcher(None, x, y).ratio(), 4),
            "same": x == y, "len_a": len(x), "len_b": len(y)}

def _token_estimate(a):
    t = _s(a.get("text"))
    words = len(t.split())
    return {"chars": len(t), "words": words,
            "estimated_tokens": max(words, round(len(t) / 4)),
            "note": "rough estimate (~4 chars/token); provider usage is authoritative"}

def _markdown_table(a):
    rows = a.get("rows")
    if not isinstance(rows, list) or not rows or len(rows) > 500: raise ValueError("rows must be a non-empty list (max 500)")
    head = [str(c)[:100] for c in rows[0]]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for r in rows[1:]:
        lines.append("| " + " | ".join(str(c)[:100].replace("|", "\\|") for c in r) + " |")
    return {"markdown": "\n".join(lines)}

TOOLS = {
 "text_stats": ("Word/char/line counts, reading time, top words", _text_stats),
 "diff": ("Unified diff + similarity between two texts", _diff),
 "json": ("Validate, pretty-print and inspect JSON", _json_tool),
 "regex_test": ("Test a regex safely (no backreferences)", _regex_test),
 "hash": ("SHA-256/512, SHA-1, MD5 of text", _hash),
 "uuid": ("Generate UUIDs", _uuid),
 "date_calc": ("Add days/hours, weekday, difference between dates", _date_calc),
 "unit_convert": ("Length/mass/time/bytes/temperature conversion", _unit_convert),
 "csv_stats": ("CSV column statistics (min/max/mean/median)", _csv_stats),
 "url_parse": ("Break a URL into parts and query params", _url_parse),
 "color": ("Convert #hex <-> rgb/hsl", _color),
 "base64": ("Base64 encode/decode", _base64),
 "cron_explain": ("Explain a 5-field cron expression", _cron_explain),
 "semver_compare": ("Compare two semantic versions", _semver),
 "similarity": ("Text similarity ratio", _similarity),
 "token_estimate": ("Rough token estimate before spending API", _token_estimate),
 "markdown_table": ("Rows -> Markdown table", _markdown_table),
}

REJECTED = [
 {"name": "arbitrary code/shell exec as a 'tool'", "why": "dangerous; stays approval-gated in terminal module"},
 {"name": "heavy model/tool downloads", "why": "lag + disk; engines already routed API>Colab>Ollama"},
 {"name": "unvetted external skill bodies auto-run", "why": "dangerous; inspected-only, activation by approval, max 3/task"},
 {"name": "network fetch inside pure tools", "why": "SSRF risk; web fetch stays its own guarded route"},
]

def catalog(user):
    enabled = {r["name"].removeprefix("power:") for r in db.query(
        "SELECT name FROM skills WHERE user_id=? AND source='powertool' AND enabled=1", (user,))}
    return {"tools": [{"name": n, "description": d, "enabled": n in enabled,
                       "cost": "stdlib pure function, ~0ms, no network/exec"}
                      for n, (d, _) in sorted(TOOLS.items())],
            "rejected_heavy_or_dangerous": REJECTED,
            "rules": {"max_input_chars": MAX_INPUT, "no_exec": True, "no_network": True,
                      "enable_requires_approval": True}}

def enable(user, body):
    if not body.get("approved"):
        raise PermissionError("approval_required: enabling power tools for your agents needs explicit approval (approved=true)")
    names = body.get("names") or list(TOOLS)
    done = []
    for n in names:
        if n not in TOOLS: raise ValueError(f"unknown power tool: {n}")
        db.execute("INSERT INTO skills(user_id,name,description,instructions,tools,enabled,source,created_at,updated_at) "
                   "VALUES(?,?,?,?,?,1,'powertool',?,?) ON CONFLICT(user_id,name) DO UPDATE SET enabled=1,updated_at=excluded.updated_at",
                   (user, "power:" + n, TOOLS[n][0],
                    f"Deterministic local tool. Call POST /api/tools/run {{name:'{n}',args:{{...}}}}. Pure stdlib, no exec/network.",
                    json.dumps([n]), db.now(), db.now()))
        done.append(n)
    db.audit(user, "powertools.enable", ",".join(done))
    return {"enabled": done, "count": len(done)}

def run(user, body):
    name = str(body.get("name") or "")
    if name not in TOOLS: raise ValueError(f"unknown power tool: {name}")
    args = body.get("args") or {}
    if not isinstance(args, dict): raise ValueError("args must be an object")
    result = TOOLS[name][1](args)
    db.audit(user, "powertool.run", name)
    return {"tool": name, "result": result}
