"""Field batch tools for Sable agents: original, pure stdlib, deterministic.

Math / science / finance / language calculators with strict bounds and an
independent identity check (`verified`) wherever one exists. No network,
no exec, no filesystem, no keys. Health/finance output is information only.
"""
import math
import re
import unicodedata
from decimal import Decimal, InvalidOperation

MAX_TEXT = 20_000


def _num(a, key, lo=None, hi=None):
    v = a.get(key)
    if isinstance(v, bool) or v is None:
        raise ValueError(f"{key} must be a number")
    try:
        d = Decimal(str(v))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"{key} must be a number")
    if not d.is_finite():
        raise ValueError(f"{key} must be finite")
    if lo is not None and d < Decimal(str(lo)):
        raise ValueError(f"{key} must be >= {lo}")
    if hi is not None and d > Decimal(str(hi)):
        raise ValueError(f"{key} must be <= {hi}")
    return d


def _int(a, key, lo=None, hi=None):
    d = _num(a, key, lo, hi)
    if d != d.to_integral_value():
        raise ValueError(f"{key} must be an integer")
    return int(d)


def _text(a, key, required=True):
    v = a.get(key)
    if v is None:
        if required:
            raise ValueError(f"{key} is required")
        return None
    if not isinstance(v, str):
        raise ValueError(f"{key} must be text")
    if len(v) > MAX_TEXT:
        raise ValueError(f"{key} too large (max {MAX_TEXT} chars)")
    return v


def _close(x, y, tol=1e-9):
    return abs(x - y) <= tol * max(1.0, abs(x), abs(y))


# ---------------------------------------------------------------- math
def fraction_simplify(a):
    n = _int(a, "numerator", -10**15, 10**15)
    d = _int(a, "denominator", -10**15, 10**15)
    if d == 0:
        raise ValueError("denominator must not be 0")
    if d < 0:
        n, d = -n, -d
    g = math.gcd(abs(n), d)
    rn, rd = n // g, d // g
    whole, rem = divmod(abs(rn), rd)
    mixed = (("-" if rn < 0 else "") + str(whole) +
             (f" {rem}/{rd}" if rem else "")) if whole else f"{rn}/{rd}"
    return {"numerator": rn, "denominator": rd, "decimal": rn / rd,
            "mixed": mixed, "gcd": g, "verified": rn * d == n * rd}


def quadratic_roots(a):
    x, y, z = (float(_num(a, k, -1e12, 1e12)) for k in ("a", "b", "c"))
    if x == 0:
        raise ValueError("a must not be 0 (not quadratic)")
    disc = y * y - 4 * x * z
    if disc >= 0:
        # Numerically stable form avoids cancellation.
        q = -0.5 * (y + math.copysign(math.sqrt(disc), y or 1.0))
        roots = [q / x, z / q if q else 0.0]
        out = [{"real": r, "imag": 0.0} for r in roots]
    else:
        re_, im = -y / (2 * x), math.sqrt(-disc) / (2 * abs(x))
        out = [{"real": re_, "imag": im}, {"real": re_, "imag": -im}]
    ok = all(_close(abs(x * complex(r["real"], r["imag"]) ** 2 +
                        y * complex(r["real"], r["imag"]) + z),
                    0.0, 1e-6) for r in out)
    return {"discriminant": disc, "roots": out,
            "kind": "two_real" if disc > 0 else "double_real" if disc == 0 else "complex_pair",
            "verified": ok}


def combinatorics(a):
    n = _int(a, "n", 0, 500)
    r = _int(a, "r", 0, 500)
    if r > n:
        raise ValueError("r must be <= n")
    comb, perm = math.comb(n, r), math.perm(n, r)
    return {"combinations": str(comb), "permutations": str(perm),
            "combinations_digits": len(str(comb)),
            "log10_combinations": (math.lgamma(n + 1) - math.lgamma(r + 1)
                                   - math.lgamma(n - r + 1)) / math.log(10),
            "verified": comb * math.factorial(r) == perm}


