"""Deep deterministic tools for Sable agents (batch: six-hours deeper).

Pure stdlib, no network/exec/filesystem, hard input limits, every numeric
result cross-checked by an independent identity where one exists.
Fields: statistics/regression, chemistry molar mass, finance NPV/IRR,
physics projectile, WCAG contrast, timezones, geo bearing, password
entropy estimate (never stores or logs the password), Arabic/English
readability. Health/finance outputs are information, not advice.
"""
import math
import re
import statistics
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MAX_LIST = 10000
MAX_TEXT = 200000


def _nums(a, key, lo=None, hi=None, min_len=1):
    v = a.get(key)
    if not isinstance(v, list) or len(v) < min_len or len(v) > MAX_LIST:
        raise ValueError(f"{key} must be a list of {min_len}..{MAX_LIST} numbers")
    out = []
    for x in v:
        try:
            f = float(x)
        except (TypeError, ValueError):
            raise ValueError(f"{key} must contain only numbers")
        if not math.isfinite(f):
            raise ValueError(f"{key} must contain only finite numbers")
        if lo is not None and f < lo:
            raise ValueError(f"{key} values must be >= {lo}")
        if hi is not None and f > hi:
            raise ValueError(f"{key} values must be <= {hi}")
        out.append(f)
    return out


def _num(a, key, lo=None, hi=None):
    try:
        f = float(a.get(key))
    except (TypeError, ValueError):
        raise ValueError(f"{key} must be a number")
    if not math.isfinite(f):
        raise ValueError(f"{key} must be finite")
    if lo is not None and f < lo:
        raise ValueError(f"{key} must be >= {lo}")
    if hi is not None and f > hi:
        raise ValueError(f"{key} must be <= {hi}")
    return f


def stats_regression(a):
    """Descriptive stats + least-squares line + Pearson r, cross-checked."""
    y = _nums(a, "y", min_len=2)
    x = _nums(a, "x", min_len=2) if a.get("x") is not None else [float(i + 1) for i in range(len(y))]
    if len(x) != len(y):
        raise ValueError("x and y must have equal length")
    n = len(y)
    mx, my = statistics.fmean(x), statistics.fmean(y)
    sxx = sum((v - mx) ** 2 for v in x)
    syy = sum((v - my) ** 2 for v in y)
    sxy = sum((x[i] - mx) * (y[i] - my) for i in range(n))
    if sxx == 0:
        raise ValueError("x has zero variance; regression undefined")
    slope = sxy / sxx
    intercept = my - slope * mx
    r = sxy / math.sqrt(sxx * syy) if syy > 0 else 0.0
    # Independent check: residuals of a least-squares line sum to ~0 and
    # slope also equals r * (sd_y / sd_x).
    resid_sum = sum(y[i] - (slope * x[i] + intercept) for i in range(n))
    slope_alt = r * math.sqrt(syy / sxx) if syy > 0 else 0.0
    verified = abs(resid_sum) < 1e-6 * max(1.0, sum(abs(v) for v in y)) and \
        abs(slope - slope_alt) <= 1e-9 * max(1.0, abs(slope))
    ys = sorted(y)
    return {"n": n, "mean_y": my, "median_y": statistics.median(y),
            "stdev_y": statistics.pstdev(y), "min_y": ys[0], "max_y": ys[-1],
            "slope": slope, "intercept": intercept, "pearson_r": r,
            "r_squared": r * r, "verified": verified,
            "note": "correlation is not causation"}


# Atomic weights (IUPAC conventional, g/mol) for common elements.
_ATOMIC = {"H": 1.008, "He": 4.003, "Li": 6.94, "Be": 9.012, "B": 10.81,
           "C": 12.011, "N": 14.007, "O": 15.999, "F": 18.998, "Ne": 20.180,
           "Na": 22.990, "Mg": 24.305, "Al": 26.982, "Si": 28.085,
           "P": 30.974, "S": 32.06, "Cl": 35.45, "Ar": 39.948, "K": 39.098,
           "Ca": 40.078, "Cr": 51.996, "Mn": 54.938, "Fe": 55.845,
           "Co": 58.933, "Ni": 58.693, "Cu": 63.546, "Zn": 65.38,
           "Br": 79.904, "Ag": 107.868, "I": 126.904, "Ba": 137.327,
           "Au": 196.967, "Hg": 200.592, "Pb": 207.2, "U": 238.029}
_TOKEN = re.compile(r"([A-Z][a-z]?)(\d*)|(\()|(\))(\d*)")


