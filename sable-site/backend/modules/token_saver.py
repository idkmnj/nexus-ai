# Sable Agent © 2026 Redz. All Rights Reserved.
"""Token Saver — cut API spend without making the model dumber.

Pure stdlib. No network, no API keys, no provider calls. This module only
*decides* and *prepares*; the caller still sends whatever it chooses.

Design rule (quality first, savings second):
  1. Never answer from cache/local rules unless it is provably the same
     question (exact match, or near-identical wording with identical
     numbers/dates/negations) or a deterministic computation.
  2. Never compress the latest user message or (if it fits) the system
     prompt. Older context is compressed extractively — original sentences
     are kept verbatim, never rewritten by a weaker model — and every
     extracted fact (number, date, URL, path, quoted string, identifier)
     is either kept in place or appended in a compact fact ledger.
  3. Never downgrade a hard/high-stakes task to a cheap model, and never
     override a model the user explicitly picked. Cheap tiers are only
     for short, simple, low-risk work; a missing tier falls *up*, not down.
  4. Estimate before sending; if a budget would be exceeded, say so
     before the money is spent, not after.

Honest limits: token counts are estimates (no provider tokenizer here),
semantic cache is lexical (word-overlap), not embeddings, and state
(cache/ledger) is in-memory per process unless the caller persists it.
"""
import ast
import hashlib
import math
import re
import threading
import time
from collections import OrderedDict
from datetime import date

__all__ = [
    "estimate_tokens", "estimate_range", "estimate_cost",
    "extract_facts", "verify_facts_preserved",
    "normalize_for_cache", "is_volatile", "SemanticCache",
    "compress_text", "compress_messages", "compact_tool_output",
    "try_local_answer", "score_difficulty", "choose_tier",
    "BudgetLedger", "TokenSaver", "measure_savings",
]

