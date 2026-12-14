"""Domain calculators for Sable agents: pure stdlib, exact where possible,
no network/exec/filesystem. Health output is information only."""
import math
from decimal import Decimal, InvalidOperation

def _num(a, key, lo=None, hi=None):
    try:
        v = Decimal(str(a.get(key)))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"{key} must be a number")
    if not v.is_finite():
        raise ValueError(f"{key} must be finite")
    if lo is not None and v < Decimal(str(lo)):
        raise ValueError(f"{key} must be >= {lo}")
    if hi is not None and v > Decimal(str(hi)):
        raise ValueError(f"{key} must be <= {hi}")
    return v

def _f(v):
    return float(v)

def loan(a):
    p, annual, months = _num(a, "principal", 0), _num(a, "annual_rate_percent", 0, 100), int(_num(a, "months", 1, 1200))
    r = annual / Decimal(1200)
    pay = p / months if r == 0 else p * r / (1 - (1 + r) ** (-months))
    total = pay * months
    return {"monthly_payment": _f(pay), "total_paid": _f(total),
            "total_interest": _f(total - p), "formula": "P*r/(1-(1+r)^-n), r=annual/1200"}

def compound(a):
    p, annual, years = _num(a, "principal", 0), _num(a, "annual_rate_percent", -99, 1000), _num(a, "years", 0, 200)
    n = int(_num(a, "compounds_per_year", 1, 365)) if a.get("compounds_per_year") else 12
    amount = p * (1 + annual / Decimal(100 * n)) ** (Decimal(n) * years)
    return {"amount": _f(amount), "growth": _f(amount - p),
            "note": "before fees, taxes and inflation; returns are not guaranteed"}

def bmi_info(a):
    kg, m = _num(a, "weight_kg", 1, 1000), _num(a, "height_m", "0.3", "3")
    bmi = kg / (m * m)
    band = ("underweight range" if bmi < Decimal("18.5") else
            "healthy range" if bmi < 25 else
            "overweight range" if bmi < 30 else "obesity range")
    return {"bmi": _f(bmi), "band": band,
            "note": "general information only, not a diagnosis; body composition and health need a clinician"}

def gpa(a):
    items = a.get("courses")
    if not isinstance(items, list) or not items or len(items) > 200:
        raise ValueError("courses must be a non-empty list (max 200) of {points, credits}")
    total = Decimal(0); credits = Decimal(0)
    for it in items:
        if not isinstance(it, dict):
            raise ValueError("each course must be an object")
        pts, cr = _num(it, "points", 0, 5), _num(it, "credits", 0, 60)
        total += pts * cr; credits += cr
    if credits == 0:
        raise ValueError("total credits must be > 0")
    return {"gpa": _f(total / credits), "total_credits": _f(credits)}

def recipe_scale(a):
    items = a.get("ingredients")
    if not isinstance(items, list) or not items or len(items) > 200:
        raise ValueError("ingredients must be a non-empty list (max 200) of {name, amount, unit}")
    factor = _num(a, "factor", "0.001", 1000)
    out = []
    for it in items:
        if not isinstance(it, dict):
            raise ValueError("each ingredient must be an object")
        out.append({"name": str(it.get("name", ""))[:80],
                    "amount": _f(_num(it, "amount", 0) * factor),
                    "unit": str(it.get("unit", ""))[:20]})
    return {"factor": _f(factor), "ingredients": out}

def pace(a):
    km, minutes = _num(a, "distance_km", "0.001", 100000), _num(a, "minutes", "0.001", 1000000)
    return {"pace_min_per_km": _f(minutes / km), "speed_kmh": _f(km / minutes * 60)}

def ohm_power(a):
    given = {k: _num(a, k, 0) for k in ("voltage", "current", "resistance", "power") if a.get(k) is not None}
    if len(given) < 2:
        raise ValueError("give any two of voltage/current/resistance/power")
    v, i, r, p = (given.get(k) for k in ("voltage", "current", "resistance", "power"))
    if v is not None and i is not None:
        r = v / i if i else None; p = v * i
    elif v is not None and r is not None:
        i = v / r if r else None; p = v * i if i is not None else None
    elif i is not None and r is not None:
        v = i * r; p = v * i
    elif p is not None and v is not None:
        i = p / v if v else None; r = v / i if i else None
    elif p is not None and i is not None:
        v = p / i if i else None; r = v / i if v is not None and i else None
    elif p is not None and r is not None:
        i = (p / r).sqrt() if r else None; v = i * r if i is not None else None
    if None in (v, i, r, p):
        raise ValueError("values lead to division by zero")
    return {"voltage_v": _f(v), "current_a": _f(i), "resistance_ohm": _f(r), "power_w": _f(p),
            "note": "ideal DC circuit; mains/high-voltage work is professional-only"}