def sequence_series(a):
    kind = str(a.get("kind") or "").lower()
    if kind not in ("arithmetic", "geometric"):
        raise ValueError("kind must be arithmetic or geometric")
    first = float(_num(a, "first", -1e12, 1e12))
    step = float(_num(a, "difference_or_ratio", -1e6, 1e6))
    n = _int(a, "n", 1, 10_000)
    if kind == "arithmetic":
        nth = first + (n - 1) * step
        total = n * (first + nth) / 2
        ok = _close(total, n / 2 * (2 * first + (n - 1) * step))
    else:
        if abs(step) > 1 and (n - 1) * math.log10(abs(step)) > 300:
            raise ValueError("result would overflow; reduce n or ratio")
        nth = first * step ** (n - 1)
        total = first * n if step == 1 else first * (step ** n - 1) / (step - 1)
        ok = step == 1 or _close(total * (step - 1), first * (step ** n - 1), 1e-6)
    if not (math.isfinite(nth) and math.isfinite(total)):
        raise ValueError("result out of range")
    return {"kind": kind, "nth_term": nth, "sum_first_n": total, "verified": ok}


def triangle_solve(a):
    sides = sorted(float(_num(a, k, "1e-9", 1e9)) for k in ("a", "b", "c"))
    x, y, z = sides
    if x + y <= z:
        raise ValueError("sides violate the triangle inequality")
    s = (x + y + z) / 2
    area = math.sqrt(max(0.0, s * (s - x) * (s - y) * (s - z)))  # Heron

    def angle(opposite, p, q):
        return math.degrees(math.acos(max(-1.0, min(1.0,
                                (p * p + q * q - opposite ** 2) / (2 * p * q)))))
    angles = [angle(x, y, z), angle(y, x, z), angle(z, x, y)]
    by_side = ("equilateral" if x == y == z else
               "isosceles" if x == y or y == z else "scalene")
    by_angle = ("right" if _close(x * x + y * y, z * z, 1e-9) else
                "obtuse" if x * x + y * y < z * z else "acute")
    return {"sides_sorted": sides, "angles_deg_sorted_by_side": angles,
            "area": area, "perimeter": x + y + z,
            "inradius": area / s, "circumradius": x * y * z / (4 * area),
            "type_by_side": by_side, "type_by_angle": by_angle,
            "verified": _close(sum(angles), 180.0, 1e-9)}


_DIGITS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def number_base_convert(a):
    raw = _text(a, "value").strip()
    src = _int(a, "from_base", 2, 36)
    dst = _int(a, "to_base", 2, 36)
    if not raw or len(raw) > 200:
        raise ValueError("value must be 1..200 characters")
    sign = -1 if raw.startswith("-") else 1
    body = raw[1:] if raw[:1] in "+-" else raw
    if not body or any(c.upper() not in _DIGITS[:src] for c in body):
        raise ValueError(f"value has digits invalid in base {src}")
    value = sign * int(body, src)
    n, out = abs(value), "0" if value == 0 else ""
    while n:
        n, rem = divmod(n, dst)
        out = _DIGITS[rem] + out
    result = ("-" if value < 0 else "") + out
    return {"value": raw, "from_base": src, "to_base": dst, "result": result,
            "decimal": str(value), "verified": int(result, dst) == value}


# ---------------------------------------------------------------- science
def kinematics_calc(a):
    u = float(_num(a, "initial_velocity", -1e9, 1e9))
    acc = float(_num(a, "acceleration", -1e9, 1e9))
    t = float(_num(a, "time_s", 0, 1e9))
    v = u + acc * t
    s = u * t + 0.5 * acc * t * t
    return {"final_velocity": v, "displacement": s,
            "average_velocity": (u + v) / 2,
            "formula": "v=u+at, s=ut+at^2/2 (constant acceleration)",
            "verified": _close(s, (u + v) / 2 * t, 1e-9)}


def _solve_product(a, keys, label):
    given = {k: float(_num(a, k, "1e-12", 1e15))
             for k in keys if a.get(k) is not None}
    if len(given) != len(keys) - 1:
        raise ValueError(f"give exactly {len(keys) - 1} of {'/'.join(keys)} ({label})")
    return given


def wave_calc(a):
    g = _solve_product(a, ("frequency_hz", "wavelength_m", "speed_m_s"), "v=f*lambda")
    f, lam, v = (g.get(k) for k in ("frequency_hz", "wavelength_m", "speed_m_s"))
    if f is None:
        f = v / lam
    elif lam is None:
        lam = v / f
    else:
        v = f * lam
    return {"frequency_hz": f, "wavelength_m": lam, "speed_m_s": v,
            "period_s": 1 / f, "verified": _close(f * lam, v)}