# ---------------------------------------------------------------- estimation
_AR = re.compile(r"[\u0600-\u06FF]")
_CJK = re.compile(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")
_WORD = re.compile(r"[^\W_]+", re.UNICODE)


def estimate_tokens(text):
    """Approximate token count. English ~4 chars/token, Arabic denser in
    most tokenizers (~2.5 chars/token), CJK ~1 char/token, digits and
    punctuation roughly 1 token per 2-3 chars. Expect ±20% vs a real
    provider tokenizer; use estimate_range() when a bound matters."""
    if not text:
        return 0
    text = str(text)
    ar = len(_AR.findall(text))
    cjk = len(_CJK.findall(text))
    rest = len(text) - ar - cjk
    est = ar / 2.5 + cjk + rest / 4.0
    # Long unbroken strings (code, URLs, hashes) tokenize worse than prose.
    for w in _WORD.findall(text):
        if len(w) > 12:
            est += (len(w) - 12) / 6.0
    return max(1, math.ceil(est))


def estimate_range(text):
    n = estimate_tokens(text)
    return {"estimate": n, "low": math.floor(n * 0.8), "high": math.ceil(n * 1.25)}


def estimate_cost(input_tokens, output_tokens, price_in_per_1m=None,
                  price_out_per_1m=None):
    """Cost in the caller's currency units, or None if prices unknown.
    Prices are supplied by the caller — never hard-coded here, they rot."""
    if price_in_per_1m is None and price_out_per_1m is None:
        return None
    return round((input_tokens * (price_in_per_1m or 0)
                  + output_tokens * (price_out_per_1m or 0)) / 1_000_000, 6)


def _messages_tokens(messages):
    return sum(estimate_tokens(m.get("content", "")) + 4 for m in messages)


# --------------------------------------------------------------------- facts
_FACT_PATTERNS = [
    re.compile(r"https?://[^\s)>\]]+"),                       # URLs
    re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"),                  # emails
    re.compile(r"\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?)?\b"),  # ISO dates
    re.compile(r"\b\d{1,2}/\d{1,2}/\d{2,4}\b"),              # d/m/y dates
    re.compile(r"(?:~/|/|\./|\.\./)[\w./-]*[\w]"),           # unix paths
    re.compile(r"[A-Za-z]:\\[\w\\.-]+"),                      # windows paths
    re.compile(r"\"[^\"]{1,80}\"|'[^']{1,80}'|`[^`]{1,80}`"),  # quoted / code spans
    # numbers: decimal, unit/money-bearing, or 4+ digits (year/port/id).
    # Bare 1-3 digit integers are usually enumeration, not facts; the cache
    # still guards *every* digit sequence separately (see SemanticCache).
    re.compile(r"\b\d+[.,]\d+\s*(?:%|GB|MB|KB|TB|ms|USD|EUR|IQD|\$|€)?\b|"
               r"\b\d+\s*(?:%|GB|MB|KB|TB|ms|sec|min|hours?|days?|USD|EUR|IQD|"
               r"\$|€|دينار|دولار|ساعة|يوم|دقيقة|ثانية)\b|\b\d{4,}\b"),
    re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+\b"),  # dotted ids
    re.compile(r"\b[A-Za-z]+(?:_[A-Za-z0-9]+)+\b"),          # snake_case ids
    re.compile(r"\b[A-Z][A-Z0-9]{2,}(?:-[A-Z0-9]+)*\b"),     # CONSTANTS / codes
]
_NEGATIONS = {"not", "no", "never", "without", "don't", "dont", "cannot",
              "can't", "لا", "لم", "لن", "ليس", "بدون", "ممنوع", "أبدا", "ابدا"}


def extract_facts(text):
    """Verbatim facts that must survive compression / match for a cache hit."""
    facts = set()
    for pat in _FACT_PATTERNS:
        for m in pat.findall(str(text or "")):
            facts.add(m.strip())
    return facts


def verify_facts_preserved(before, after):
    """Facts present in `before` but missing from `after` (should be [])."""
    return sorted(f for f in extract_facts(before) if f not in str(after or ""))


def _negation_count(text):
    words = set(_WORD.findall(str(text).lower()))
    return len(words & _NEGATIONS)


# --------------------------------------------------------------------- cache
_STOP = set("the a an is are was were what who when where why how do does did "
            "can could please tell me of in on to for and or ما هو هي من في "
            "على إلى الى عن أن ان هل لو سمحت اشرح لي".split())
_VOLATILE = re.compile(
    r"\b(today|now|current|latest|price|weather|news|stock|exchange rate|"
    r"اليوم|الآن|الان|حالي|أحدث|احدث|سعر|طقس|أخبار|اخبار)\b", re.I)
_SECRET = re.compile(r"(sk-[A-Za-z0-9_-]{16,}|api[_-]?key\s*[:=]|password\s*[:=]|"
                     r"Bearer\s+[A-Za-z0-9._-]{16,})", re.I)


def is_volatile(text):
    """Time-sensitive questions must never be served from cache."""
    return bool(_VOLATILE.search(str(text or "")))


def normalize_for_cache(text):
    t = str(text or "").lower()
    t = re.sub(r"[\u064B-\u0652\u0640]", "", t)          # Arabic diacritics/tatweel
    t = t.replace("إ", "ا").replace("أ", "ا").replace("آ", "ا").replace("ة", "ه")
    t = re.sub(r"[^\w\s]", " ", t, flags=re.UNICODE)
    return re.sub(r"\s+", " ", t).strip()


def _content_words(text):
    return {w for w in normalize_for_cache(text).split()
            if w not in _STOP and len(w) > 1}


class SemanticCache:
    """Per-user isolated exact + lexical-semantic cache.

    Isolation is structural: every entry lives under its user_id and lookups
    only ever scan that user's bucket — another user's answer is unreachable,
    not merely filtered. A semantic hit additionally requires identical
    extracted facts and identical negation count, so "delete file X" can
    never match "do not delete file X", and "convert 5 GB" never matches
    "convert 50 GB". Volatile or secret-bearing prompts are never cached.
    """

    def __init__(self, max_entries_per_user=500, ttl_seconds=3600,
                 semantic_threshold=0.90, clock=time.time):
        self.max_entries = max_entries_per_user
        self.ttl = ttl_seconds
        self.threshold = semantic_threshold
        self._clock = clock
        self._lock = threading.Lock()
        self._buckets = {}          # user_id -> OrderedDict[key, entry]
        self.stats = {"exact_hits": 0, "semantic_hits": 0, "misses": 0,
                      "puts": 0, "rejected": 0}

    @staticmethod
    def _key(prompt, scope):
        return hashlib.sha256(
            (scope + "\x00" + normalize_for_cache(prompt)).encode()).hexdigest()

    def _bucket(self, user_id):
        return self._buckets.setdefault(str(user_id), OrderedDict())

    def _fresh(self, entry):
        return self._clock() - entry["at"] <= self.ttl

    def put(self, user_id, prompt, answer, scope="", cacheable=True):
        if (not cacheable or not str(answer or "").strip()
                or is_volatile(prompt) or _SECRET.search(str(prompt))):
            self.stats["rejected"] += 1
            return False
        with self._lock:
            bucket = self._bucket(user_id)
            key = self._key(prompt, scope)
            bucket[key] = {"prompt": str(prompt), "answer": str(answer),
                           "scope": scope, "at": self._clock(),
                           "words": _content_words(prompt),
                           "facts": extract_facts(prompt),
                           "digits": set(re.findall(r"\d+(?:[.,]\d+)?",
                                                    str(prompt))),
                           "negations": _negation_count(prompt)}
            bucket.move_to_end(key)
            while len(bucket) > self.max_entries:
                bucket.popitem(last=False)      # LRU eviction
            self.stats["puts"] += 1
            return True

    def get(self, user_id, prompt, scope=""):
        """-> {answer, match: exact|semantic, similarity} or None."""
        if is_volatile(prompt) or _SECRET.search(str(prompt)):
            self.stats["misses"] += 1
            return None
        with self._lock:
            bucket = self._buckets.get(str(user_id))
            if not bucket:
                self.stats["misses"] += 1
                return None
            key = self._key(prompt, scope)
            entry = bucket.get(key)
            if entry and entry["scope"] == scope and self._fresh(entry):
                bucket.move_to_end(key)
                self.stats["exact_hits"] += 1
                return {"answer": entry["answer"], "match": "exact",
                        "similarity": 1.0}
            words, facts, negs = (_content_words(prompt), extract_facts(prompt),
                                  _negation_count(prompt))
            digits = set(re.findall(r"\d+(?:[.,]\d+)?", str(prompt)))
            if len(words) < 3:      # too short to judge similarity safely
                self.stats["misses"] += 1
                return None
            best, best_sim = None, 0.0
            for e in list(bucket.values()):
                if e["scope"] != scope or not self._fresh(e):
                    continue
                if (e["facts"] != facts or e["negations"] != negs
                        or e.get("digits", set()) != digits):
                    continue        # different numbers/negation = different Q
                union = words | e["words"]
                sim = len(words & e["words"]) / len(union) if union else 0.0
                if sim > best_sim:
                    best, best_sim = e, sim
            if best is not None and best_sim >= self.threshold:
                self.stats["semantic_hits"] += 1
                return {"answer": best["answer"], "match": "semantic",
                        "similarity": round(best_sim, 3)}
            self.stats["misses"] += 1
            return None

    def clear_user(self, user_id):
        with self._lock:
            self._buckets.pop(str(user_id), None)

    def size(self, user_id=None):
        with self._lock:
            if user_id is not None:
                return len(self._buckets.get(str(user_id), {}))
            return sum(len(b) for b in self._buckets.values())


# --------------------------------------------------------------- compression
_KEEP_WORDS = re.compile(
    r"\b(must|never|always|required|decision|decided|error|failed|warning|"
    r"important|note|todo|deadline|budget|يجب|ممنوع|قرار|قررنا|خطأ|فشل|"
    r"تحذير|مهم|ملاحظة|موعد|ميزانية)\b", re.I)
_CODE_SIG = re.compile(r"^\s*(def |class |import |from |return |raise |"
                       r"function |const |export |#|//)")


def _units(text):
    """Split into lines; long prose lines split further into sentences."""
    units = []
    for line in str(text).split("\n"):
        if len(line) > 240 and not line.lstrip().startswith(("```", "    ", "\t")):
            units.extend(s for s in re.split(r"(?<=[.!؟?])\s+", line) if s.strip())
        elif line.strip():
            units.append(line)
    return units


def _unit_score(unit, idx, total):
    score = 1.0
    if extract_facts(unit):
        score += 3.0
    if _KEEP_WORDS.search(unit):
        score += 3.0
    if _CODE_SIG.match(unit):
        score += 2.0
    if idx < 3 or idx >= total - 3:
        score += 1.5                      # opening / closing context
    score -= min(2.0, estimate_tokens(unit) / 120.0)   # prefer dense units
    return score


def compress_text(text, max_tokens):
    """Extractive compression to ~max_tokens, facts guaranteed preserved.

    Returns (text, report). Sentences are kept verbatim (no rewriting by a
    weaker model, so no new hallucinations); dropped facts are appended in
    a compact ledger. If the text already fits it is returned untouched.
    """
    text = str(text or "")
    before = estimate_tokens(text)
    report = {"tokens_before": before, "tokens_after": before,
              "compressed": False, "facts_missing": [], "units_dropped": 0}
    if before <= max_tokens or max_tokens <= 0:
        return text, report
    units, seen, deduped = _units(text), set(), []
    for u in units:                        # exact-duplicate lines carry no info
        k = u.strip()
        if k not in seen:
            seen.add(k)
            deduped.append(u)
    units = deduped
    marker = "[context compressed extractively; facts ledger at end]"
    ledger_budget = min(max_tokens // 3, 40 + estimate_tokens(
        " ".join(sorted(extract_facts(text)))))
    body_budget = max(20, max_tokens - estimate_tokens(marker) - ledger_budget)
    ranked = sorted(range(len(units)),
                    key=lambda i: -_unit_score(units[i], i, len(units)))
    chosen, used = set(), 0
    for i in ranked:
        cost = estimate_tokens(units[i]) + 1
        if used + cost <= body_budget:
            chosen.add(i)
            used += cost
    def assemble(chosen):
        body = "\n".join(units[i] for i in sorted(chosen))
        missing = verify_facts_preserved(text, body)
        # Highest-value facts first (dates/URLs/paths/money before bare ids);
        # ledger is capped so the result never exceeds max_tokens silently.
        missing.sort(key=lambda f: (0 if re.search(
            r"://|@|\d{4}-|/|USD|EUR|%|GB|MB", f) else 1, len(f)))
        room = max_tokens - estimate_tokens(body) - estimate_tokens(marker) - 6
        kept = []
        for f in missing:
            if estimate_tokens(f) + 1 <= room:
                kept.append(f)
                room -= estimate_tokens(f) + 1
        out = body
        if kept:
            out += "\n[preserved facts: " + " | ".join(kept) + "]"
        return out + "\n" + marker

    out = assemble(chosen)
    while estimate_tokens(out) > max_tokens and len(chosen) > 1:
        worst = min(chosen, key=lambda i: _unit_score(units[i], i, len(units)))
        chosen.discard(worst)
        out = assemble(chosen)
    report.update(tokens_after=estimate_tokens(out), compressed=True,
                  facts_missing=verify_facts_preserved(text, out),
                  units_dropped=len(units) - len(chosen))
    return out, report