def ideal_gas(a):
    # PV = nRT, solve for the one missing of pressure_kpa/volume_l/moles/temp_k
    R = Decimal("8.314462618")
    keys = ("pressure_kpa", "volume_l", "moles", "temp_k")
    given = {k: _num(a, k, "0.000001") for k in keys if a.get(k) is not None}
    if len(given) != 3:
        raise ValueError("give exactly three of pressure_kpa/volume_l/moles/temp_k")
    p, v, n, t = (given.get(k) for k in keys)
    if p is None: p = n * R * t / v
    elif v is None: v = n * R * t / p
    elif n is None: n = p * v / (R * t)
    else: t = p * v / (n * R)
    return {"pressure_kpa": _f(p), "volume_l": _f(v), "moles": _f(n), "temp_k": _f(t),
            "formula": "PV=nRT with P in kPa, V in L"}

def ph(a):
    if a.get("h_mol_per_l") is not None:
        h = _f(_num(a, "h_mol_per_l", "1e-30", 100))
        return {"ph": -math.log10(h), "h_mol_per_l": h}
    if a.get("ph") is not None:
        v = _f(_num(a, "ph", -2, 16))
        return {"ph": v, "h_mol_per_l": 10 ** (-v)}
    raise ValueError("give h_mol_per_l or ph")

def molarity(a):
    moles, liters = _num(a, "moles", 0), _num(a, "liters", "0.000001")
    return {"molarity_mol_per_l": _f(moles / liters)}

def geo_distance(a):
    lat1, lon1 = _f(_num(a, "lat1", -90, 90)), _f(_num(a, "lon1", -180, 180))
    lat2, lon2 = _f(_num(a, "lat2", -90, 90)), _f(_num(a, "lon2", -180, 180))
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return {"distance_km": 6371.0088 * 2 * math.asin(min(1.0, math.sqrt(h))),
            "method": "haversine, mean Earth radius"}

def roman(a):
    if a.get("number") is not None:
        n = int(_num(a, "number", 1, 3999))
        table = [(1000,"M"),(900,"CM"),(500,"D"),(400,"CD"),(100,"C"),(90,"XC"),
                 (50,"L"),(40,"XL"),(10,"X"),(9,"IX"),(5,"V"),(4,"IV"),(1,"I")]
        out = ""
        for val, sym in table:
            while n >= val:
                out += sym; n -= val
        return {"roman": out}
    s = str(a.get("roman") or "").upper().strip()
    if not s or len(s) > 20 or any(c not in "IVXLCDM" for c in s):
        raise ValueError("give number 1..3999 or a valid roman numeral")
    vals = {"I":1,"V":5,"X":10,"L":50,"C":100,"D":500,"M":1000}
    total = 0
    for i, c in enumerate(s):
        total += -vals[c] if i + 1 < len(s) and vals[c] < vals[s[i + 1]] else vals[c]
    if not 1 <= total <= 3999:
        raise ValueError("roman numeral out of range")
    return {"number": total}

DOMAIN_TOOLS = {
 "loan_calc": ("Loan monthly payment, total and interest (exact Decimal)", loan),
 "compound_interest": ("Compound growth before fees/taxes/inflation", compound),
 "bmi_info": ("BMI band, general information only", bmi_info),
 "gpa_calc": ("Credit-weighted GPA", gpa),
 "recipe_scale": ("Scale recipe ingredient amounts by a factor", recipe_scale),
 "pace_calc": ("Running pace and speed", pace),
 "ohm_power": ("Ohm's law + power from any two of V/I/R/P", ohm_power),
 "ideal_gas": ("PV=nRT solve for the missing variable", ideal_gas),
 "ph_calc": ("pH <-> hydrogen-ion concentration", ph),
 "molarity_calc": ("Molarity from moles and liters", molarity),
 "geo_distance": ("Haversine distance between two coordinates (km)", geo_distance),
 "roman_numerals": ("Number <-> Roman numeral (1..3999)", roman),
}