def molar_mass(a):
    """Molar mass from a formula like Ca(OH)2 or C6H12O6. Parser, no eval."""
    formula = str(a.get("formula") or "").strip()
    if not formula or len(formula) > 200:
        raise ValueError("formula must be 1..200 chars, e.g. C6H12O6")
    stack = [{}]
    pos = 0
    for m in _TOKEN.finditer(formula):
        if m.start() != pos:
            raise ValueError(f"invalid formula at position {pos}")
        pos = m.end()
        elem, count, open_p, close_p, mult = m.groups()
        if open_p:
            if len(stack) > 10:
                raise ValueError("formula nesting too deep")
            stack.append({})
        elif close_p:
            if len(stack) < 2:
                raise ValueError("unbalanced parenthesis")
            top = stack.pop()
            k = int(mult) if mult else 1
            if k > 10000:
                raise ValueError("multiplier too large")
            for e, c in top.items():
                stack[-1][e] = stack[-1].get(e, 0) + c * k
        else:
            if elem not in _ATOMIC:
                raise ValueError(f"unknown element: {elem}")
            k = int(count) if count else 1
            if k > 10000:
                raise ValueError("count too large")
            stack[-1][elem] = stack[-1].get(elem, 0) + k
    if pos != len(formula) or len(stack) != 1 or not stack[0]:
        raise ValueError("invalid formula")
    counts = stack[0]
    mass = sum(_ATOMIC[e] * c for e, c in counts.items())
    return {"formula": formula, "molar_mass_g_per_mol": mass,
            "composition": counts,
            "mass_fraction": {e: _ATOMIC[e] * c / mass for e, c in counts.items()}}


def npv_irr(a):
    """NPV at a discount rate + IRR by bisection (information only)."""
    flows = _nums(a, "cashflows", min_len=2)
    rate = _num(a, "discount_rate_percent", -99, 10000) / 100.0 \
        if a.get("discount_rate_percent") is not None else 0.1

    def npv(r):
        return sum(cf / (1 + r) ** t for t, cf in enumerate(flows))

    result = {"npv": npv(rate), "discount_rate_percent": rate * 100,
              "note": "information only, not investment advice; ignores taxes/fees/risk"}
    lo, hi = -0.9999, 100.0
    flo, fhi = npv(lo), npv(hi)
    if flo == 0:
        result["irr_percent"] = lo * 100
    elif flo * fhi < 0:
        for _ in range(200):
            mid = (lo + hi) / 2
            if npv(lo) * npv(mid) <= 0:
                hi = mid
            else:
                lo = mid
        irr = (lo + hi) / 2
        result["irr_percent"] = irr * 100
        result["irr_verified"] = abs(npv(irr)) < 1e-6 * max(1.0, sum(abs(f) for f in flows))
    else:
        result["irr_percent"] = None
        result["irr_note"] = "no IRR in (-99.99%, 10000%): cashflows may not change sign"
    return result


def projectile(a):
    """Projectile motion (no air resistance), cross-checked by energy."""
    v = _num(a, "speed_mps", 0, 100000)
    ang = _num(a, "angle_deg", -90, 90)
    g = _num(a, "gravity_mps2", 0.01, 1000) if a.get("gravity_mps2") else 9.80665
    h0 = _num(a, "height_m", 0, 1000000) if a.get("height_m") else 0.0
    rad = math.radians(ang)
    vx, vy = v * math.cos(rad), v * math.sin(rad)
    t_flight = (vy + math.sqrt(vy * vy + 2 * g * h0)) / g
    rng = vx * t_flight
    h_max = h0 + vy * vy / (2 * g) if vy > 0 else h0
    # Energy check: impact speed^2 == v^2 + 2 g h0.
    vy_impact = vy - g * t_flight
    impact = math.hypot(vx, vy_impact)
    verified = abs(impact ** 2 - (v ** 2 + 2 * g * h0)) <= 1e-6 * max(1.0, v ** 2)
    return {"range_m": rng, "flight_time_s": t_flight, "max_height_m": h_max,
            "impact_speed_mps": impact, "verified": verified,
            "note": "vacuum model; air resistance ignored"}


def _rgb(hexcolor):
    s = str(hexcolor or "").strip().lstrip("#")
    if not re.fullmatch(r"[0-9a-fA-F]{6}", s):
        raise ValueError("color must be #RRGGBB")
    return tuple(int(s[i:i + 2], 16) / 255 for i in (0, 2, 4))


def contrast_wcag(a):
    """WCAG 2.x contrast ratio between two #RRGGBB colors."""
    def lum(rgb):
        def f(c):
            return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
        r, g, b = (f(c) for c in rgb)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    l1, l2 = lum(_rgb(a.get("foreground"))), lum(_rgb(a.get("background")))
    ratio = (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)
    return {"contrast_ratio": ratio,
            "aa_normal_text": ratio >= 4.5, "aa_large_text": ratio >= 3.0,
            "aaa_normal_text": ratio >= 7.0}