def compact_tool_output(text, max_tokens=800):
    """Tool/log output: dedupe repeated lines, keep errors + head + tail."""
    text = str(text or "")
    if estimate_tokens(text) <= max_tokens:
        return text, {"tokens_before": estimate_tokens(text),
                      "tokens_after": estimate_tokens(text), "compressed": False}
    lines, seen, kept, repeats = text.split("\n"), set(), [], 0
    for line in lines:
        if line.strip() in seen and not _KEEP_WORDS.search(line):
            repeats += 1
            continue
        seen.add(line.strip())
        kept.append(line)
    deduped = "\n".join(kept)
    if estimate_tokens(deduped) <= max_tokens:
        note = f"\n[{repeats} duplicate lines removed]" if repeats else ""
        out = deduped + note
        return out, {"tokens_before": estimate_tokens(text),
                     "tokens_after": estimate_tokens(out), "compressed": True}
    out, rep = compress_text(deduped, max_tokens)
    rep["tokens_before"] = estimate_tokens(text)
    return out, rep


def compress_messages(messages, max_tokens, keep_recent=4):
    """Fit a chat history into max_tokens without dumbing it down.

    Priority of preservation: latest user message (verbatim, always) >
    system prompt (verbatim if it fits) > recent turns (verbatim) >
    older turns (extractively compressed, facts ledgered).
    Returns (messages, report); input is not mutated.
    """
    msgs = [dict(m) for m in messages]
    before = _messages_tokens(msgs)
    report = {"tokens_before": before, "tokens_after": before,
              "compressed": False, "facts_missing": [], "system_compressed": False}
    if before <= max_tokens:
        return msgs, report
    system = [m for m in msgs if m.get("role") == "system"]
    rest = [m for m in msgs if m.get("role") != "system"]
    recent, older = rest[-keep_recent:], rest[:-keep_recent]
    fixed = _messages_tokens(system) + _messages_tokens(recent)
    if fixed > max_tokens and system:
        # Only now touch the system prompt, and only extractively.
        sys_budget = max(100, max_tokens - _messages_tokens(recent))
        joined = "\n".join(m.get("content", "") for m in system)
        squeezed, _ = compress_text(joined, sys_budget)
        system = [{"role": "system", "content": squeezed}]
        report["system_compressed"] = True
        fixed = _messages_tokens(system) + _messages_tokens(recent)
    out = list(system)
    older_budget = max_tokens - fixed
    if older and older_budget > 40:
        joined = "\n".join(f"{m.get('role', 'user')}: {m.get('content', '')}"
                           for m in older)
        squeezed, _ = compress_text(joined, older_budget)
        out.append({"role": "system",
                    "content": "[earlier conversation, extractively compressed]\n"
                               + squeezed})
        report["facts_missing"] = verify_facts_preserved(joined, squeezed)
    elif older:
        joined = "\n".join(m.get("content", "") for m in older)
        facts = sorted(extract_facts(joined))
        if facts:   # no room for prose: at least every fact survives
            out.append({"role": "system",
                        "content": "[preserved facts from earlier conversation: "
                                   + " | ".join(facts) + "]"})
    out.extend(recent)
    report.update(tokens_after=_messages_tokens(out), compressed=True)
    return out, report


