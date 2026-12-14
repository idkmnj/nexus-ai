"""Learning batch tools for Sable agents: original, pure stdlib, deterministic.

Math learning, website/app/UI building, game design, and human planning
calculators. Every tool takes one dict, rejects unknown/missing keys, bools,
NaN/infinity and out-of-bound values with a clear ValueError, and returns
exact fractions/strings where float rounding would hide the true value,
plus an independent ``verified`` identity check wherever one exists.

No network, no exec/eval, no filesystem, no keys, no randomness, no clock:
dates and times are always supplied by the caller. This module is not wired
into server.py/catalog yet; LEARNING_TOOLS is the registry a later wiring
step can import (same shape as FIELD_TOOLS/DEEP_TOOLS: name -> (desc, fn)).
"""
import json
import math
import re
import unicodedata
from collections import deque
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from fractions import Fraction

MAX_TEXT = 50_000


# ---------------------------------------------------------------- validation
def _check(a, allowed, required=()):
    if not isinstance(a, dict):
        raise ValueError("arguments must be an object")
    unknown = sorted(set(a) - set(allowed))
    if unknown:
        raise ValueError(f"unknown argument(s): {', '.join(map(str, unknown))}")
    missing = [k for k in required if a.get(k) is None]
    if missing:
        raise ValueError(f"missing required argument(s): {', '.join(missing)}")
    return a


def _dec(a, key, lo=None, hi=None, default=None):
    """Exact Decimal from int/float/numeric-string; bool/NaN/inf rejected."""
    v = a.get(key)
    if v is None:
        if default is not None:
            return Decimal(str(default))
        raise ValueError(f"{key} is required")
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        raise ValueError(f"{key} must be a number")
    if isinstance(v, str) and (len(v) > 64 or not v.strip()):
        raise ValueError(f"{key} must be a number")
    try:
        d = Decimal(str(v).strip())
    except (InvalidOperation, ValueError):
        raise ValueError(f"{key} must be a number")
    if not d.is_finite():
        raise ValueError(f"{key} must be finite")
    if lo is not None and d < Decimal(str(lo)):
        raise ValueError(f"{key} must be >= {lo}")
    if hi is not None and d > Decimal(str(hi)):
        raise ValueError(f"{key} must be <= {hi}")
    return d


def _frac(a, key, lo=None, hi=None, default=None):
    v = a.get(key)
    if isinstance(v, str) and "/" in v:  # exact fraction text, e.g. "-3/4"
        m = re.fullmatch(r"\s*([+-]?\d{1,13})\s*/\s*([+-]?\d{1,13})\s*", v)
        if not m or int(m.group(2)) == 0:
            raise ValueError(f"{key} must be a number or fraction like 3/4")
        fr = Fraction(int(m.group(1)), int(m.group(2)))
        if lo is not None and fr < Fraction(str(lo)):
            raise ValueError(f"{key} must be >= {lo}")
        if hi is not None and fr > Fraction(str(hi)):
            raise ValueError(f"{key} must be <= {hi}")
        return fr
    return Fraction(_dec(a, key, lo, hi, default))


def _int(a, key, lo=None, hi=None, default=None):
    d = _dec(a, key, lo, hi, default)
    if d != d.to_integral_value():
        raise ValueError(f"{key} must be an integer")
    return int(d)


def _text(a, key, max_len=MAX_TEXT, required=True):
    v = a.get(key)
    if v is None:
        if required:
            raise ValueError(f"{key} is required")
        return None
    if not isinstance(v, str):
        raise ValueError(f"{key} must be text")
    if len(v) > max_len:
        raise ValueError(f"{key} too large (max {max_len} chars)")
    return v


def _list(a, key, min_len=1, max_len=100):
    v = a.get(key)
    if not isinstance(v, list):
        raise ValueError(f"{key} must be a list")
    if not min_len <= len(v) <= max_len:
        raise ValueError(f"{key} must have {min_len}..{max_len} items")
    return v


def _num_list(values, key, lo, hi, integer=False):
    out = []
    for i, v in enumerate(values):
        holder = {"v": v}
        try:
            out.append(_int(holder, "v", lo, hi) if integer
                       else _frac(holder, "v", lo, hi))
        except ValueError as exc:
            raise ValueError(f"{key}[{i}]: {exc}") from None
    return out


def _bool(a, key, default=False):
    v = a.get(key, default)
    if not isinstance(v, bool):
        raise ValueError(f"{key} must be true or false")
    return v


def _fs(fr):
    """Fraction -> '3' or '-7/4' (exact, JSON-safe)."""
    fr = Fraction(fr)
    return str(fr.numerator) if fr.denominator == 1 else \
        f"{fr.numerator}/{fr.denominator}"


def _close(x, y, tol=1e-9):
    return abs(x - y) <= tol * max(1.0, abs(x), abs(y))


def _date(a, key):
    text = _text(a, key, 10).strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise ValueError(f"{key} must be a date YYYY-MM-DD")
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ValueError(f"{key} is not a real calendar date") from None


# ---------------------------------------------------------------- math learning
def linear_system_2x2(a):
    """Solve a1x+b1y=c1, a2x+b2y=c2 exactly (Cramer), classify degenerate."""
    _check(a, {"a1", "b1", "c1", "a2", "b2", "c2"},
           ("a1", "b1", "c1", "a2", "b2", "c2"))
    a1, b1, c1, a2, b2, c2 = (_frac(a, k, -10**6, 10**6)
                              for k in ("a1", "b1", "c1", "a2", "b2", "c2"))
    det = a1 * b2 - a2 * b1
    eq = lambda p, q, r: (f"{_fs(p)}x + {_fs(q)}y = {_fs(r)}"  # noqa: E731
                          .replace("+ -", "- "))
    base = {"determinant": _fs(det),
            "equations": [eq(a1, b1, c1), eq(a2, b2, c2)]}
    if det != 0:
        x = (c1 * b2 - c2 * b1) / det
        y = (a1 * c2 - a2 * c1) / det
        return {**base, "kind": "unique", "x": float(x), "y": float(y),
                "x_fraction": _fs(x), "y_fraction": _fs(y),
                "steps": ["det = a1*b2 - a2*b1 != 0, so exactly one solution",
                          "x = (c1*b2 - c2*b1)/det", "y = (a1*c2 - a2*c1)/det"],
                "verified": a1 * x + b1 * y == c1 and a2 * x + b2 * y == c2}
    # det == 0: parallel/coincident lines, or a degenerate 0 = c row.
    for aa, bb, cc in ((a1, b1, c1), (a2, b2, c2)):
        if aa == 0 and bb == 0 and cc != 0:
            return {**base, "kind": "no_solution", "x": None, "y": None,
                    "steps": ["an equation reads 0 = non-zero: impossible"],
                    "verified": True}
    consistent = (a1 * c2 == a2 * c1) and (b1 * c2 == b2 * c1)
    kind = "infinite_solutions" if consistent else "no_solution"
    return {**base, "kind": kind, "x": None, "y": None,
            "steps": ["det = 0: lines are parallel or the same line",
                      "same line (proportional incl. constants)"
                      if consistent else "parallel distinct lines: never meet"],
            "verified": True}