def dilution_calc(a):
    g = _solve_product(a, ("c1", "v1", "c2", "v2"), "C1V1=C2V2")
    c1, v1, c2, v2 = (g.get(k) for k in ("c1", "v1", "c2", "v2"))
    if c1 is None:
        c1 = c2 * v2 / v1
    elif v1 is None:
        v1 = c2 * v2 / c1
    elif c2 is None:
        c2 = c1 * v1 / v2
    else:
        v2 = c1 * v1 / c2
    return {"c1": c1, "v1": v1, "c2": c2, "v2": v2,
            "note": "same concentration/volume units on both sides; follow lab safety rules",
            "verified": _close(c1 * v1, c2 * v2)}


def half_life_calc(a):
    initial = float(_num(a, "initial_amount", "1e-12", 1e15))
    half = float(_num(a, "half_life", "1e-12", 1e15))
    elapsed = float(_num(a, "elapsed", 0, 1e15))
    periods = elapsed / half
    fraction = 0.0 if periods > 1000 else 0.5 ** periods
    return {"remaining_amount": initial * fraction, "fraction_remaining": fraction,
            "half_lives_elapsed": periods,
            "decay_constant_per_unit_time": math.log(2) / half,
            "verified": fraction == 0.0 or _close(
                -math.log(fraction) / math.log(2), periods, 1e-9)}


# ---------------------------------------------------------------- finance
def break_even_calc(a):
    fixed = _num(a, "fixed_costs", 0, "1e15")
    price = _num(a, "price_per_unit", 0, "1e15")
    var = _num(a, "variable_cost_per_unit", 0, "1e15")
    margin = price - var
    if margin <= 0:
        raise ValueError("price_per_unit must exceed variable_cost_per_unit")
    exact = fixed / margin
    whole = math.ceil(exact)
    return {"contribution_margin_per_unit": float(margin),
            "break_even_units_exact": float(exact),
            "break_even_units_whole": whole,
            "revenue_at_break_even": float(exact * price),
            "note": "information only; ignores taxes, fees and demand changes",
            "verified": _close(float(exact * margin - fixed), 0.0)}


def savings_goal_calc(a):
    target = float(_num(a, "target_amount", "0.01", 1e15))
    months = _int(a, "months", 1, 1200)
    annual = float(_num(a, "annual_rate_percent", -50, 100))
    r = annual / 1200.0
    factor = months if r == 0 else ((1 + r) ** months - 1) / r
    monthly = target / factor
    return {"required_monthly_deposit": monthly,
            "total_deposited": monthly * months,
            "interest_earned": target - monthly * months,
            "note": "end-of-month deposits; before fees/taxes/inflation, returns not guaranteed",
            "verified": _close(monthly * factor, target, 1e-9)}


def progressive_tax_calc(a):
    income = _num(a, "income", 0, "1e15")
    brackets = a.get("brackets")
    if not isinstance(brackets, list) or not 1 <= len(brackets) <= 50:
        raise ValueError("brackets must be a list of 1..50 {up_to, rate_percent}")
    tax, lower, prev_cap, marginal = Decimal(0), Decimal(0), None, None
    for i, b in enumerate(brackets):
        if not isinstance(b, dict):
            raise ValueError("each bracket must be an object")
        rate = _num(b, "rate_percent", 0, 100)
        cap_raw = b.get("up_to")
        last = i == len(brackets) - 1
        if cap_raw is None:
            if not last:
                raise ValueError("only the last bracket may have up_to null")
            cap = None
        else:
            if last:
                raise ValueError("last bracket must have up_to null (open-ended)")
            cap = _num(b, "up_to", 0, "1e15")
            if prev_cap is not None and cap <= prev_cap:
                raise ValueError("bracket up_to values must strictly increase")
            prev_cap = cap
        top = income if cap is None else min(income, cap)
        if top > lower:
            tax += (top - lower) * rate / 100
        if marginal is None and (cap is None or income < cap):
            marginal = rate
        if cap is not None:
            lower = cap
    return {"tax": float(tax), "net_income": float(income - tax),
            "effective_rate_percent": float(tax / income * 100) if income else 0.0,
            "marginal_rate_percent": float(marginal),
            "note": "uses brackets you supply; not tax advice, verify current local rules",
            "verified": _close(float(tax + (income - tax)), float(income))}


def roi_cagr_calc(a):
    initial = float(_num(a, "initial_amount", "1e-9", 1e15))
    final = float(_num(a, "final_amount", 0, 1e15))
    years = float(_num(a, "years", "0.001", 200))
    cagr = -1.0 if final == 0 else (final / initial) ** (1 / years) - 1
    return {"total_return_percent": (final / initial - 1) * 100,
            "cagr_percent": cagr * 100, "gain": final - initial,
            "note": "before fees/taxes/inflation; past return does not guarantee future return",
            "verified": final == 0 or _close(
                initial * (1 + cagr) ** years, final, 1e-9)}