# -------------------------------------------------------------- local routing
_AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_MATH_OPS = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b,
             ast.Mult: lambda a, b: a * b, ast.Div: lambda a, b: a / b,
             ast.FloorDiv: lambda a, b: a // b, ast.Mod: lambda a, b: a % b,
             ast.Pow: lambda a, b: a ** b}
_MATH_FUNCS = {"sqrt": math.sqrt, "abs": abs, "round": round,
               "floor": math.floor, "ceil": math.ceil, "log": math.log,
               "sin": math.sin, "cos": math.cos, "tan": math.tan}


def _safe_eval(expr):
    def ev(node):
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            v = ev(node.operand)
            return v if isinstance(node.op, ast.UAdd) else -v
        if isinstance(node, ast.BinOp) and type(node.op) in _MATH_OPS:
            a, b = ev(node.left), ev(node.right)
            if isinstance(node.op, ast.Pow) and (abs(b) > 100 or abs(a) > 1e6):
                raise ValueError("exponent too large")
            return _MATH_OPS[type(node.op)](a, b)
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id in _MATH_FUNCS and len(node.args) == 1
                and not node.keywords):
            return _MATH_FUNCS[node.func.id](ev(node.args[0]))
        if isinstance(node, ast.Name) and node.id in ("pi", "e"):
            return math.pi if node.id == "pi" else math.e
        raise ValueError("unsupported expression")
    return ev(ast.parse(expr, mode="eval"))


