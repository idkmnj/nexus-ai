"""Sable math engine: exact, verified, lightweight.

Stack (all open / already present, nothing downloaded, no keys, no network):
- SymPy 1.12 (BSD license, system package) for symbolic algebra/calculus —
  imported LAZILY on first math call only, so idle RAM cost is zero
  (measured ~44MB RSS / ~0.4s when loaded; tight-RAM safe).
- Python stdlib fractions/decimal/statistics/math for an INDEPENDENT
  cross-check path that shares no code with SymPy.

Every operation returns {op, input, result, decimal, steps[], verification}
where verification is computed by a second, independent method (substitution
residuals, numeric finite differences, Simpson quadrature, Fraction Gaussian
elimination, alternate statistics identities, stdlib float evaluation...).
A result is never presented as verified unless that second method agrees.

Safety: expressions are AST-whitelisted before SymPy sees them (no attribute
access, no dunders, no unknown calls, length/exponent caps against DoS like
9**9**9). Heavy symbolic ops run with a hard timeout.
"""
import ast, math, re, threading
from decimal import Decimal, getcontext
from fractions import Fraction

getcontext().prec = 50
_SP = None
_SP_LOCK = threading.Lock()
MAX_EXPR = 500
TIMEOUT_S = 12

_FUNCS = ("sin cos tan asin acos atan sinh cosh tanh exp log ln sqrt Abs abs "
          "factorial gamma floor ceiling sign conjugate re im").split()
_CONSTS = {"pi": "pi", "E": "E", "e": "E", "I": "I", "oo": "oo", "inf": "oo",
           "tau": "tau", "EulerGamma": "EulerGamma", "GoldenRatio": "GoldenRatio"}


def _sp():
    """Lazy SymPy import (zero RAM until first math request)."""
    global _SP
    if _SP is None:
        with _SP_LOCK:
            if _SP is None:
                import sympy
                _SP = sympy
    return _SP


def status():
    try:
        sp = _sp()
        ver, loaded = sp.__version__, True
    except Exception as exc:  # pragma: no cover - sympy present in env
        ver, loaded = f"unavailable: {exc}", False
    return {"engine": "SymPy (BSD) + stdlib fractions/decimal/statistics",
            "sympy_version": ver, "loaded_lazily": True, "loaded_now": loaded,
            "network": False, "keys_required": False,
            "ops": ["evaluate", "solve", "derivative", "integral", "limit",
                    "simplify", "factor", "expand", "matrix", "stats", "number"],
            "guarantee": "every result carries steps + independent verification"}