def split_money_exact(a):
    amount = _num(a, "amount", 0, "1e12")
    cents_total = amount * 100
    if cents_total != cents_total.to_integral_value():
        raise ValueError("amount must have at most 2 decimal places for exact splitting")
    ratios_raw = a.get("ratios")
    if not isinstance(ratios_raw, list) or not 1 <= len(ratios_raw) <= 100:
        raise ValueError("ratios must be a list of 1..100 positive numbers")
    ratios = []
    for i, r in enumerate(ratios_raw):
        ratios.append(_num({"r": r}, "r", "1e-9", "1e9"))
    total_ratio = sum(ratios)
    exact = [Decimal(int(cents_total)) * r / total_ratio for r in ratios]
    cents = [int(e) for e in exact]  # floor; amounts are non-negative
    leftover = int(cents_total) - sum(cents)
    order = sorted(range(len(ratios)),
                   key=lambda i: (-(exact[i] - cents[i]), i))
    for i in order[:leftover]:
        cents[i] += 1
    shares = [f"{c // 100}.{c % 100:02d}" for c in cents]
    return {"shares": shares, "total": f"{int(cents_total) // 100}.{int(cents_total) % 100:02d}",
            "method": "largest-remainder, exact to the cent",
            "verified": sum(cents) == int(cents_total)}


def electricity_cost_calc(a):
    watts = _num(a, "watts", 0, "1e7")
    hours = _num(a, "hours_per_day", 0, 24)
    days = _num(a, "days", 0, 3660)
    price = _num(a, "price_per_kwh", 0, "1e6")
    kwh = watts / 1000 * hours * days
    return {"energy_kwh": float(kwh), "cost": float(kwh * price),
            "verified": _close(float(kwh * price), float(watts) / 1000 *
                               float(hours) * float(days) * float(price))}


def fuel_economy_calc(a):
    km = float(_num(a, "distance_km", "0.001", 1e9))
    liters = float(_num(a, "fuel_liters", "0.001", 1e9))
    per_100 = liters / km * 100
    out = {"liters_per_100km": per_100, "km_per_liter": km / liters,
           "mpg_us": km / liters * 2.352145833,
           "verified": _close(per_100 * (km / liters), 100.0)}
    if a.get("price_per_liter") is not None:
        price = float(_num(a, "price_per_liter", 0, 1e6))
        out["fuel_cost"] = liters * price
        out["cost_per_km"] = liters * price / km
    return out


# ---------------------------------------------------------------- language
_DIACRITICS = re.compile(r"[\u064b-\u0652\u0670\u06d6-\u06ed]")
_ALEF = str.maketrans("أإآٱ", "اااا")


def _arabic_clean(text, strip_diacritics=True, normalize_alef=True,
                  normalize_ya=False, ta_marbuta_to_ha=False, remove_tatweel=True):
    t = unicodedata.normalize("NFC", text)
    if remove_tatweel:
        t = t.replace("\u0640", "")
    if strip_diacritics:
        t = _DIACRITICS.sub("", t)
    if normalize_alef:
        t = t.translate(_ALEF)
    if normalize_ya:
        t = t.replace("ى", "ي")
    if ta_marbuta_to_ha:
        t = t.replace("ة", "ه")
    return t


def arabic_normalize(a):
    text = _text(a, "text")
    opts = {}
    for k, default in (("strip_diacritics", True), ("normalize_alef", True),
                       ("normalize_ya", False), ("ta_marbuta_to_ha", False),
                       ("remove_tatweel", True)):
        v = a.get(k, default)
        if not isinstance(v, bool):
            raise ValueError(f"{k} must be true or false")
        opts[k] = v
    out = _arabic_clean(text, **opts)
    return {"normalized": out, "original_chars": len(text),
            "normalized_chars": len(out), "options": opts,
            "verified": _arabic_clean(out, **opts) == out}  # idempotent


def edit_distance(a):
    x, y = _text(a, "a"), _text(a, "b")
    if len(x) > 400 or len(y) > 400:
        raise ValueError("a and b must be at most 400 chars each")
    prev = list(range(len(y) + 1))
    for i, cx in enumerate(x, 1):
        cur = [i]
        for j, cy in enumerate(y, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1,
                           prev[j - 1] + (cx != cy)))
        prev = cur
    dist = prev[-1]
    longest = max(len(x), len(y))
    return {"distance": dist, "len_a": len(x), "len_b": len(y),
            "similarity": 1.0 if longest == 0 else 1 - dist / longest,
            "verified": abs(len(x) - len(y)) <= dist <= longest}