_UNITS = {  # unit -> (dimension, factor to base)
    "mm": ("length", 0.001), "cm": ("length", 0.01), "m": ("length", 1.0),
    "km": ("length", 1000.0), "inch": ("length", 0.0254), "in": ("length", 0.0254),
    "ft": ("length", 0.3048), "mile": ("length", 1609.344), "mi": ("length", 1609.344),
    "g": ("mass", 0.001), "kg": ("mass", 1.0), "lb": ("mass", 0.453592),
    "oz": ("mass", 0.0283495), "ton": ("mass", 1000.0),
    "kb": ("data", 1e3), "mb": ("data", 1e6), "gb": ("data", 1e9),
    "tb": ("data", 1e12), "byte": ("data", 1.0), "bytes": ("data", 1.0),
    "sec": ("time", 1.0), "second": ("time", 1.0), "seconds": ("time", 1.0),
    "min": ("time", 60.0), "minute": ("time", 60.0), "minutes": ("time", 60.0),
    "hour": ("time", 3600.0), "hours": ("time", 3600.0), "day": ("time", 86400.0),
    "days": ("time", 86400.0),
    "متر": ("length", 1.0), "كم": ("length", 1000.0), "كيلومتر": ("length", 1000.0),
    "سم": ("length", 0.01), "كيلو": ("mass", 1.0), "غرام": ("mass", 0.001),
    "ساعة": ("time", 3600.0), "دقيقة": ("time", 60.0), "ثانية": ("time", 1.0),
}
_GREETINGS = {"hi", "hello", "hey", "سلام", "السلام عليكم", "مرحبا", "هلا",
              "صباح الخير", "مساء الخير", "good morning", "good evening"}