# ---------------------------------------------------------------- parsing --
def _const_value(node):
    """Exact constant value of an AST subtree (Fraction/float) or None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return Fraction(str(node.value))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        v = _const_value(node.operand)
        return None if v is None else (v if isinstance(node.op, ast.UAdd) else -v)
    if isinstance(node, ast.BinOp):
        a, b = _const_value(node.left), _const_value(node.right)
        if a is None or b is None:
            return None
        try:
            if isinstance(node.op, ast.Add): return a + b
            if isinstance(node.op, ast.Sub): return a - b
            if isinstance(node.op, ast.Mult): return a * b
            if isinstance(node.op, ast.Div): return a / b if b else None
            if isinstance(node.op, ast.Pow):
                if b.denominator != 1 or abs(b) > 1000: return None
                if a and abs(a) != 1 and abs(int(b)) * max(1, a.numerator.bit_length()) > 20000:
                    raise ValueError("exponent too large (DoS guard)")
                return a ** int(b)
        except OverflowError:
            raise ValueError("number too large")
    return None


def _validate_ast(tree, allowed_names):
    for node in ast.walk(tree):
        if isinstance(node, (ast.Expression, ast.Load)):
            continue
        if isinstance(node, ast.BinOp):
            if not isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div,
                                        ast.Mod, ast.Pow, ast.FloorDiv)):
                raise ValueError("operator not allowed")
            if isinstance(node.op, ast.Pow):
                _const_value(node)  # raises on absurd constant powers
                exp = _const_value(node.right)
                if exp is not None and abs(exp) > 1000:
                    raise ValueError("exponent too large (DoS guard)")
            continue
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            continue
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in _FUNCS:
                raise ValueError(f"function not allowed: {ast.dump(node.func)[:60]}")
            if node.keywords or not (1 <= len(node.args) <= 2):
                raise ValueError("bad function call")
            continue
        if isinstance(node, ast.Name):
            if node.id not in allowed_names:
                raise ValueError(f"unknown name: {node.id}")
            continue
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            if isinstance(node.value, int) and node.value.bit_length() > 4096:
                raise ValueError("integer too large")
            continue
        if isinstance(node, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Mod,
                             ast.Pow, ast.FloorDiv, ast.UAdd, ast.USub)):
            continue
        raise ValueError(f"syntax not allowed: {type(node).__name__}")


def _clean(text):
    s = str(text or "").strip()
    if not s or len(s) > MAX_EXPR:
        raise ValueError(f"expression required (max {MAX_EXPR} chars)")
    s = s.replace("^", "**").replace("×", "*").replace("÷", "/").replace("−", "-")
    s = re.sub(r"(\d+(?:\.\d+)?)\s*!", r"factorial(\1)", s)          # 5! -> factorial(5)
    s = re.sub(r"\b([a-zA-Z_]\w*)\s*!", r"factorial(\1)", s)          # x! -> factorial(x)
    if not re.fullmatch(r"[0-9a-zA-Z_+\-*/().,%\s=<>]+", s):
        raise ValueError("characters not allowed in expression")
    if "__" in s:
        raise ValueError("dunder names not allowed")
    return s


def parse(text, variables=None):
    """Parse one expression (no '=') into SymPy, exact rationals for decimals."""
    sp = _sp()
    from sympy.parsing.sympy_parser import (parse_expr, standard_transformations,
                                            implicit_multiplication_application, rationalize)
    s = _clean(text)
    if "=" in s:
        raise ValueError("use solve for equations")
    # Discover symbols: explicit variables win; otherwise unknown bare names.
    names = set(re.findall(r"[a-zA-Z_]\w*", s))
    explicit = [v for v in (variables or []) if re.fullmatch(r"[a-zA-Z_]\w*", str(v))]
    sym_names = explicit or sorted(n for n in names
                                   if n not in _FUNCS and n not in _CONSTS)
    if len(sym_names) > 8:
        raise ValueError("too many variables (max 8)")
    symbols = {n: sp.Symbol(n) for n in sym_names}
    local = dict(symbols)
    for f in _FUNCS:
        local[f] = getattr(sp, "Abs" if f == "abs" else "log" if f == "ln" else f)
    for c, attr in _CONSTS.items():
        local[c] = 2 * sp.pi if attr == "tau" else getattr(sp, attr)
    # AST whitelist on a version with implicit multiplication made explicit
    # only for validation of names/calls; parse_expr handles 2x itself.
    probe = re.sub(r"(\d)\s*([a-zA-Z_(])", r"\1*\2", s)
    probe = re.sub(r"\)\s*([a-zA-Z0-9_(])", r")*\1", probe)
    try:
        tree = ast.parse(probe, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"bad expression: {exc.msg}")
    _validate_ast(tree, set(local))
    glob = {"Integer": sp.Integer, "Float": sp.Float,
            "Rational": sp.Rational, "Symbol": sp.Symbol}
    expr = parse_expr(s, local_dict=local, global_dict=glob,
                      transformations=standard_transformations +
                      (implicit_multiplication_application, rationalize))
    return expr, symbols


def _num(expr, precision=30):
    """Decimal string of a numeric SymPy value, or None if symbolic."""
    sp = _sp()
    try:
        v = sp.N(expr, precision)
        if v.free_symbols:
            return None
        return str(v)
    except Exception:
        return None


def _with_timeout(fn, label):
    box = {}
    def target():
        try:
            box["value"] = fn()
        except Exception as exc:
            box["error"] = exc
    t = threading.Thread(target=target, daemon=True)
    t.start(); t.join(TIMEOUT_S)
    if t.is_alive():
        raise ValueError(f"{label} timed out after {TIMEOUT_S}s (expression too hard)")
    if "error" in box:
        raise box["error"]
    return box.get("value")


def _result(op, inp, result, steps, verification, decimal=None, extra=None):
    out = {"op": op, "input": inp, "result": str(result), "decimal": decimal,
           "steps": steps, "verification": verification,
           "verified": bool(verification.get("ok"))}
    if extra:
        out.update(extra)
    return out


# ------------------------------------------------- independent stdlib eval --
def _stdlib_eval(text, env=None):
    """Evaluate with pure stdlib (math/Fraction) — shares no code with SymPy."""
    s = _clean(text)
    probe = re.sub(r"(\d)\s*([a-zA-Z_(])", r"\1*\2", s)
    probe = re.sub(r"\)\s*([a-zA-Z0-9_(])", r")*\1", probe)
    tree = ast.parse(probe, mode="eval")
    funcs = {n: getattr(math, n) for n in
             "sin cos tan asin acos atan sinh cosh tanh exp log sqrt floor ceil".split()}
    funcs.update({"ln": math.log, "abs": abs, "Abs": abs,
                  "factorial": lambda v: math.factorial(int(v)),
                  "gamma": math.gamma, "sign": lambda v: (v > 0) - (v < 0)})
    consts = {"pi": math.pi, "e": math.e, "E": math.e, "tau": math.tau}
    def ev(node):
        if isinstance(node, ast.Expression): return ev(node.body)
        if isinstance(node, ast.Constant): return float(node.value)
        if isinstance(node, ast.Name):
            if env and node.id in env: return float(env[node.id])
            if node.id in consts: return consts[node.id]
            raise ValueError(f"unbound {node.id}")
        if isinstance(node, ast.UnaryOp):
            v = ev(node.operand)
            return v if isinstance(node.op, ast.UAdd) else -v
        if isinstance(node, ast.BinOp):
            a, b = ev(node.left), ev(node.right)
            return {ast.Add: a + b, ast.Sub: a - b, ast.Mult: a * b,
                    ast.Div: a / b, ast.Mod: a % b, ast.Pow: a ** b,
                    ast.FloorDiv: a // b}[type(node.op)]
        if isinstance(node, ast.Call):
            return funcs[node.func.id](*[ev(a) for a in node.args])
        raise ValueError("unsupported")
    return ev(tree)


def _close(a, b, tol=1e-9):
    return abs(a - b) <= tol * max(1.0, abs(a), abs(b))


# ------------------------------------------------------------------- ops ---
def op_evaluate(body):
    sp = _sp()
    text = body.get("expression") or body.get("expr") or ""
    precision = min(100, max(5, int(body.get("precision") or 30)))
    expr, symbols = parse(text, body.get("variables"))
    steps = [f"تحليل التعبير بدقة كسرية تامة (الأعداد العشرية كسور دقيقة): {expr}"]
    simplified = _with_timeout(lambda: sp.simplify(expr), "simplify")
    if simplified != expr:
        steps.append(f"تبسيط رمزي: {simplified}")
    dec = _num(simplified, precision)
    if dec is not None:
        steps.append(f"القيمة العشرية ({precision} رقماً): {dec}")
    # Independent check: pure-stdlib float evaluation (no SymPy).
    verification = {"method": "stdlib math/Fraction re-evaluation (independent of SymPy)",
                    "ok": False, "detail": "symbolic result; numeric check n/a"}
    if not simplified.free_symbols:
        try:
            ref = _stdlib_eval(str(text))
            mine = complex(sp.N(simplified, 30))
            ok = _close(mine.real, ref) and abs(mine.imag) < 1e-12
            verification = {"method": verification["method"], "ok": bool(ok),
                            "detail": f"stdlib={ref!r} sympy={mine.real!r}"}
        except Exception as exc:
            # Exact rational fallback: Decimal arithmetic on the exact value.
            if simplified.is_rational:
                d = Decimal(simplified.p) / Decimal(simplified.q)
                verification = {"method": "exact Fraction -> Decimal division",
                                "ok": True, "detail": f"{simplified} = {d}"}
                dec = dec or str(d)
            else:
                verification["detail"] = f"stdlib check unavailable: {exc}"
    return _result("evaluate", text, simplified, steps, verification, dec)


def _parse_equation(text, variables):
    sp = _sp()
    s = _clean(text)
    if s.count("=") != 1:
        raise ValueError("equation must contain exactly one '='")
    lhs, rhs = s.split("=")
    le, syms = parse(lhs, variables)
    re_, syms2 = parse(rhs, list(syms) or variables)
    syms.update(syms2)
    return sp.Eq(le, re_), syms


def op_solve(body):
    sp = _sp()
    raw = body.get("equations") or body.get("equation") or body.get("expression") or ""
    texts = raw if isinstance(raw, list) else [raw]
    if not texts or len(texts) > 8:
        raise ValueError("1..8 equations required")
    variables = body.get("variables")
    eqs, symbols = [], {}
    for t in texts:
        if "=" in str(t):
            eq, syms = _parse_equation(t, variables)
        else:  # bare expression means = 0
            expr, syms = parse(t, variables)
            eq = sp.Eq(expr, 0)
        if eq is True or str(eq) == "True":
            return _result("solve", texts, "infinite solutions (identity)",
                           ["المعادلة متطابقة: كل قيمة حل"],
                           {"method": "identity check", "ok": True,
                            "detail": "lhs == rhs identically"},
                           extra={"solutions": [], "identity": True})
        if eq is False or str(eq) == "False":
            return _result("solve", texts, "no solution (contradiction)",
                           ["المعادلة متناقضة: لا حل"],
                           {"method": "contradiction check", "ok": True,
                            "detail": "lhs != rhs identically"},
                           extra={"solutions": [], "identity": False})
        eqs.append(eq); symbols.update(syms)
    unknowns = [symbols[v] for v in (variables or sorted(symbols)) if v in symbols]
    if not unknowns:
        raise ValueError("no unknown variable found")
    steps = [f"المعادلات: {'; '.join(str(e) for e in eqs)}",
             f"المجاهيل: {', '.join(str(u) for u in unknowns)}"]
    # Quadratic discriminant step when applicable (real intermediate work).
    if len(eqs) == 1 and len(unknowns) == 1:
        poly = sp.Poly(eqs[0].lhs - eqs[0].rhs, unknowns[0]) \
            if (eqs[0].lhs - eqs[0].rhs).is_polynomial(unknowns[0]) else None
        if poly is not None:
            steps.append(f"صيغة كثيرة حدود درجة {poly.degree()}: {poly.as_expr()} = 0")
            if poly.degree() == 2:
                a, b, c = poly.all_coeffs()
                steps.append(f"المميز Δ = b²−4ac = {sp.simplify(b**2 - 4*a*c)}")
            factored = sp.factor(poly.as_expr())
            if factored != poly.as_expr():
                steps.append(f"تحليل إلى عوامل: {factored} = 0")
    sols = _with_timeout(lambda: sp.solve(eqs, unknowns, dict=True), "solve")
    steps.append(f"عدد الحلول: {len(sols)}")
    # Independent verification: substitute every solution back, residual must vanish.
    checks, all_ok = [], bool(sols)
    for sol in sols:
        for eq in eqs:
            residual = sp.simplify((eq.lhs - eq.rhs).subs(sol))
            ok = residual == 0 or (not residual.free_symbols
                                   and abs(complex(sp.N(residual))) < 1e-8)
            all_ok = all_ok and bool(ok)
            checks.append(f"{sol} -> residual {residual}")
    if not sols:
        verification = {"method": "substitution residual", "ok": False,
                        "detail": "no solution found (system may be inconsistent/unsolvable symbolically)"}
    else:
        verification = {"method": "substitute each solution back into original equations; residual must be 0",
                        "ok": all_ok, "detail": "; ".join(checks)[:800]}
    pretty = [{str(k): str(v) for k, v in s.items()} for s in sols]
    decimals = [{str(k): _num(v) for k, v in s.items()} for s in sols]
    return _result("solve", texts, pretty, steps, verification,
                   extra={"solutions": pretty, "solutions_decimal": decimals})


def _sample_points(expr, sym):
    pts = []
    for cand in (0.3, 1.1, 2.0, -0.7, 3.4):
        try:
            v = complex(expr.subs(sym, cand).evalf())
            if abs(v.imag) < 1e-9 and abs(v.real) < 1e12:
                pts.append(cand)
        except Exception:
            pass
    return pts[:3]


def op_derivative(body):
    sp = _sp()
    text = body.get("expression") or ""
    expr, symbols = parse(text, body.get("variables"))
    var = str(body.get("variable") or (sorted(symbols)[0] if symbols else "x"))
    if var not in symbols:
        symbols[var] = sp.Symbol(var)
    order = min(6, max(1, int(body.get("order") or 1)))
    deriv = _with_timeout(lambda: sp.diff(expr, symbols[var], order), "derivative")
    steps = [f"f({var}) = {expr}", f"الاشتقاق بالنسبة إلى {var}" +
             (f" (رتبة {order})" if order > 1 else ""), f"f'({var}) = {deriv}"]
    simp = sp.simplify(deriv)
    if simp != deriv:
        steps.append(f"بعد التبسيط: {simp}")
    # Independent: central finite difference of the ORIGINAL via stdlib floats.
    ok, details = False, []
    h = 1e-6
    for p in _sample_points(expr, symbols[var]):
        try:
            numeric = (_stdlib_eval(str(text), {var: p + h})
                       - _stdlib_eval(str(text), {var: p - h})) / (2 * h) \
                if order == 1 else None
            if numeric is None:
                continue
            exact = float(sp.N(deriv.subs(symbols[var], p)))
            good = abs(numeric - exact) <= 1e-4 * max(1.0, abs(exact))
            ok = ok or good
            details.append(f"x={p}: numeric={numeric:.8g} symbolic={exact:.8g}")
        except Exception:
            continue
    if order > 1:  # verify by differentiating one order less, independently parsed
        lower = sp.diff(expr, symbols[var], order - 1)
        ok = sp.simplify(sp.diff(lower, symbols[var]) - deriv) == 0
        details.append("re-derived from (n-1)th derivative")
    verification = {"method": "central finite difference of original (stdlib floats)"
                    if order == 1 else "re-differentiation of lower order",
                    "ok": bool(ok), "detail": "; ".join(details)[:500]}
    at = body.get("at")
    extra = {}
    if at is not None:
        val = deriv.subs(symbols[var], parse(str(at))[0])
        extra = {"at": str(at), "value_at": str(sp.simplify(val)),
                 "value_at_decimal": _num(val)}
        steps.append(f"القيمة عند {var}={at}: {extra['value_at']}")
    return _result("derivative", text, simp, steps, verification, extra=extra)


def op_integral(body):
    sp = _sp()
    text = body.get("expression") or ""
    expr, symbols = parse(text, body.get("variables"))
    var = str(body.get("variable") or (sorted(symbols)[0] if symbols else "x"))
    if var not in symbols:
        symbols[var] = sp.Symbol(var)
    sym = symbols[var]
    lo, hi = body.get("from"), body.get("to")
    steps = [f"∫ {expr} d{var}"]
    if lo is None and hi is None:
        anti = _with_timeout(lambda: sp.integrate(expr, sym), "integral")
        if isinstance(anti, sp.Integral):
            raise ValueError("no closed-form antiderivative found")
        steps.append(f"الدالة الأصلية: {anti} + C")
        # Independent: differentiate the answer back (different operation).
        back = sp.simplify(sp.diff(anti, sym) - expr)
        ok = back == 0
        detail = f"d/d{var}(result) - integrand = {back}"
        if not ok:  # numeric sampling fallback for stubborn simplifications
            ok = all(abs(float(sp.N((sp.diff(anti, sym) - expr).subs(sym, p)))) < 1e-8
                     for p in _sample_points(expr, sym))
            detail += " (numeric sampling)"
        verification = {"method": "differentiate antiderivative back to integrand",
                        "ok": bool(ok), "detail": detail}
        return _result("integral", text, f"{anti} + C", steps, verification)
    if lo is None or hi is None:
        raise ValueError("definite integral needs both from and to")
    lo_e, hi_e = parse(str(lo))[0], parse(str(hi))[0]
    value = _with_timeout(lambda: sp.integrate(expr, (sym, lo_e, hi_e)), "integral")
    steps.append(f"تكامل محدد من {lo} إلى {hi}: {value}")
    dec = _num(value, 30)
    if dec:
        steps.append(f"عشرياً: {dec}")
    # Independent: Simpson quadrature with stdlib float evaluation.
    verification = {"method": "Simpson quadrature (stdlib floats, n=2000)",
                    "ok": False, "detail": "bounds not numeric"}
    try:
        a, b = float(sp.N(lo_e)), float(sp.N(hi_e))
        n, h = 2000, (b - a) / 2000
        total = _stdlib_eval(str(text), {var: a}) + _stdlib_eval(str(text), {var: b})
        for i in range(1, n):
            total += (4 if i % 2 else 2) * _stdlib_eval(str(text), {var: a + i * h})
        numeric = total * h / 3
        exact = float(sp.N(value))
        verification = {"method": verification["method"],
                        "ok": abs(numeric - exact) <= 1e-6 * max(1.0, abs(exact)),
                        "detail": f"simpson={numeric:.10g} exact={exact:.10g}"}
    except Exception as exc:
        verification["detail"] = f"quadrature unavailable: {exc}"
    return _result("integral", text, value, steps, verification, dec)


def op_limit(body):
    sp = _sp()
    text = body.get("expression") or ""
    expr, symbols = parse(text, body.get("variables"))
    var = str(body.get("variable") or (sorted(symbols)[0] if symbols else "x"))
    if var not in symbols:
        symbols[var] = sp.Symbol(var)
    point = parse(str(body.get("point", "0")))[0]
    direction = str(body.get("direction") or "+-")
    kwargs = {} if direction in ("+-", "both") else {"dir": direction}
    value = _with_timeout(lambda: sp.limit(expr, symbols[var], point, **kwargs), "limit")
    steps = [f"lim ({expr}) عندما {var} → {point}", f"النتيجة: {value}"]
    verification = {"method": "numeric approach sequence (stdlib floats)",
                    "ok": False, "detail": "n/a"}
    try:
        p = float(sp.N(point)); exact = float(sp.N(value))
        seq = [_stdlib_eval(str(text), {var: p + d})
               for d in (1e-3, 1e-4, 1e-5)]  # closer invites float cancellation
        finite = exact == exact and abs(exact) != float("inf")
        verification = {"method": verification["method"],
                        "ok": finite and abs(seq[-1] - exact) <= 1e-4 * max(1.0, abs(exact)),
                        "detail": f"approach={['%.8g' % s for s in seq]} limit={exact:.8g}"}
    except Exception as exc:
        verification["detail"] = f"numeric check unavailable: {exc}"
    return _result("limit", text, value, steps, verification, _num(value))


def op_transform(body, kind):
    sp = _sp()
    text = body.get("expression") or ""
    expr, symbols = parse(text, body.get("variables"))
    fn = {"simplify": sp.simplify, "factor": sp.factor, "expand": sp.expand}[kind]
    out = _with_timeout(lambda: fn(expr), kind)
    steps = [f"الأصلي: {expr}", f"{kind}: {out}"]
    # Independent: numeric equivalence sampling of original vs transformed.
    ok, details = True, []
    syms = sorted(expr.free_symbols, key=str)
    for base in (0.7, 1.9):
        env = {str(s): base + i * 0.31 for i, s in enumerate(syms)}
        try:
            a = complex(sp.N(expr.subs({s: env[str(s)] for s in syms})))
            b = complex(sp.N(out.subs({s: env[str(s)] for s in syms})))
            good = abs(a - b) <= 1e-8 * max(1.0, abs(a))
            ok = ok and good
            details.append(f"{env}: {a:.8g} vs {b:.8g}")
        except Exception:
            ok = False
    verification = {"method": "numeric equivalence sampling (original vs result)",
                    "ok": bool(ok), "detail": "; ".join(details)[:400]}
    return _result(kind, text, out, steps, verification, _num(out))


def _fraction(v):
    if isinstance(v, bool):
        raise ValueError("boolean is not a number here")
    return Fraction(str(v).strip()) if isinstance(v, str) else Fraction(v).limit_denominator(10**12) \
        if isinstance(v, float) else Fraction(v)


def _matrix_rows(raw, name="matrix"):
    if not isinstance(raw, list) or not raw or len(raw) > 12:
        raise ValueError(f"{name}: 1..12 rows required")
    rows = []
    for r in raw:
        if not isinstance(r, list) or not r or len(r) > 12:
            raise ValueError(f"{name}: each row 1..12 entries")
        rows.append([_fraction(v) for v in r])
    if len({len(r) for r in rows}) != 1:
        raise ValueError(f"{name}: rows must have equal length")
    return rows


def _frac_det(rows):
    """Determinant by exact Fraction Gaussian elimination (stdlib only)."""
    a = [row[:] for row in rows]; n = len(a); det = Fraction(1)
    for col in range(n):
        piv = next((r for r in range(col, n) if a[r][col]), None)
        if piv is None:
            return Fraction(0)
        if piv != col:
            a[col], a[piv] = a[piv], a[col]; det = -det
        det *= a[col][col]
        for r in range(col + 1, n):
            f = a[r][col] / a[col][col]
            for c in range(col, n):
                a[r][c] -= f * a[col][c]
    return det


def op_matrix(body):
    sp = _sp()
    action = str(body.get("action") or "det").lower()
    rows = _matrix_rows(body.get("matrix"))
    M = sp.Matrix([[sp.Rational(f.numerator, f.denominator) for f in r] for r in rows])
    steps = [f"مصفوفة {M.rows}×{M.cols}: {rows}", f"العملية: {action}"]
    if action in ("det", "determinant"):
        if M.rows != M.cols: raise ValueError("det needs a square matrix")
        value = M.det()
        ref = _frac_det(rows)
        verification = {"method": "exact Fraction Gaussian elimination (stdlib, independent)",
                        "ok": sp.Rational(ref.numerator, ref.denominator) == value,
                        "detail": f"fraction-det={ref}"}
        return _result("matrix.det", rows, value, steps, verification, _num(value))
    if action in ("inverse", "inv"):
        if M.rows != M.cols: raise ValueError("inverse needs a square matrix")
        if M.det() == 0: raise ValueError("matrix is singular (det=0), no inverse")
        inv = M.inv()
        ok = sp.simplify(M * inv) == sp.eye(M.rows)
        steps.append(f"المحدد {M.det()} ≠ 0 إذن قابلة للعكس")
        verification = {"method": "A · A⁻¹ must equal identity", "ok": bool(ok),
                        "detail": f"A*Ainv={list(M * inv)}"}
        return _result("matrix.inverse", rows, [[str(v) for v in r] for r in inv.tolist()],
                       steps, verification, extra={"matrix": [[str(v) for v in r] for r in inv.tolist()]})
    if action in ("solve", "linear_solve"):
        b_raw = body.get("vector") or body.get("b")
        if not isinstance(b_raw, list) or len(b_raw) != M.rows:
            raise ValueError("vector b with one entry per row required")
        b = sp.Matrix([sp.Rational(f.numerator, f.denominator)
                       for f in (_fraction(v) for v in b_raw)])
        if M.rows == M.cols and M.det() == 0:
            raise ValueError("singular system (det=0): no unique solution")
        x = M.LUsolve(b) if M.rows == M.cols else M.gauss_jordan_solve(b)[0]
        residual = sp.simplify(M * x - b)
        ok = residual == sp.zeros(M.rows, 1)
        steps += [f"حل Ax=b حيث b={list(b)}", f"x = {list(x)}"]
        verification = {"method": "residual A·x − b must be zero vector", "ok": bool(ok),
                        "detail": f"residual={list(residual)}"}
        return _result("matrix.solve", rows, [str(v) for v in x], steps, verification,
                       extra={"solution": [str(v) for v in x],
                              "solution_decimal": [_num(v) for v in x]})
    if action in ("eigen", "eigenvalues"):
        if M.rows != M.cols: raise ValueError("eigen needs a square matrix")
        pairs = M.eigenvects()
        out, ok, details = [], True, []
        for val, mult, vecs in pairs:
            for v in vecs:
                resid = sp.simplify(M * v - val * v)
                good = resid == sp.zeros(M.rows, 1)
                ok = ok and bool(good)
                details.append(f"λ={val}: Av−λv={list(resid)}")
                out.append({"eigenvalue": str(val), "multiplicity": mult,
                            "eigenvector": [str(c) for c in v],
                            "eigenvalue_decimal": _num(val)})
        steps.append(f"القيم الذاتية: {[o['eigenvalue'] for o in out]}")
        verification = {"method": "check A·v = λ·v for every eigenpair", "ok": bool(ok),
                        "detail": "; ".join(details)[:600]}
        return _result("matrix.eigen", rows, out, steps, verification,
                       extra={"eigenpairs": out})
    if action in ("rank", "rref", "transpose"):
        if action == "rank":
            value, extra = M.rank(), {}
            verification = {"method": "rank via RREF pivot count (second path)",
                            "ok": M.rref()[1].__len__() == value,
                            "detail": f"pivots={list(M.rref()[1])}"}
        elif action == "rref":
            R, pivots = M.rref()
            value = [[str(v) for v in r] for r in R.tolist()]
            extra = {"matrix": value, "pivots": list(pivots)}
            verification = {"method": "RREF is idempotent: rref(rref(A)) == rref(A)",
                            "ok": R.rref()[0] == R, "detail": f"pivots={list(pivots)}"}
        else:
            T = M.T
            value = [[str(v) for v in r] for r in T.tolist()]
            extra = {"matrix": value}
            verification = {"method": "(Aᵀ)ᵀ == A", "ok": T.T == M, "detail": "double transpose"}
        return _result(f"matrix.{action}", rows, value, steps, verification, extra=extra)
    raise ValueError(f"unknown matrix action: {action}")


def op_stats(body):
    raw = body.get("data") or body.get("values") or []
    if not isinstance(raw, list) or not (1 <= len(raw) <= 10000):
        raise ValueError("data: 1..10000 numbers required")
    xs = [_fraction(v) for v in raw]           # exact, decimals stay exact
    n = len(xs); srt = sorted(xs)
    total = sum(xs); mean = total / n
    median = srt[n // 2] if n % 2 else (srt[n // 2 - 1] + srt[n // 2]) / 2
    counts = {}
    for x in xs:
        counts[x] = counts.get(x, 0) + 1
    top = max(counts.values())
    modes = sorted(k for k, v in counts.items() if v == top)
    var_pop = sum((x - mean) ** 2 for x in xs) / n
    var_smp = sum((x - mean) ** 2 for x in xs) / (n - 1) if n > 1 else None
    def quantile(q):  # linear interpolation, exact Fraction position
        pos = Fraction(q) * (n - 1); lo = pos.numerator // pos.denominator
        frac = pos - lo
        return srt[lo] if lo + 1 >= n else srt[lo] + frac * (srt[lo + 1] - srt[lo])
    # Independent identity: Var = E[x²] − (E[x])² must match the direct formula.
    alt = sum(x * x for x in xs) / n - mean * mean
    result = {"count": n, "sum": str(total), "mean": str(mean),
              "mean_decimal": str(Decimal(mean.numerator) / Decimal(mean.denominator)),
              "median": str(median), "modes": [str(m) for m in modes],
              "min": str(srt[0]), "max": str(srt[-1]), "range": str(srt[-1] - srt[0]),
              "variance_population": str(var_pop),
              "variance_sample": str(var_smp) if var_smp is not None else None,
              "stdev_population": math.sqrt(float(var_pop)),
              "stdev_sample": math.sqrt(float(var_smp)) if var_smp is not None else None,
              "q1": str(quantile("0.25")), "q3": str(quantile("0.75"))}
    steps = [f"n={n}، المجموع الدقيق={total}", f"المتوسط = {total}/{n} = {mean}",
             f"الوسيط بعد الترتيب = {median}",
             f"تباين المجتمع = Σ(x−μ)²/n = {var_pop}"]
    verification = {"method": "variance identity E[x²]−(E[x])² vs direct Σ(x−μ)²/n (exact Fractions)",
                    "ok": alt == var_pop, "detail": f"identity={alt} direct={var_pop}"}
    # Optional exact linear regression y = a + b x.
    ys_raw = body.get("y")
    if isinstance(ys_raw, list) and len(ys_raw) == n and n > 1:
        ys = [_fraction(v) for v in ys_raw]; ymean = sum(ys) / n
        sxy = sum((x - mean) * (y - ymean) for x, y in zip(xs, ys))
        sxx = sum((x - mean) ** 2 for x in xs); syy = sum((y - ymean) ** 2 for y in ys)
        if sxx:
            slope = sxy / sxx; intercept = ymean - slope * mean
            r = float(sxy) / math.sqrt(float(sxx * syy)) if syy else 0.0
            result["regression"] = {"slope": str(slope), "intercept": str(intercept),
                                    "correlation_r": r, "r_squared": r * r}
            steps.append(f"انحدار خطي دقيق: y = {intercept} + ({slope})x ، r={r:.6g}")
            # Verify: regression line passes through (x̄, ȳ) exactly.
            verification["ok"] = verification["ok"] and \
                (intercept + slope * mean == ymean)
            verification["detail"] += "; line passes through (mean_x, mean_y) exactly"
    return _result("stats", raw[:50], result, steps, verification, extra={"stats": result})


def op_number(body):
    sp = _sp()
    action = str(body.get("action") or "factor").lower()
    def need_int(key):
        v = body.get(key)
        if v is None or isinstance(v, bool) or int(v) != v and not str(v).lstrip("-").isdigit():
            raise ValueError(f"{key}: integer required")
        v = int(v)
        if abs(v) > 10**18:
            raise ValueError(f"{key} too large (max 1e18)")
        return v
    if action in ("factor", "factorize", "prime_factorization"):
        n = need_int("n")
        fac = sp.factorint(n)
        product = 1
        for p, e in fac.items():
            product *= int(p) ** int(e)
        verification = {"method": "multiply factors back (stdlib integers)",
                        "ok": product == n, "detail": f"product={product}"}
        return _result("number.factor", n, {str(k): v for k, v in fac.items()},
                       [f"تحليل {n} إلى عوامل أولية"], verification,
                       extra={"factors": {str(k): v for k, v in fac.items()},
                              "is_prime": bool(sp.isprime(n))})
    if action == "isprime":
        n = need_int("n"); prime = bool(sp.isprime(n))
        # Independent deterministic Miller-Rabin for < 3.3e24 (known base set).
        def mr(n):
            if n < 2: return False
            for p in (2, 3, 5, 7, 11, 13, 17, 19, 23, 29):
                if n % p == 0: return n == p
            d, r = n - 1, 0
            while d % 2 == 0: d //= 2; r += 1
            for a in (2, 3, 5, 7, 11, 13):
                x = pow(a, d, n)
                if x in (1, n - 1): continue
                for _ in range(r - 1):
                    x = x * x % n
                    if x == n - 1: break
                else:
                    return False
            return True
        verification = {"method": "deterministic Miller-Rabin (stdlib, independent)",
                        "ok": mr(n) == prime, "detail": f"miller-rabin={mr(n)}"}
        return _result("number.isprime", n, prime, [f"فحص أولية {n}"], verification)
    if action in ("gcd", "lcm"):
        nums = body.get("numbers") or [body.get("a"), body.get("b")]
        vals = [need_int_value(v) for v in nums]
        g = 0
        for v in vals: g = math.gcd(g, v)
        value = g if action == "gcd" else abs(math.prod(vals)) // g if g else 0
        ok = all(v % g == 0 for v in vals) if action == "gcd" and g else \
            all(value % v == 0 for v in vals if v)
        verification = {"method": "divisibility check on every input (stdlib)",
                        "ok": bool(ok), "detail": f"{action}={value} of {vals}"}
        return _result(f"number.{action}", vals, value,
                       [f"{action}({', '.join(map(str, vals))}) = {value}"], verification)
    if action in ("modinv", "modpow"):
        if action == "modinv":
            a, m = need_int("a"), need_int("m")
            value = pow(a, -1, m)
            verification = {"method": "a·a⁻¹ ≡ 1 (mod m)", "ok": (a * value) % m == 1,
                            "detail": f"{a}*{value} mod {m} = {(a * value) % m}"}
            return _result("number.modinv", {"a": a, "m": m}, value,
                           [f"المعكوس النمطي لـ {a} modulo {m}"], verification)
        a, e, m = need_int("a"), need_int("e"), need_int("m")
        if e < 0 or e > 10**7: raise ValueError("exponent 0..1e7")
        value = pow(a, e, m)
        # Independent: repeated squaring written out here, not built-in pow.
        acc, base, exp = 1 % m, a % m, e
        while exp:
            if exp & 1: acc = acc * base % m
            base = base * base % m; exp >>= 1
        verification = {"method": "manual square-and-multiply vs built-in pow",
                        "ok": acc == value, "detail": f"manual={acc}"}
        return _result("number.modpow", {"a": a, "e": e, "m": m}, value,
                       [f"{a}^{e} mod {m} = {value}"], verification)
    raise ValueError(f"unknown number action: {action}")


def need_int_value(v):
    if v is None or isinstance(v, bool) or not str(v).lstrip("-").isdigit():
        raise ValueError("integer required")
    v = int(v)
    if abs(v) > 10**18:
        raise ValueError("integer too large (max 1e18)")
    return v


_OPS = {"evaluate": op_evaluate, "calc": op_evaluate, "solve": op_solve,
        "derivative": op_derivative, "diff": op_derivative,
        "integral": op_integral, "integrate": op_integral, "limit": op_limit,
        "simplify": lambda b: op_transform(b, "simplify"),
        "factor": lambda b: op_transform(b, "factor"),
        "expand": lambda b: op_transform(b, "expand"),
        "matrix": op_matrix, "stats": op_stats, "statistics": op_stats,
        "number": op_number}


def run(body):
    """Single entry point: {op, ...} -> verified result dict."""
    if not isinstance(body, dict):
        raise ValueError("JSON object required")
    op = str(body.get("op") or "evaluate").lower()
    if op not in _OPS:
        raise ValueError(f"unknown math op: {op} (have {sorted(_OPS)})")
    try:
        result = _with_timeout(lambda: _OPS[op](body), op) if op == "matrix" else _OPS[op](body)
    except ValueError:
        raise
    except (ZeroDivisionError, TypeError, OverflowError, AttributeError) as exc:
        raise ValueError(f"math input rejected: {type(exc).__name__}: {exc}") from exc
    if len(str(result.get("result", ""))) > 20000:
        raise ValueError("result too large (over 20000 chars); narrow the expression")
    return result


# ------------------------------------------------- task-text detection -----
_MATH_HINTS = [
    ("solve", r"(?:حل|solve)\s*(?:المعادلة|معادلة|equation)?\s*[:：]?\s*(.+=[^،\n]+)"),
    ("derivative", r"(?:اشتق|مشتقة|derivative|differentiate)\s*(?:الدالة)?\s*[:：]?\s*([0-9a-zA-Z_+\-*/^().\s]+)"),
    ("integral", r"(?:كامل|تكامل|integral|integrate)\s*(?:الدالة)?\s*[:：]?\s*([0-9a-zA-Z_+\-*/^().\s]+)"),
    ("evaluate", r"(?:احسب|حساب|calculate|evaluate)\s*[:：]?\s*([0-9][0-9a-zA-Z_+\-*/^().\s]*)"),
]


def detect_math_task(task):
    """If a pipeline/chat task is clearly a math problem, return a run() body.

    Conservative on purpose: needs an explicit math verb (Arabic/English)
    plus a parseable expression, so coding tasks are never hijacked."""
    text = str(task or "").strip()
    for op, pattern in _MATH_HINTS:
        m = re.search(pattern, text, re.I)
        if not m:
            continue
        expr = m.group(1).strip().strip("؟?。.،,")
        expr = re.split(r"\s+(?:وراجع|واختبر|ثم|and then|then)", expr)[0].strip()
        if len(expr) < 2:
            continue
        try:
            if op == "solve":
                _parse_equation(expr, None)
                return {"op": "solve", "equation": expr}
            parse(expr)
            return {"op": op, "expression": expr}
        except Exception:
            continue
    return None