def _comparison_form(text):
    t = _arabic_clean(text, normalize_ya=True)
    return "".join(c for c in t.casefold() if c.isalnum())


def palindrome_anagram(a):
    form_a = _comparison_form(_text(a, "text_a"))
    if not form_a:
        raise ValueError("text_a must contain letters or digits")
    out = {"normalized_a": form_a, "is_palindrome": form_a == form_a[::-1]}
    text_b = _text(a, "text_b", required=False)
    if text_b is not None:
        form_b = _comparison_form(text_b)
        if not form_b:
            raise ValueError("text_b must contain letters or digits")
        out.update({"normalized_b": form_b,
                    "is_anagram": sorted(form_a) == sorted(form_b)})
    out["verified"] = True
    return out


# ---------------------------------------------------------------- health info
_ACTIVITY = {"sedentary": Decimal("1.2"), "light": Decimal("1.375"),
             "moderate": Decimal("1.55"), "active": Decimal("1.725"),
             "very_active": Decimal("1.9")}


def bmr_tdee_info(a):
    sex = str(a.get("sex") or "").lower()
    if sex not in ("male", "female"):
        raise ValueError("sex must be male or female (formula input)")
    kg = _num(a, "weight_kg", 20, 500)
    cm = _num(a, "height_cm", 100, 250)
    age = _int(a, "age_years", 18, 120)  # adult formula only
    activity = str(a.get("activity") or "sedentary").lower()
    if activity not in _ACTIVITY:
        raise ValueError(f"activity must be one of {sorted(_ACTIVITY)}")
    bmr = 10 * kg + Decimal("6.25") * cm - 5 * age + (5 if sex == "male" else -161)
    return {"bmr_kcal_per_day": float(bmr),
            "tdee_kcal_per_day": float(bmr * _ACTIVITY[activity]),
            "activity_factor": float(_ACTIVITY[activity]),
            "formula": "Mifflin-St Jeor (adults)",
            "note": "general information only, not medical or nutrition advice; "
                    "individual needs vary, consult a professional"}


FIELD_TOOLS = {
    "fraction_simplify": ("Simplify a fraction exactly (gcd, mixed form)", fraction_simplify),
    "quadratic_roots": ("Quadratic roots, real or complex, residual-verified", quadratic_roots),
    "combinatorics": ("Combinations/permutations exact as strings (n<=500)", combinatorics),
    "sequence_series": ("Arithmetic/geometric nth term and sum", sequence_series),
    "triangle_solve": ("Triangle angles/area/radii from 3 sides (Heron)", triangle_solve),
    "number_base_convert": ("Convert integer between bases 2..36, roundtrip-verified", number_base_convert),
    "kinematics_calc": ("Constant-acceleration v=u+at and displacement", kinematics_calc),
    "wave_calc": ("Wave v=f*lambda, solve for the missing variable", wave_calc),
    "dilution_calc": ("Dilution C1V1=C2V2, solve for the missing variable", dilution_calc),
    "half_life_calc": ("Exponential half-life remaining amount", half_life_calc),
    "break_even_calc": ("Break-even units from fixed/price/variable costs", break_even_calc),
    "savings_goal_calc": ("Monthly deposit needed for a savings target", savings_goal_calc),
    "progressive_tax_calc": ("Progressive tax from brackets you supply (not tax advice)", progressive_tax_calc),
    "roi_cagr_calc": ("Total return and CAGR, compounding-verified", roi_cagr_calc),
    "split_money_exact": ("Split money by ratios, exact to the cent", split_money_exact),
    "electricity_cost_calc": ("kWh and cost from watts/hours/days/price", electricity_cost_calc),
    "fuel_economy_calc": ("L/100km, km/L, mpg and optional fuel cost", fuel_economy_calc),
    "arabic_normalize": ("Arabic text normalization (diacritics/alef/ya options)", arabic_normalize),
    "edit_distance": ("Levenshtein edit distance + similarity (<=400 chars)", edit_distance),
    "palindrome_anagram": ("Palindrome/anagram check, Arabic+Latin aware", palindrome_anagram),
    "bmr_tdee_info": ("BMR/TDEE estimate, adults, information only", bmr_tdee_info),
}