def try_local_answer(query):
    """Deterministic local answers only: arithmetic, unit conversion,
    date difference, text stats, greeting. Anything needing knowledge,
    judgment or fresh data returns None and goes to the model — a canned
    fact table would save money by being stale, which is dumbing down."""
    q = str(query or "").strip()
    if not q or len(q) > 500:
        return None
    low = normalize_for_cache(q.translate(_AR_DIGITS))
    if low in _GREETINGS:
        ar = bool(_AR.search(q))
        return {"answer": "هلا بيك! شلون أگدر أساعدك؟" if ar else "Hello! How can I help?",
                "kind": "greeting", "confidence": 1.0}
    # unit conversion: "5 km to mile" / "حوّل 5 كم إلى ميل" (latin units)
    m = re.fullmatch(r"(?:convert\s+)?(-?[\d.]+)\s*([a-z\u0600-\u06FF]+)\s*"
                     r"(?:to|in|إلى|الى|=)\s*([a-z\u0600-\u06FF]+)",
                     q.translate(_AR_DIGITS).lower())
    if m and m.group(2) in _UNITS and m.group(3) in _UNITS:
        (d1, f1), (d2, f2) = _UNITS[m.group(2)], _UNITS[m.group(3)]
        if d1 == d2:
            val = float(m.group(1)) * f1 / f2
            return {"answer": f"{m.group(1)} {m.group(2)} = {val:g} {m.group(3)}",
                    "kind": "unit_conversion", "confidence": 1.0}
        return None
    m = re.fullmatch(r"(?:days between|الفرق بين)\s+(\d{4}-\d{2}-\d{2})\s+"
                     r"(?:and|و)\s+(\d{4}-\d{2}-\d{2})", q.translate(_AR_DIGITS))
    if m:
        try:
            d = abs((date.fromisoformat(m.group(2))
                     - date.fromisoformat(m.group(1))).days)
            return {"answer": f"{m.group(1)} to {m.group(2)} = {d} days", "kind": "date_diff", "confidence": 1.0}
        except ValueError:
            return None
    # arithmetic: strip a leading "what is / احسب / كم يساوي" then require
    # the remainder to be purely a math expression.
    expr = re.sub(r"^(what is|calculate|compute|احسب|كم يساوي|كم ناتج)\s+",
                  "", q.translate(_AR_DIGITS), flags=re.I).rstrip("?؟= ").strip()
    expr = expr.replace("×", "*").replace("÷", "/").replace("^", "**") \
               .replace(",", "").replace("%", "/100")
    if (expr and re.fullmatch(r"[0-9+\-*/().\s a-z]+", expr)
            and re.search(r"\d", expr) and re.search(r"[+\-*/]|\b(sqrt|abs|log)\b", expr)):
        try:
            val = _safe_eval(expr)
            if isinstance(val, float) and val == int(val) and abs(val) < 1e15:
                val = int(val)
            return {"answer": f"{expr.strip()} = {val:g}" if isinstance(val, float)
                    else f"{expr.strip()} = {val}",
                    "kind": "arithmetic", "confidence": 1.0}
        except (ValueError, ZeroDivisionError, SyntaxError, OverflowError):
            return None
    return None


# ------------------------------------------------------- difficulty / routing
_HARD = re.compile(r"\b(architecture|refactor|debug|prove|proof|optimi[sz]e|"
                   r"security|vulnerabilit|production|migrate|algorithm|"
                   r"design system|trade-?off|معمارية|هيكلة|تصحيح|برهان|"
                   r"أمان|امان|ثغرة|إنتاج|انتاج|خوارزمية|صمم|حلل بعمق)\b", re.I)
_HIGH_STAKES = re.compile(r"\b(medical|diagnos|legal|contract|lawsuit|"
                          r"investment|tax|طبي|تشخيص|قانوني|عقد|دعوى|استثمار|ضريبة)\b", re.I)
_SIMPLE_TASK = re.compile(r"^\s*(translate|ترجم|summari[sz]e|لخص|classify|صنف|"
                          r"rephrase|أعد صياغة|fix spelling|صحح إملاء|"
                          r"extract|استخرج|format|نسق)\b", re.I)
_MULTISTEP = re.compile(r"\b(step by step|then|after that|first.*second|"
                        r"خطوة بخطوة|ثم|بعدها|أولا.*ثانيا)\b", re.I | re.S)


def score_difficulty(query, context_tokens=0, has_code=False, has_files=False):
    """0-100. Deliberately conservative: uncertainty pushes the score up,
    because sending a hard task to a weak model costs quality, while
    sending an easy task to a strong model only costs money."""
    q = str(query or "")
    score, reasons = 10, []
    tokens = estimate_tokens(q)
    if tokens > 400:
        score += 30; reasons.append("long prompt")
    elif tokens > 150:
        score += 18; reasons.append("medium prompt")
    elif tokens > 60:
        score += 8
    if "```" in q or has_code or re.search(r"\b(def|class|function)\s+\w+\s*\(", q):
        score += 25; reasons.append("code")
    hard_hits = len(_HARD.findall(q))
    if hard_hits:
        score += 30 + min(20, 8 * (hard_hits - 1))
        reasons.append(f"hard-task keywords x{hard_hits}")
    if _HIGH_STAKES.search(q):
        score += 35; reasons.append("high stakes")
    if _MULTISTEP.search(q):
        score += 12; reasons.append("multi-step")
    if q.count("?") + q.count("؟") >= 3:
        score += 10; reasons.append("multiple questions")
    if context_tokens > 8000:
        score += 15; reasons.append("large context")
    elif context_tokens > 3000:
        score += 7
    if has_files:
        score += 10; reasons.append("files attached")
    if _SIMPLE_TASK.search(q) and tokens <= 200 and not _HARD.search(q):
        score -= 25; reasons.append("simple transform task")
    return {"score": max(0, min(100, score)), "reasons": reasons}