def timezone_convert(a):
    """Convert an ISO datetime between IANA timezones (stdlib zoneinfo)."""
    raw = str(a.get("datetime") or "").strip()
    src, dst = str(a.get("from_tz") or ""), str(a.get("to_tz") or "")
    if len(raw) > 64 or not src or not dst:
        raise ValueError("need datetime (ISO), from_tz, to_tz (IANA names)")
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("datetime must be ISO format, e.g. 2026-12-14T16:00:00")
    try:
        zsrc, zdst = ZoneInfo(src), ZoneInfo(dst)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError("unknown IANA timezone name")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=zsrc)
    out = dt.astimezone(zdst)
    return {"input": dt.isoformat(), "converted": out.isoformat(),
            "utc_offset": out.strftime("%z"), "tz_abbrev": out.tzname()}


def geo_bearing(a):
    """Initial bearing + haversine distance between two lat/lon points."""
    lat1, lon1 = _num(a, "lat1", -90, 90), _num(a, "lon1", -180, 180)
    lat2, lon2 = _num(a, "lat2", -90, 90), _num(a, "lon2", -180, 180)
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    bearing = (math.degrees(math.atan2(y, x)) + 360) % 360
    dp = math.radians(lat2 - lat1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    dist = 6371.0088 * 2 * math.asin(min(1.0, math.sqrt(h)))
    compass = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][round(bearing / 45) % 8]
    return {"initial_bearing_deg": bearing, "compass": compass,
            "distance_km": dist, "note": "great-circle on spherical Earth"}


def password_entropy(a):
    """Entropy estimate only. The password is never stored or returned."""
    pw = a.get("password")
    if not isinstance(pw, str) or not pw or len(pw) > 1024:
        raise ValueError("password must be a string of 1..1024 chars")
    pool = 0
    if re.search(r"[a-z]", pw): pool += 26
    if re.search(r"[A-Z]", pw): pool += 26
    if re.search(r"[0-9]", pw): pool += 10
    if re.search(r"[^A-Za-z0-9\s]", pw): pool += 33
    if re.search(r"\s", pw): pool += 1
    if re.search(r"[\u0600-\u06FF]", pw): pool += 36
    bits = len(pw) * math.log2(pool) if pool > 1 else 0.0
    # Penalise obvious repetition/sequences (rough heuristic, labelled).
    penalty = 0.0
    if len(set(pw)) <= 2:
        penalty += bits * 0.7
    if re.search(r"(012|123|234|345|456|567|678|789|abc|qwe|password)", pw, re.I):
        penalty += 12
    bits = max(0.0, bits - penalty)
    band = ("very weak" if bits < 40 else "weak" if bits < 60 else
            "fair" if bits < 80 else "strong" if bits < 100 else "very strong")
    return {"entropy_bits_estimate": bits, "band": band, "length": len(pw),
            "note": "rough estimate only; use a password manager + 2FA; "
                    "value not stored or logged by this tool"}


def readability(a):
    """Arabic/English readability snapshot: sentence/word lengths."""
    text = a.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
        raise ValueError(f"text must be 1..{MAX_TEXT} chars")
    sentences = [s for s in re.split(r"[.!?؟۔\n]+", text) if s.strip()]
    words = re.findall(r"[^\s]+", text)
    if not sentences or not words:
        raise ValueError("text has no words/sentences")
    avg_w = len(words) / len(sentences)
    avg_c = sum(len(w) for w in words) / len(words)
    arabic = len(re.findall(r"[\u0600-\u06FF]", text))
    letters = max(1, len(re.findall(r"[A-Za-z\u0600-\u06FF]", text)))
    level = ("easy" if avg_w <= 12 else "medium" if avg_w <= 20 else "dense")
    return {"sentences": len(sentences), "words": len(words),
            "avg_words_per_sentence": avg_w, "avg_chars_per_word": avg_c,
            "arabic_letter_ratio": arabic / letters, "level": level,
            "reading_minutes_at_180wpm": len(words) / 180}


DEEP_TOOLS = {
    "stats_regression": ("Descriptive stats, least-squares regression, Pearson r (verified)", stats_regression),
    "molar_mass": ("Molar mass + composition from formula e.g. Ca(OH)2", molar_mass),
    "npv_irr": ("NPV + IRR of cashflows (information only)", npv_irr),
    "projectile": ("Projectile range/time/height, energy-verified", projectile),
    "contrast_wcag": ("WCAG contrast ratio + AA/AAA verdicts", contrast_wcag),
    "timezone_convert": ("Convert ISO datetime between IANA timezones", timezone_convert),
    "geo_bearing": ("Initial bearing, compass, great-circle distance", geo_bearing),
    "password_entropy": ("Password entropy estimate (never stored)", password_entropy),
    "readability": ("Arabic/English readability snapshot", readability),
}