def prime_factorization(a):
    """Exact factorization (n<=10^12), divisor count/sum, Euler totient."""
    _check(a, {"n"}, ("n",))
    n = _int(a, "n", 2, 10**12)
    m, factors = n, []
    for p in (2, 3):
        if m % p == 0:
            count = 0
            while m % p == 0:
                m //= p
                count += 1
            factors.append((p, count))
    p = 5
    while p * p <= m:  # 6k+-1 wheel: every prime > 3 has this form
        for q in (p, p + 2):
            if q * q > m:
                break
            if m % q == 0:
                count = 0
                while m % q == 0:
                    m //= q
                    count += 1
                factors.append((q, count))
        p += 6
    if m > 1:
        factors.append((m, 1))
    divisor_count = math.prod(c + 1 for _, c in factors)
    divisor_sum = math.prod((p ** (c + 1) - 1) // (p - 1) for p, c in factors)
    totient = n
    for p, _ in factors:
        totient = totient // p * (p - 1)
    return {"n": str(n),
            "factors": [{"prime": str(p), "exponent": c} for p, c in factors],
            "factorization": " * ".join(
                str(p) if c == 1 else f"{p}^{c}" for p, c in factors),
            "is_prime": len(factors) == 1 and factors[0][1] == 1,
            "divisor_count": divisor_count, "divisor_sum": str(divisor_sum),
            "euler_totient": str(totient),
            "verified": math.prod(p ** c for p, c in factors) == n}


def gcd_lcm_list(a):
    """GCD/LCM of 2..20 integers; LCM capped so output stays usable."""
    _check(a, {"numbers"}, ("numbers",))
    nums = _num_list(_list(a, "numbers", 2, 20), "numbers",
                     -10**12, 10**12, integer=True)
    if all(v == 0 for v in nums):
        raise ValueError("gcd of all zeros is undefined")
    g = 0
    for v in nums:
        g = math.gcd(g, v)
    if any(v == 0 for v in nums):
        lcm = 0
    else:
        lcm = 1
        for v in nums:
            lcm = lcm // math.gcd(lcm, v) * abs(v)
            if lcm > 10**36:
                raise ValueError("lcm would exceed 10^36; use smaller numbers")
    return {"numbers": [str(v) for v in nums], "gcd": str(g), "lcm": str(lcm),
            "pairwise_coprime": all(
                math.gcd(nums[i], nums[j]) == 1
                for i in range(len(nums)) for j in range(i + 1, len(nums))),
            "verified": all(v % g == 0 for v in nums) and
                        (lcm == 0 or all(lcm % v == 0 for v in nums if v))}


def polynomial_tools(a):
    """Evaluate a polynomial exactly; derivative/integral coefficients."""
    _check(a, {"coefficients", "x"}, ("coefficients", "x"))
    coeffs = _num_list(_list(a, "coefficients", 1, 21), "coefficients",
                       -10**6, 10**6)
    x = _frac(a, "x", -10**4, 10**4)
    while len(coeffs) > 1 and coeffs[0] == 0:
        coeffs.pop(0)
    degree = len(coeffs) - 1
    value = Fraction(0)
    for c in coeffs:  # Horner: exact with Fractions
        value = value * x + c
    derivative = [c * (degree - i) for i, c in enumerate(coeffs[:-1])] or [Fraction(0)]
    integral = [c / (degree - i + 1) for i, c in enumerate(coeffs)] + [Fraction(0)]
    # Independent check: differentiating the integral returns the original.
    back = [c * (len(integral) - 1 - i) for i, c in enumerate(integral[:-1])]
    return {"degree": degree if coeffs != [0] else None,
            "coefficients": [_fs(c) for c in coeffs],
            "x": _fs(x), "value": float(value), "value_fraction": _fs(value),
            "derivative_coefficients": [_fs(c) for c in derivative],
            "integral_coefficients": [_fs(c) for c in integral],
            "note": "coefficients are highest-degree first; integral constant = 0",
            "verified": back == coeffs}


def coordinate_geometry(a):
    """Distance, midpoint, slope and exact line through two points."""
    _check(a, {"x1", "y1", "x2", "y2"}, ("x1", "y1", "x2", "y2"))
    x1, y1, x2, y2 = (_frac(a, k, -10**6, 10**6)
                      for k in ("x1", "y1", "x2", "y2"))
    dx, dy = x2 - x1, y2 - y1
    if dx == 0 and dy == 0:
        raise ValueError("points are identical; no unique line")
    # General form A x + B y = C with coprime integers, canonical sign.
    A, B = dy, -dx
    C = A * x1 + B * y1
    scale = math.lcm(A.denominator, B.denominator, C.denominator)
    A, B, C = int(A * scale), int(B * scale), int(C * scale)
    g = math.gcd(math.gcd(abs(A), abs(B)), abs(C)) or 1
    A, B, C = A // g, B // g, C // g
    if A < 0 or (A == 0 and B < 0):
        A, B, C = -A, -B, -C
    distance = math.hypot(float(dx), float(dy))
    return {"distance": distance,
            "midpoint": {"x": _fs((x1 + x2) / 2), "y": _fs((y1 + y2) / 2)},
            "slope": _fs(dy / dx) if dx else None,
            "slope_kind": "vertical" if dx == 0 else
                          "horizontal" if dy == 0 else "sloped",
            "line_general_form": f"{A}x + {B}y = {C}".replace("+ -", "- "),
            "angle_deg": math.degrees(math.atan2(float(dy), float(dx))),
            "verified": A * x1 + B * y1 == C and A * x2 + B * y2 == C}


def circle_geometry(a):
    """Radius/diameter/circumference/area from any one; optional sector."""
    _check(a, {"radius", "diameter", "circumference", "area", "angle_deg"})
    given = [k for k in ("radius", "diameter", "circumference", "area")
             if a.get(k) is not None]
    if len(given) != 1:
        raise ValueError("give exactly one of radius, diameter, "
                         "circumference, area")
    key = given[0]
    v = float(_dec(a, key, "0.000000001", 10**18 if key == "area" else 10**9))
    r = {"radius": v, "diameter": v / 2, "circumference": v / (2 * math.pi),
         "area": math.sqrt(v / math.pi)}[key]
    out = {"radius": r, "diameter": 2 * r, "circumference": 2 * math.pi * r,
           "area": math.pi * r * r, "given": key}
    if a.get("angle_deg") is not None:
        angle = float(_dec(a, "angle_deg", 0, 360))
        out.update({"angle_deg": angle,
                    "arc_length": 2 * math.pi * r * angle / 360,
                    "sector_area": math.pi * r * r * angle / 360})
    out["verified"] = _close(out["area"], math.pi * r * r) and \
        _close(out["circumference"], math.pi * out["diameter"])
    return out


_EXACT_TRIG = {  # reference angle -> (|sin|, |cos|) as exact strings
    0: ("0", "1"), 30: ("1/2", "sqrt(3)/2"), 45: ("sqrt(2)/2", "sqrt(2)/2"),
    60: ("sqrt(3)/2", "1/2"), 90: ("1", "0")}


def unit_circle_angle(a):
    """Normalize an angle; quadrant, reference angle, sin/cos/tan, exact pi."""
    _check(a, {"angle_deg"}, ("angle_deg",))
    angle = _frac(a, "angle_deg", -36000, 36000)
    norm = angle % 360
    ref = norm if norm <= 90 else 180 - norm if norm <= 180 else \
        norm - 180 if norm <= 270 else 360 - norm
    if norm % 90 == 0:
        place = f"axis_{int(norm)}deg"
    else:
        place = f"quadrant_{int(norm // 90) + 1}"
    rad = math.radians(float(norm))
    sin_v, cos_v = math.sin(rad), math.cos(rad)
    pi_coeff = norm / 180
    exact_sin = exact_cos = None
    if ref.denominator == 1 and int(ref) in _EXACT_TRIG:
        s_mag, c_mag = _EXACT_TRIG[int(ref)]
        s_sign = "-" if 180 < norm < 360 and s_mag != "0" else ""
        c_sign = "-" if 90 < norm < 270 and c_mag != "0" else ""
        exact_sin, exact_cos = s_sign + s_mag, c_sign + c_mag
    return {"angle_deg": _fs(angle), "normalized_deg": _fs(norm),
            "radians": rad,
            "radians_exact": "0" if pi_coeff == 0 else
                             "pi" if pi_coeff == 1 else
                             f"{_fs(pi_coeff)}*pi" if pi_coeff.denominator != 1
                             else f"{pi_coeff.numerator}*pi",
            "place": place, "reference_angle_deg": _fs(ref),
            "sin": sin_v, "cos": cos_v,
            "tan": None if abs(cos_v) < 1e-12 else sin_v / cos_v,
            "exact_sin": exact_sin, "exact_cos": exact_cos,
            "verified": _close(sin_v ** 2 + cos_v ** 2, 1.0)}


# ---------------------------------------------------------------- web / app / UI
def _hex_rgb(text):
    m = re.fullmatch(r"#([0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})",
                     text.strip())
    if not m:
        raise ValueError("hex must look like #RGB, #RGBA, #RRGGBB or #RRGGBBAA")
    h = m.group(1)
    if len(h) in (3, 4):
        h = "".join(c * 2 for c in h)
    rgb = tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    alpha = int(h[6:8], 16) / 255 if len(h) == 8 else 1.0
    return rgb, alpha


def css_color_palette(a):
    """Hex -> RGB/HSL/alpha plus even tints (to white) and shades (to black)."""
    _check(a, {"hex", "steps"}, ("hex",))
    (r, g, b), alpha = _hex_rgb(_text(a, "hex", 9))
    steps = _int(a, "steps", 1, 10, default=5)
    rf, gf, bf = r / 255, g / 255, b / 255
    hi, lo = max(rf, gf, bf), min(rf, gf, bf)
    light = (hi + lo) / 2
    if hi == lo:
        hue = sat = 0.0
    else:
        d = hi - lo
        sat = d / (2 - hi - lo) if light > 0.5 else d / (hi + lo)
        hue = 60 * (((gf - bf) / d) % 6 if hi == rf else
                    (bf - rf) / d + 2 if hi == gf else (rf - gf) / d + 4)
    def mix(target, t):
        return "#" + "".join(
            f"{round(c + (target - c) * t):02X}" for c in (r, g, b))
    fractions = [i / (steps + 1) for i in range(1, steps + 1)]
    return {"hex": f"#{r:02X}{g:02X}{b:02X}",
            "rgb": {"r": r, "g": g, "b": b}, "alpha": round(alpha, 4),
            "css_rgb": f"rgb({r} {g} {b})" if alpha == 1 else
                       f"rgb({r} {g} {b} / {alpha:.3f})",
            "hsl": {"h_deg": round(hue % 360, 2),
                    "s_percent": round(sat * 100, 2),
                    "l_percent": round(light * 100, 2)},
            "tints": [mix(255, t) for t in fractions],
            "shades": [mix(0, t) for t in fractions],
            "verified": _hex_rgb(f"#{r:02X}{g:02X}{b:02X}")[0] == (r, g, b)}


def _fmt_num(v, places=4):
    text = f"{v:.{places}f}".rstrip("0").rstrip(".")
    return text if text not in ("-0", "") else "0"


def fluid_clamp_css(a):
    """CSS clamp() that scales a size linearly between two viewports."""
    _check(a, {"min_size_px", "max_size_px", "min_viewport_px",
               "max_viewport_px", "root_px"},
           ("min_size_px", "max_size_px", "min_viewport_px", "max_viewport_px"))
    min_s = float(_dec(a, "min_size_px", "0.01", 1000))
    max_s = float(_dec(a, "max_size_px", "0.01", 1000))
    min_v = float(_dec(a, "min_viewport_px", 1, 100000))
    max_v = float(_dec(a, "max_viewport_px", 1, 100000))
    root = float(_dec(a, "root_px", 1, 100, default=16))
    if min_s > max_s:
        raise ValueError("min_size_px must be <= max_size_px")
    if min_v >= max_v:
        raise ValueError("min_viewport_px must be < max_viewport_px")
    slope = (max_s - min_s) / (max_v - min_v)        # px per px of viewport
    intercept_px = min_s - slope * min_v
    preferred = f"{_fmt_num(intercept_px / root)}rem + {_fmt_num(slope * 100)}vw"
    css = (f"clamp({_fmt_num(min_s / root)}rem, {preferred}, "
           f"{_fmt_num(max_s / root)}rem)")
    at = lambda vw: intercept_px + slope * vw  # noqa: E731
    return {"css": css, "slope_px_per_px": slope,
            "intercept_px": intercept_px, "root_px": root,
            "size_at_min_viewport_px": at(min_v),
            "size_at_max_viewport_px": at(max_v),
            "verified": _close(at(min_v), min_s) and _close(at(max_v), max_s)}


def aspect_ratio_fit(a):
    """Simplify a ratio; fit (contain/cover) it into an optional box."""
    _check(a, {"width", "height", "box_width", "box_height", "mode"},
           ("width", "height"))
    w = _frac(a, "width", "0.000001", 10**6)
    h = _frac(a, "height", "0.000001", 10**6)
    mode = str(a.get("mode") or "contain").lower()
    if mode not in ("contain", "cover"):
        raise ValueError("mode must be contain or cover")
    scale = math.lcm(w.denominator, h.denominator)
    wi, hi = int(w * scale), int(h * scale)
    g = math.gcd(wi, hi)
    out = {"ratio": f"{wi // g}:{hi // g}", "ratio_value": float(w / h),
           "orientation": "landscape" if w > h else
                          "portrait" if w < h else "square"}
    has_box = a.get("box_width") is not None or a.get("box_height") is not None
    if has_box:
        if a.get("box_width") is None or a.get("box_height") is None:
            raise ValueError("box_width and box_height must come together")
        bw = float(_dec(a, "box_width", "0.000001", 10**6))
        bh = float(_dec(a, "box_height", "0.000001", 10**6))
        s = min(bw / float(w), bh / float(h)) if mode == "contain" \
            else max(bw / float(w), bh / float(h))
        fw, fh = float(w) * s, float(h) * s
        out.update({"mode": mode, "scale": s, "fitted_width": fw,
                    "fitted_height": fh,
                    "box_fill_percent": 100 * min(fw, bw) * min(fh, bh) / (bw * bh)})
        out["verified"] = _close(fw / fh, float(w / h))
    else:
        if a.get("mode") is not None:
            raise ValueError("mode needs box_width and box_height")
        out["verified"] = (wi // g) * h == (hi // g) * w
    return out


def grid_layout_calc(a):
    """Column width / rows / total height for a fixed-column grid."""
    _check(a, {"container_width", "columns", "gap_px", "item_count",
               "row_height"},
           ("container_width", "columns", "item_count"))
    width = _frac(a, "container_width", "0.01", 100000)
    columns = _int(a, "columns", 1, 100)
    gap = _frac(a, "gap_px", 0, 1000, default=0)
    items = _int(a, "item_count", 1, 100000)
    column = (width - gap * (columns - 1)) / columns
    if column <= 0:
        raise ValueError("gaps leave no room: reduce columns or gap_px")
    rows = -(-items // columns)
    out = {"column_width": float(column), "column_width_fraction": _fs(column),
           "rows": rows, "last_row_items": items - (rows - 1) * columns,
           "total_gap_width": float(gap * (columns - 1))}
    if a.get("row_height") is not None:
        rh = _frac(a, "row_height", "0.01", 100000)
        out["total_height"] = float(rh * rows + gap * (rows - 1))
    out["verified"] = column * columns + gap * (columns - 1) == width
    return out


def slug_case_convert(a):
    """Phrase -> slug/snake/camel/Pascal/CONSTANT/title (Unicode-aware)."""
    _check(a, {"text"}, ("text",))
    text = _text(a, "text", 200)
    if not any(c.isalnum() for c in text):
        raise ValueError("text must contain at least one letter or digit")
    # Split camelCase humps, then any non-alphanumeric run.
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    words = [w for w in re.split(r"[^\w]+", spaced, flags=re.UNICODE) if w]
    words = [w.strip("_") for w in words if w.strip("_")]
    if not words:
        raise ValueError("text must contain at least one letter or digit")
    lower = []
    for w in words:  # fold accents for identifiers: café -> cafe
        folded = "".join(c for c in unicodedata.normalize("NFKD", w)
                         if not unicodedata.combining(c))
        lower.append((folded or w).lower())
    slug = "-".join(lower)
    cap = lambda w: w[:1].upper() + w[1:]  # noqa: E731
    return {"words": lower, "slug": slug, "kebab_case": slug,
            "snake_case": "_".join(lower),
            "camel_case": lower[0] + "".join(cap(w) for w in lower[1:]),
            "pascal_case": "".join(cap(w) for w in lower),
            "constant_case": "_".join(w.upper() for w in lower),
            "title_case": " ".join(cap(w) for w in lower),
            "verified": bool(re.fullmatch(r"[^\W_]+(-[^\W_]+)*", slug,
                                          flags=re.UNICODE))}


def _json_shape(value, depth, counter):
    counter[0] += 1
    if counter[0] > 10_000:
        raise ValueError("JSON has more than 10000 values; too large to infer")
    if depth > 100:
        raise ValueError("JSON nested deeper than 100 levels")
    if value is None:
        return {"type": "null"}
    if isinstance(value, bool):
        return {"type": "boolean"}
    if isinstance(value, int):
        return {"type": "integer"}
    if isinstance(value, float):
        return {"type": "number"}
    if isinstance(value, str):
        return {"type": "string", "max_length": len(value)}
    if isinstance(value, list):
        kinds = {}
        for item in value:
            kind = ("null" if item is None else "boolean"
                    if isinstance(item, bool) else "integer"
                    if isinstance(item, int) else "number"
                    if isinstance(item, float) else "string"
                    if isinstance(item, str) else "array"
                    if isinstance(item, list) else "object")
            kinds[kind] = kinds.get(kind, 0) + 1
        shape = {"type": "array", "length": len(value),
                 "element_type_counts": kinds}
        if value:
            shape["element_shape"] = _json_shape(value[0], depth + 1, counter)
            for item in value[1:]:  # still walk: node cap must see everything
                _json_shape(item, depth + 1, counter)
        return shape
    return {"type": "object",
            "keys": {k: _json_shape(v, depth + 1, counter)
                     for k, v in value.items()}}


def json_shape_infer(a):
    """Infer a compact type shape from JSON text (for building parsers/UIs)."""
    _check(a, {"text"}, ("text",))
    text = _text(a, "text", MAX_TEXT)
    try:
        value = json.loads(text)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ValueError(f"invalid JSON: {exc}") from None
    counter = [0]
    shape = _json_shape(value, 0, counter)
    return {"shape": shape, "value_count": counter[0],
            "top_level_type": shape["type"], "verified": counter[0] >= 1}


_SEMVER = re.compile(
    r"v?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-((?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*)"
    r"(?:\.(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*))*))?"
    r"(?:\+([0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*))?")


def _parse_semver(text, key):
    if not isinstance(text, str) or len(text) > 100:
        raise ValueError(f"{key} must be a version like 1.2.3")
    m = _SEMVER.fullmatch(text.strip())
    if not m:
        raise ValueError(f"{key} is not valid semantic versioning "
                         "(want MAJOR.MINOR.PATCH, no leading zeros)")
    major, minor, patch = (int(m.group(i)) for i in (1, 2, 3))
    if max(major, minor, patch) > 10**9:
        raise ValueError(f"{key} version numbers too large")
    pre = m.group(4).split(".") if m.group(4) else []
    return major, minor, patch, pre, m.group(5) or ""


def _semver_key(parsed):
    major, minor, patch, pre, _build = parsed
    # Semver precedence: a prerelease sorts before the release; numeric
    # identifiers compare numerically and before alphanumeric ones.
    pre_key = (1,) if not pre else (0, tuple(
        (0, int(p), "") if p.isdigit() else (1, 0, p) for p in pre))
    return (major, minor, patch, pre_key)


def semver_tools(a):
    """Parse/compare/bump semantic versions (build metadata ignored in order)."""
    _check(a, {"version", "compare_to", "bump"}, ("version",))
    parsed = _parse_semver(a.get("version"), "version")
    major, minor, patch, pre, build = parsed
    normalized = f"{major}.{minor}.{patch}" + \
        (("-" + ".".join(pre)) if pre else "") + (("+" + build) if build else "")
    out = {"version": normalized, "major": major, "minor": minor,
           "patch": patch, "prerelease": pre, "build": build or None,
           "is_prerelease": bool(pre)}
    if a.get("compare_to") is not None:
        other = _parse_semver(a.get("compare_to"), "compare_to")
        mine, theirs = _semver_key(parsed), _semver_key(other)
        out["comparison"] = (mine > theirs) - (mine < theirs)
        out["relation"] = ("newer" if mine > theirs else
                           "older" if mine < theirs else "same_precedence")
    if a.get("bump") is not None:
        bump = str(a["bump"]).lower()
        if bump not in ("major", "minor", "patch"):
            raise ValueError("bump must be major, minor or patch")
        bumped = {"major": (major + 1, 0, 0), "minor": (major, minor + 1, 0),
                  "patch": (major, minor, patch + 1)}[bump]
        out["bumped"] = ".".join(map(str, bumped))
        out["bump_note"] = "bumping clears prerelease and build metadata"
    out["verified"] = _parse_semver(normalized, "version") == parsed
    return out


# ---------------------------------------------------------------- games
def dice_distribution(a):
    """Exact NdS sum distribution (DP counts), mean/variance, target odds."""
    _check(a, {"dice", "sides", "target"}, ("dice", "sides"))
    dice = _int(a, "dice", 1, 20)
    sides = _int(a, "sides", 2, 100)
    if dice * (sides - 1) + 1 > 1001:
        raise ValueError("distribution would exceed 1001 sums; "
                         "reduce dice or sides")
    counts = {0: 1}
    for _ in range(dice):
        nxt = {}
        for total, count in counts.items():
            for face in range(1, sides + 1):
                nxt[total + face] = nxt.get(total + face, 0) + count
        counts = nxt
    outcomes = sides ** dice
    mean = Fraction(dice * (sides + 1), 2)
    variance = Fraction(dice * (sides * sides - 1), 12)
    out = {"dice": dice, "sides": sides, "min_sum": dice,
           "max_sum": dice * sides, "total_outcomes": str(outcomes),
           "mean": _fs(mean), "variance": _fs(variance),
           "standard_deviation": math.sqrt(float(variance)),
           "distribution": [
               {"sum": s, "count": str(c),
                "probability": c / outcomes}
               for s, c in sorted(counts.items())]}
    if a.get("target") is not None:
        target = _int(a, "target", dice, dice * sides)
        exact = Fraction(counts[target], outcomes)
        at_least = Fraction(sum(c for s, c in counts.items() if s >= target),
                            outcomes)
        out.update({"target": target,
                    "probability_exact": float(exact),
                    "probability_exact_fraction": _fs(exact),
                    "probability_at_least": float(at_least),
                    "probability_at_least_fraction": _fs(at_least),
                    "probability_at_most_fraction":
                        _fs(Fraction(sum(c for s, c in counts.items()
                                         if s <= target), outcomes))})
    out["verified"] = sum(counts.values()) == outcomes
    return out


def grid_shortest_path(a):
    """BFS shortest 4-direction path on a tile map ('#', '.', one S, one G)."""
    _check(a, {"grid"}, ("grid",))
    rows = _list(a, "grid", 1, 50)
    if any(not isinstance(r, str) or not 1 <= len(r) <= 50 for r in rows):
        raise ValueError("grid rows must be text of 1..50 chars")
    width = len(rows[0])
    if any(len(r) != width for r in rows):
        raise ValueError("grid rows must all have the same length")
    start = goal = None
    for y, row in enumerate(rows):
        for x, cell in enumerate(row):
            if cell not in "#.SG":
                raise ValueError("grid cells must be '#', '.', 'S' or 'G'")
            if cell == "S":
                if start:
                    raise ValueError("grid must contain exactly one S")
                start = (x, y)
            if cell == "G":
                if goal:
                    raise ValueError("grid must contain exactly one G")
                goal = (x, y)
    if not start or not goal:
        raise ValueError("grid must contain exactly one S and one G")
    prev = {start: None}
    queue = deque([start])
    while queue:
        x, y = queue.popleft()
        if (x, y) == goal:
            break
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nxt = (x + dx, y + dy)
            if (0 <= nxt[0] < width and 0 <= nxt[1] < len(rows)
                    and rows[nxt[1]][nxt[0]] != "#" and nxt not in prev):
                prev[nxt] = (x, y)
                queue.append(nxt)
    if goal not in prev:
        return {"reachable": False, "steps": None, "path": [], "moves": "",
                "visited_cells": len(prev), "verified": True}
    path, node = [], goal
    while node is not None:
        path.append(node)
        node = prev[node]
    path.reverse()
    moves = "".join({(1, 0): "R", (-1, 0): "L", (0, 1): "D", (0, -1): "U"}[
        (path[i + 1][0] - path[i][0], path[i + 1][1] - path[i][1])]
        for i in range(len(path) - 1))
    return {"reachable": True, "steps": len(path) - 1,
            "path": [{"x": x, "y": y} for x, y in path], "moves": moves,
            "visited_cells": len(prev),
            "verified": path[0] == start and path[-1] == goal and
                        all(rows[y][x] != "#" for x, y in path)}


def xp_level_curve(a):
    """XP curve: advancing from level L costs round(base_xp * L**exponent)."""
    _check(a, {"base_xp", "exponent", "level", "total_xp"},
           ("base_xp", "exponent", "level"))
    base = float(_dec(a, "base_xp", "0.01", 10**9))
    exponent = float(_dec(a, "exponent", 0, 4))
    level = _int(a, "level", 1, 10000)

    def advance(lv):
        return max(1, round(base * lv ** exponent))

    cumulative = sum(advance(lv) for lv in range(1, level))
    out = {"level": level, "xp_to_advance_from_level": advance(level),
           "cumulative_xp_to_reach_level": cumulative,
           "formula": "advance(L) = round(base_xp * L**exponent)"}
    if a.get("total_xp") is not None:
        total = _int(a, "total_xp", 0, 10**18)
        current, spent = 1, 0
        while current < 100000 and spent + advance(current) <= total:
            spent += advance(current)
            current += 1
        if spent + advance(current) <= total:
            raise ValueError("total_xp exceeds level 100000 on this curve")
        into, need = total - spent, advance(current)
        out.update({"current_level": current, "xp_into_level": into,
                    "xp_needed_for_next_level": need - into,
                    "progress_percent": 100 * into / need})
    out["verified"] = cumulative == sum(
        advance(lv) for lv in range(1, level))
    return out


def _box(a, key):
    box = a.get(key)
    if not isinstance(box, dict):
        raise ValueError(f"{key} must be an object with x, y, width, height")
    _check(box, {"x", "y", "width", "height"}, ("x", "y", "width", "height"))
    x = _frac(box, "x", -10**6, 10**6)
    y = _frac(box, "y", -10**6, 10**6)
    w = _frac(box, "width", "0.000001", 10**6)
    h = _frac(box, "height", "0.000001", 10**6)
    return x, y, w, h


def aabb_collision(a):
    """Axis-aligned box overlap + smallest move that separates box b."""
    _check(a, {"a", "b"}, ("a", "b"))
    ax, ay, aw, ah = _box(a, "a")
    bx, by, bw, bh = _box(a, "b")
    overlap_x = min(ax + aw, bx + bw) - max(ax, bx)
    overlap_y = min(ay + ah, by + bh) - max(ay, by)
    colliding = overlap_x > 0 and overlap_y > 0  # touching edges: no overlap
    mtv_x = mtv_y = Fraction(0)
    if colliding:
        if overlap_x <= overlap_y:
            mtv_x = overlap_x if (bx + bw / 2) >= (ax + aw / 2) else -overlap_x
        else:
            mtv_y = overlap_y if (by + bh / 2) >= (ay + ah / 2) else -overlap_y
    # Verify: after moving b by the MTV the boxes at most touch.
    moved_x = min(ax + aw, bx + mtv_x + bw) - max(ax, bx + mtv_x)
    moved_y = min(ay + ah, by + mtv_y + bh) - max(ay, by + mtv_y)
    return {"colliding": colliding,
            "overlap_x": _fs(max(overlap_x, Fraction(0))),
            "overlap_y": _fs(max(overlap_y, Fraction(0))),
            "overlap_area": _fs(max(overlap_x, Fraction(0)) *
                                max(overlap_y, Fraction(0))),
            "gap_x": _fs(max(-overlap_x, Fraction(0))),
            "gap_y": _fs(max(-overlap_y, Fraction(0))),
            "move_b_by": {"x": _fs(mtv_x), "y": _fs(mtv_y)},
            "note": "touching edges count as not colliding",
            "verified": not (moved_x > 0 and moved_y > 0)}


# ---------------------------------------------------------------- human planning
def spaced_repetition_sm2(a):
    """SM-2 review schedule from recall grades 0..5 (learning aid)."""
    _check(a, {"grades", "start_date", "initial_ease"},
           ("grades", "start_date"))
    grades = _num_list(_list(a, "grades", 1, 100), "grades", 0, 5,
                       integer=True)
    day = _date(a, "start_date")
    ease = float(_dec(a, "initial_ease", "1.3", 3, default="2.5"))
    repetitions, interval, schedule = 0, 0, []
    for i, grade in enumerate(grades, 1):
        if grade < 3:
            repetitions, interval = 0, 1
        else:
            repetitions += 1
            interval = 1 if repetitions == 1 else 6 if repetitions == 2 \
                else round(interval * ease)
        capped = interval > 36500
        interval = min(interval, 36500)
        ease = max(1.3, ease + 0.1 - (5 - grade) *
                   (0.08 + (5 - grade) * 0.02))
        try:
            day = day + timedelta(days=interval)
        except OverflowError:
            raise ValueError("schedule runs past year 9999") from None
        schedule.append({"review": i, "grade": grade,
                         "interval_days": interval,
                         "interval_capped": capped,
                         "due_date": day.isoformat(),
                         "ease_after": round(ease, 4),
                         "repetitions": repetitions})
    return {"schedule": schedule, "next_due_date": schedule[-1]["due_date"],
            "final_ease": round(ease, 4),
            "note": "SM-2 estimate; adjust to how recall actually feels",
            "verified": all(s["interval_days"] >= 1 for s in schedule)}


def time_block_plan(a):
    """Lay tasks + breaks on a clock from a start time (HH:MM)."""
    _check(a, {"start_time", "tasks", "break_minutes", "available_minutes"},
           ("start_time", "tasks"))
    start_text = _text(a, "start_time", 5).strip()
    m = re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)", start_text)
    if not m:
        raise ValueError("start_time must be HH:MM (00:00..23:59)")
    cursor = int(m.group(1)) * 60 + int(m.group(2))
    break_minutes = _int(a, "break_minutes", 0, 240, default=0)
    tasks = _list(a, "tasks", 1, 50)
    blocks, task_total = [], 0
    for i, task in enumerate(tasks):
        if not isinstance(task, dict):
            raise ValueError(f"tasks[{i}] must be an object")
        _check(task, {"name", "minutes"}, ("name", "minutes"))
        name = _text(task, "name", 80).strip()
        if not name:
            raise ValueError(f"tasks[{i}].name must not be empty")
        minutes = _int(task, "minutes", 1, 1440)
        fmt = lambda t: f"{(t // 60) % 24:02d}:{t % 60:02d}"  # noqa: E731
        blocks.append({"name": name, "minutes": minutes,
                       "start": fmt(cursor), "end": fmt(cursor + minutes),
                       "start_day_offset": cursor // 1440,
                       "end_day_offset": (cursor + minutes) // 1440})
        task_total += minutes
        cursor += minutes
        if i < len(tasks) - 1:
            cursor += break_minutes
    total = task_total + break_minutes * (len(tasks) - 1)
    out = {"blocks": blocks, "task_minutes": task_total,
           "break_minutes_total": total - task_total, "total_minutes": total,
           "finish_time": f"{(cursor // 60) % 24:02d}:{cursor % 60:02d}",
           "finish_day_offset": cursor // 1440}
    if a.get("available_minutes") is not None:
        available = _int(a, "available_minutes", 1, 10080)
        out.update({"available_minutes": available,
                    "fits": total <= available,
                    "slack_minutes": available - total})
    out["verified"] = sum(b["minutes"] for b in blocks) == task_total
    return out


def decision_matrix(a):
    """Weighted-score decision: options x criteria (scores 0..10)."""
    _check(a, {"options", "criteria"}, ("options", "criteria"))
    options = _list(a, "options", 2, 20)
    names = []
    for i, option in enumerate(options):
        if not isinstance(option, str) or not option.strip() \
                or len(option) > 80:
            raise ValueError(f"options[{i}] must be text of 1..80 chars")
        names.append(option.strip())
    if len(set(names)) != len(names):
        raise ValueError("options must be unique")
    criteria = _list(a, "criteria", 1, 20)
    totals = [Fraction(0) for _ in names]
    weight_sum, seen = Fraction(0), set()
    for i, crit in enumerate(criteria):
        if not isinstance(crit, dict):
            raise ValueError(f"criteria[{i}] must be an object")
        _check(crit, {"name", "weight", "scores"}, ("name", "weight", "scores"))
        cname = _text(crit, "name", 80).strip()
        if not cname or cname in seen:
            raise ValueError("criterion names must be non-empty and unique")
        seen.add(cname)
        weight = _frac(crit, "weight", "0.000001", 1000)
        scores = crit.get("scores")
        if not isinstance(scores, list) or len(scores) != len(names):
            raise ValueError(f"criteria[{i}].scores must have one score "
                             f"per option ({len(names)})")
        weight_sum += weight
        for j, score in enumerate(
                _num_list(scores, f"criteria[{i}].scores", 0, 10)):
            totals[j] += weight * score
    ranked = sorted(
        ({"option": name, "score": float(total / weight_sum),
          "score_fraction": _fs(total / weight_sum)}
         for name, total in zip(names, totals)),
        key=lambda r: -Fraction(r["score_fraction"]))
    margin = Fraction(ranked[0]["score_fraction"]) - \
        Fraction(ranked[1]["score_fraction"])
    return {"ranking": ranked, "winner": ranked[0]["option"],
            "tie_for_first": margin == 0, "margin": _fs(margin),
            "note": "scores are weighted averages on the same 0..10 scale",
            "verified": all(0 <= Fraction(r["score_fraction"]) <= 10
                            for r in ranked)}


def goal_pace_plan(a):
    """Required daily/weekly pace to hit a target by a deadline."""
    _check(a, {"current_amount", "target_amount", "today_date",
               "deadline_date", "start_amount", "pace_per_day"},
           ("current_amount", "target_amount", "today_date", "deadline_date"))
    current = _frac(a, "current_amount", -10**12, 10**12)
    target = _frac(a, "target_amount", -10**12, 10**12)
    start = _frac(a, "start_amount", -10**12, 10**12, default=0)
    if target == current:
        raise ValueError("target already reached (target == current)")
    if not min(start, target) <= current <= max(start, target) or start == target:
        raise ValueError("current_amount must lie between start_amount "
                         "and target_amount")
    today, deadline = _date(a, "today_date"), _date(a, "deadline_date")
    days = (deadline - today).days
    if days <= 0:
        raise ValueError("deadline_date must be after today_date")
    remaining = abs(target - current)
    required = remaining / days
    out = {"days_remaining": days, "remaining": _fs(remaining),
           "direction": "increase" if target > current else "decrease",
           "percent_complete": float(100 * abs(current - start) /
                                     abs(target - start)),
           "required_per_day": float(required),
           "required_per_day_fraction": _fs(required),
           "required_per_week": float(required * 7)}
    if a.get("pace_per_day") is not None:
        pace = _frac(a, "pace_per_day", "0.000001", 10**12)
        projected_days = -(-remaining // pace)  # exact ceiling for Fractions
        try:
            projected = today + timedelta(days=int(projected_days))
        except OverflowError:
            raise ValueError("projected finish runs past year 9999") from None
        out.update({"projected_days_needed": int(projected_days),
                    "projected_finish_date": projected.isoformat(),
                    "on_track": projected <= deadline})
    out["verified"] = required * days == remaining
    return out


# ---------------------------------------------------------------- registry
LEARNING_TOOLS = {
    "linear_system_2x2": ("Solve/classify a 2x2 linear system exactly, with steps", linear_system_2x2),
    "prime_factorization": ("Prime factorization, divisor count/sum, totient (n<=10^12)", prime_factorization),
    "gcd_lcm_list": ("GCD/LCM of 2..20 integers, pairwise-coprime check", gcd_lcm_list),
    "polynomial_tools": ("Exact polynomial value, derivative and integral coefficients", polynomial_tools),
    "coordinate_geometry": ("Distance/midpoint/slope/exact line through two points", coordinate_geometry),
    "circle_geometry": ("Circle radius/diameter/circumference/area + sector from one value", circle_geometry),
    "unit_circle_angle": ("Angle normalization, quadrant, reference angle, exact sin/cos", unit_circle_angle),
    "css_color_palette": ("Hex to RGB/HSL/alpha plus tint/shade palette", css_color_palette),
    "fluid_clamp_css": ("Responsive CSS clamp() between two viewports", fluid_clamp_css),
    "aspect_ratio_fit": ("Simplify aspect ratio; contain/cover fit into a box", aspect_ratio_fit),
    "grid_layout_calc": ("Grid column width, rows and total height", grid_layout_calc),
    "slug_case_convert": ("Phrase to slug/snake/camel/Pascal/CONSTANT/title", slug_case_convert),
    "json_shape_infer": ("Infer JSON type shape for building parsers and UIs", json_shape_infer),
    "semver_tools": ("Parse, compare and bump semantic versions", semver_tools),
    "dice_distribution": ("Exact dice-sum distribution and target probabilities", dice_distribution),
    "grid_shortest_path": ("BFS shortest path on a tile map with walls", grid_shortest_path),
    "xp_level_curve": ("Game XP curve: cost per level, cumulative, level from total", xp_level_curve),
    "aabb_collision": ("Box collision overlap and minimum separating move", aabb_collision),
    "spaced_repetition_sm2": ("SM-2 spaced-repetition schedule from recall grades", spaced_repetition_sm2),
    "time_block_plan": ("Clock timeline for tasks plus breaks", time_block_plan),
    "decision_matrix": ("Weighted-score decision matrix with ranking and margin", decision_matrix),
    "goal_pace_plan": ("Required daily/weekly pace and projected finish for a goal", goal_pace_plan),
}

# Original skill guides (data only; a later wiring step may register them in
# the skill catalog). Each names only tools that exist above.
LEARNING_SKILL_GUIDES = {
    "math-learning-coach": {
        "title": "Math learning coach",
        "tools": ["linear_system_2x2", "prime_factorization", "gcd_lcm_list",
                  "polynomial_tools", "coordinate_geometry",
                  "circle_geometry", "unit_circle_angle"],
        "guide": "Teach one idea at a time: state the goal in plain words, "
                 "work one exact example with a tool, show the steps the "
                 "tool returns, then ask the learner to predict the next "
                 "one before revealing it. Prefer exact fractions over "
                 "rounded decimals, name the degenerate cases (parallel "
                 "lines, vertical slope, touching boxes), and check every "
                 "answer by substitution. Never present a rounded float "
                 "as exact."},
    "website-builder": {
        "title": "Website builder",
        "tools": ["fluid_clamp_css", "css_color_palette", "aspect_ratio_fit",
                  "grid_layout_calc", "slug_case_convert"],
        "guide": "Start from content and layout, not decoration: pick a "
                 "grid (grid_layout_calc), fluid type/spacing "
                 "(fluid_clamp_css), one base color with tints/shades "
                 "(css_color_palette), media ratios that never distort "
                 "(aspect_ratio_fit), and clean URLs (slug_case_convert). "
                 "Verify each number with its tool instead of eyeballing, "
                 "and check the smallest and largest viewport explicitly."},
    "app-and-api-builder": {
        "title": "App and API builder",
        "tools": ["json_shape_infer", "semver_tools", "slug_case_convert",
                  "decision_matrix"],
        "guide": "Inspect real payloads before writing parsers "
                 "(json_shape_infer), version every public change "
                 "(semver_tools: breaking=major, feature=minor, fix=patch), "
                 "name things consistently across code and URLs "
                 "(slug_case_convert), and when choosing between designs "
                 "score them openly (decision_matrix) instead of arguing "
                 "from taste. Treat inferred shapes as a sample, not a "
                 "contract: validate inputs at runtime."},
    "ui-design-basics": {
        "title": "UI design basics",
        "tools": ["css_color_palette", "fluid_clamp_css", "grid_layout_calc",
                  "aspect_ratio_fit"],
        "guide": "Build hierarchy with size, weight and spacing before "
                 "color. Derive a palette from one base color, keep type "
                 "fluid but bounded with clamp(), align everything to the "
                 "grid, and reserve exact aspect-ratio boxes for media so "
                 "layout never jumps. These tools compute geometry and "
                 "color values only; readability/contrast judgement and "
                 "testing on a real device remain the designer's job."},
    "game-design-basics": {
        "title": "Game design basics",
        "tools": ["dice_distribution", "grid_shortest_path", "xp_level_curve",
                  "aabb_collision"],
        "guide": "Balance with exact numbers, not vibes: know the true "
                 "odds before tuning rewards (dice_distribution), prove a "
                 "level is completable and how long the shortest route is "
                 "(grid_shortest_path), shape progression so early levels "
                 "are quick and later ones earned (xp_level_curve), and "
                 "resolve collisions with the minimum separating move "
                 "(aabb_collision). Playtest after computing: fun is not "
                 "derivable from formulas alone."},
    "human-planning-coach": {
        "title": "Human planning coach",
        "tools": ["spaced_repetition_sm2", "time_block_plan",
                  "decision_matrix", "goal_pace_plan"],
        "guide": "Turn intentions into dated, sized steps: schedule "
                 "reviews by recall quality (spaced_repetition_sm2), lay "
                 "the day on a clock with real breaks (time_block_plan), "
                 "compare options with explicit weights (decision_matrix), "
                 "and check whether the required daily pace is humanly "
                 "plausible before committing (goal_pace_plan). If the "
                 "pace is unrealistic, shrink the target or move the "
                 "deadline; never just demand more willpower."},
}


def list_learning_tools():
    return [{"name": name, "description": desc}
            for name, (desc, _fn) in sorted(LEARNING_TOOLS.items())]


def run_learning_tool(name, args):
    """Dispatch by name; unknown names and non-dict args are rejected."""
    entry = LEARNING_TOOLS.get(name) if isinstance(name, str) else None
    if entry is None:
        raise ValueError(f"unknown learning tool: {name!r}")
    if not isinstance(args, dict):
        raise ValueError("arguments must be an object")
    return entry[1](args)