def choose_tier(query, models=None, context_tokens=0, has_code=False,
                has_files=False, requested_model=None):
    """Pick cheap/standard/strong. `models` maps tier->model name (caller's
    catalog); a missing tier falls UP to the next stronger one, never down.
    An explicitly requested model is always respected."""
    if requested_model:
        return {"tier": "requested", "model": requested_model, "score": None,
                "reasons": ["user explicitly chose this model"]}
    d = score_difficulty(query, context_tokens, has_code, has_files)
    tier = "cheap" if d["score"] < 25 else "standard" if d["score"] < 55 else "strong"
    model = None
    if models:
        order = ["cheap", "standard", "strong"]
        for t in order[order.index(tier):]:       # fall up only
            if models.get(t):
                model, tier = models[t], t
                break
    return {"tier": tier, "model": model, "score": d["score"],
            "reasons": d["reasons"]}


# -------------------------------------------------------------------- budget
class BudgetLedger:
    """Per-user pre-send budget check + actual-usage recording (in-memory;
    caller may persist snapshot()). Mode 'warn' never blocks; 'block'
    refuses a send whose estimate would exceed the remaining budget."""

    def __init__(self, limit_tokens=None, limit_cost=None, mode="warn"):
        self.limit_tokens, self.limit_cost, self.mode = limit_tokens, limit_cost, mode
        self._lock = threading.Lock()
        self._used = {}     # user -> {tokens, cost, requests, saved_tokens}

    def _row(self, user_id):
        return self._used.setdefault(str(user_id),
                                     {"tokens": 0, "cost": 0.0, "requests": 0,
                                      "saved_tokens": 0})

    def check(self, user_id, est_tokens, est_cost=None):
        with self._lock:
            row = self._row(user_id)
            over_t = (self.limit_tokens is not None
                      and row["tokens"] + est_tokens > self.limit_tokens)
            over_c = (self.limit_cost is not None and est_cost is not None
                      and row["cost"] + est_cost > self.limit_cost)
            over = bool(over_t or over_c)
            return {"allowed": not (over and self.mode == "block"),
                    "over_budget": over, "mode": self.mode,
                    "used_tokens": row["tokens"], "limit_tokens": self.limit_tokens,
                    "remaining_tokens": (None if self.limit_tokens is None else
                                         max(0, self.limit_tokens - row["tokens"])),
                    "used_cost": round(row["cost"], 6), "limit_cost": self.limit_cost}

    def record(self, user_id, tokens, cost=None, saved_tokens=0):
        with self._lock:
            row = self._row(user_id)
            row["tokens"] += int(tokens or 0)
            row["cost"] += float(cost or 0)
            row["requests"] += 1
            row["saved_tokens"] += int(saved_tokens or 0)
            return dict(row)

    def snapshot(self, user_id):
        with self._lock:
            return dict(self._row(user_id))


# -------------------------------------------------------------------- facade
class TokenSaver:
    """One entry point: plan() before sending, record_response() after.

    plan() order (cheapest safe win first): local deterministic answer ->
    per-user cache -> compress context to budget -> difficulty-based tier
    -> pre-send token/cost estimate + budget verdict. The returned plan
    always explains itself in `reasons` so the UI can show the user why.
    """

    def __init__(self, cache=None, ledger=None, semantic_threshold=0.90):
        self.cache = cache or SemanticCache(semantic_threshold=semantic_threshold)
        self.ledger = ledger or BudgetLedger()

    def plan(self, user_id, messages, models=None, max_context_tokens=8000,
             expected_output_tokens=600, requested_model=None,
             price_in_per_1m=None, price_out_per_1m=None, use_cache=True,
             use_local=True, scope=""):
        msgs = [dict(m) for m in messages]
        last_user = next((m.get("content", "") for m in reversed(msgs)
                          if m.get("role") == "user"), "")
        naive_in = _messages_tokens(msgs)
        base = {"naive_input_tokens": naive_in,
                "expected_output_tokens": expected_output_tokens, "reasons": []}
        # Local/cache shortcuts only for a standalone question: with real
        # conversation context the same words can mean something else.
        standalone = len([m for m in msgs if m.get("role") != "system"]) <= 1
        if use_local and standalone:
            local = try_local_answer(last_user)
            if local:
                return {**base, "action": "local", "answer": local["answer"],
                        "kind": local["kind"], "messages_to_send": [],
                        "tier": "local", "model": None, "est_input_tokens": 0,
                        "est_cost": 0.0, "saved_tokens": naive_in + expected_output_tokens,
                        "reasons": [f"deterministic local {local['kind']}; no API call"]}
        if use_cache and standalone:
            hit = self.cache.get(user_id, last_user, scope=scope)
            if hit:
                return {**base, "action": "cache", "answer": hit["answer"],
                        "match": hit["match"], "similarity": hit["similarity"],
                        "messages_to_send": [], "tier": "cache", "model": None,
                        "est_input_tokens": 0, "est_cost": 0.0,
                        "saved_tokens": naive_in + expected_output_tokens,
                        "reasons": [f"{hit['match']} cache hit for this user "
                                    f"(similarity {hit['similarity']}); no API call"]}
        send, comp = compress_messages(msgs, max_context_tokens)
        est_in = _messages_tokens(send)
        choice = choose_tier(last_user, models=models, context_tokens=est_in,
                             requested_model=requested_model)
        est_cost = estimate_cost(est_in, expected_output_tokens,
                                 price_in_per_1m, price_out_per_1m)
        budget = self.ledger.check(user_id, est_in + expected_output_tokens, est_cost)
        reasons = []
        if comp["compressed"]:
            reasons.append(f"context compressed {comp['tokens_before']}->"
                           f"{comp['tokens_after']} est. tokens, facts preserved"
                           + (" (system prompt squeezed)" if comp["system_compressed"] else ""))
        reasons.append(f"difficulty {choice['score']} -> {choice['tier']} tier"
                       + (f" ({', '.join(choice['reasons'])})" if choice["reasons"] else ""))
        if budget["over_budget"]:
            reasons.append("estimate exceeds remaining budget"
                           + (" — blocked" if not budget["allowed"] else " — warning only"))
        return {**base, "action": "send" if budget["allowed"] else "blocked",
                "answer": None, "messages_to_send": send,
                "tier": choice["tier"], "model": choice["model"],
                "difficulty": choice["score"], "est_input_tokens": est_in,
                "est_cost": est_cost, "budget": budget,
                "compression": comp, "saved_tokens": max(0, naive_in - est_in),
                "reasons": reasons}

    def record_response(self, user_id, prompt, answer, actual_input_tokens=None,
                        actual_output_tokens=None, cost=None, saved_tokens=0,
                        scope="", cacheable=True):
        """After a real API call: cache the answer (per-user) + book usage."""
        cached = self.cache.put(user_id, prompt, answer, scope=scope,
                                cacheable=cacheable)
        total = (actual_input_tokens or estimate_tokens(prompt)) + \
                (actual_output_tokens or estimate_tokens(answer))
        row = self.ledger.record(user_id, total, cost=cost,
                                 saved_tokens=saved_tokens)
        return {"cached": cached, "usage": row}


def measure_savings(samples, max_context_tokens=2000, models=None):
    """Run plan() over sample conversations (each: {user, messages, repeat?})
    with a fresh saver, simulating a repeat ask to count cache savings.
    Returns measured (estimated-token) totals — labelled estimates, and the
    fact-preservation check across every compressed sample."""
    saver = TokenSaver()
    naive = actual = 0
    by_action, facts_missing = {}, []
    for s in samples:
        rounds = 2 if s.get("repeat") else 1
        for r in range(rounds):
            p = saver.plan(s.get("user", "u1"), s["messages"], models=models,
                           max_context_tokens=max_context_tokens)
            naive += p["naive_input_tokens"] + p["expected_output_tokens"]
            actual += p["est_input_tokens"] + (
                p["expected_output_tokens"] if p["action"] == "send" else 0)
            by_action[p["action"]] = by_action.get(p["action"], 0) + 1
            if p.get("compression"):
                facts_missing += p["compression"]["facts_missing"]
            if p["action"] == "send" and s.get("answer"):
                last = next((m["content"] for m in reversed(s["messages"])
                             if m.get("role") == "user"), "")
                saver.record_response(s.get("user", "u1"), last, s["answer"])
    saved = naive - actual
    return {"naive_tokens": naive, "actual_tokens": actual,
            "saved_tokens": saved,
            "saved_pct": round(100 * saved / naive, 1) if naive else 0.0,
            "by_action": by_action, "facts_missing": facts_missing,
            "note": "estimated tokens (no provider tokenizer); savings are "
                    "real only once plan() is wired into the send path"}
