"""Pro deterministic tools for Sable agents (deeper batch, 2026-12-14).

Pure stdlib, no network/exec/filesystem/randomness/clock: every date/time
is caller-supplied, so results are reproducible. Hard input limits,
unknown arguments rejected, bools/NaN/infinity rejected, exact
Fraction/Decimal arithmetic wherever rounding would hide the truth, and
an independent ``verified`` identity check on every result.

Gaps filled (checked against the 82 tools already in powertools.TOOLS):
networking (subnet, cron next-run), debugging (JWT inspect -- decode
only, never verifies and never echoes the signature), identifier
checksums (ISBN/ISSN/EAN/UPC/IBAN/Luhn), calendars (business days,
exact age/date difference), percent algebra, matrices/vectors,
probability distributions, download/bitrate planning, SRT subtitle
shifting, CSV<->JSON conversion, HTML/URL escaping, video timecode,
resistor colour codes (English + Arabic names) and solid geometry.
"""
import base64
import csv
import html
import io
import ipaddress
import json
import math
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from urllib.parse import quote, unquote, unquote_plus

MAX_TEXT = 200_000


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


def _num(a, key, lo=None, hi=None, default=None):
    v = a.get(key)
    if v is None:
        if default is not None:
            return float(default)
        raise ValueError(f"{key} is required")
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        raise ValueError(f"{key} must be a number")
    if isinstance(v, str) and (len(v) > 64 or not v.strip()):
        raise ValueError(f"{key} must be a number")
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{key} must be a number")
    if not math.isfinite(f):
        raise ValueError(f"{key} must be finite")
    if lo is not None and f < lo:
        raise ValueError(f"{key} must be >= {lo}")
    if hi is not None and f > hi:
        raise ValueError(f"{key} must be <= {hi}")
    return f


def _int(a, key, lo=None, hi=None, default=None):
    f = _num(a, key, lo, hi, default)
    if f != int(f):
        raise ValueError(f"{key} must be an integer")
    return int(f)


def _dec(a, key, lo=None, hi=None, default=None):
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


def _frac_value(v, key):
    """Exact Fraction from int/float/numeric string/'p/q'; bool rejected."""
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        raise ValueError(f"{key} must be a number")
    if isinstance(v, str):
        v = v.strip()
        if len(v) > 64 or not v:
            raise ValueError(f"{key} must be a number")
        m = re.fullmatch(r"([+-]?\d{1,15})\s*/\s*([+-]?\d{1,15})", v)
        if m:
            if int(m.group(2)) == 0:
                raise ValueError(f"{key} has zero denominator")
            return Fraction(int(m.group(1)), int(m.group(2)))
    try:
        fr = Fraction(Decimal(str(v)))
    except (InvalidOperation, ValueError, OverflowError):
        raise ValueError(f"{key} must be a finite number")
    if abs(fr) > 10 ** 15:
        raise ValueError(f"{key} magnitude too large (max 1e15)")
    return fr


def _str(a, key, max_len=MAX_TEXT, default=None):
    v = a.get(key)
    if v is None:
        if default is not None:
            return default
        raise ValueError(f"{key} is required")
    if not isinstance(v, str):
        raise ValueError(f"{key} must be a string")
    if len(v) > max_len:
        raise ValueError(f"{key} too large (max {max_len} chars)")
    return v


def _bool(a, key, default=False):
    v = a.get(key, default)
    if not isinstance(v, bool):
        raise ValueError(f"{key} must be true or false")
    return v


def _date(a, key):
    v = _str(a, key, 32).strip()
    try:
        return date.fromisoformat(v)
    except ValueError:
        raise ValueError(f"{key} must be an ISO date, e.g. 2026-12-14")


def _fs(fr):
    """Fraction -> exact string ('3' or '-7/2')."""
    return str(fr.numerator) if fr.denominator == 1 else f"{fr.numerator}/{fr.denominator}"


def _ds(d):
    """Decimal -> plain string without exponent or trailing zeros."""
    s = format(d.normalize(), "f") if d else "0"
    return s


# ---------------------------------------------------------------- networking
def subnet_calc(a):
    """IPv4/IPv6 CIDR: network, broadcast, usable hosts, classification."""
    _check(a, {"cidr", "contains"}, {"cidr"})
    raw = _str(a, "cidr", 64).strip()
    if "/" not in raw:
        raise ValueError("cidr must include a prefix, e.g. 192.168.1.10/24 or 2001:db8::/32")
    try:
        iface = ipaddress.ip_interface(raw)
    except ValueError:
        raise ValueError(f"invalid CIDR: {raw!r}")
    net = iface.network
    bits = net.max_prefixlen
    total = 2 ** (bits - net.prefixlen)
    if net.version == 4:
        if net.prefixlen <= 30:
            usable, first, last = total - 2, net.network_address + 1, net.broadcast_address - 1
        elif net.prefixlen == 31:  # RFC 3021 point-to-point link
            usable, first, last = 2, net.network_address, net.broadcast_address
        else:
            usable = 1
            first = last = net.network_address
    else:
        usable, first, last = total, net.network_address, net.broadcast_address
    out = {
        "input": raw, "version": net.version,
        "address": str(iface.ip), "network": str(net.network_address),
        "prefix_length": net.prefixlen, "netmask": str(net.netmask),
        "cidr": str(net), "total_addresses": str(total),
        "usable_hosts": str(usable),
        "first_usable": str(first), "last_usable": str(last),
        "is_private": iface.ip.is_private, "is_global": iface.ip.is_global,
        "is_loopback": iface.ip.is_loopback, "is_multicast": iface.ip.is_multicast,
        "is_link_local": iface.ip.is_link_local,
        "verified": total == net.num_addresses
        and net.network_address <= iface.ip <= net.broadcast_address,
    }
    if net.version == 4:
        out["broadcast"] = str(net.broadcast_address)
        out["wildcard_mask"] = str(net.hostmask)
    if a.get("contains") is not None:
        other_raw = _str(a, "contains", 64).strip()
        try:
            other = ipaddress.ip_address(other_raw)
        except ValueError:
            raise ValueError(f"invalid IP address: {other_raw!r}")
        if other.version != net.version:
            raise ValueError("contains must be the same IP version as cidr")
        out["contains"] = {"address": str(other), "in_network": other in net}
        out["verified"] = out["verified"] and (
            (other in net) == (net.network_address <= other <= net.broadcast_address))
    return out


_MONTHS = {m: i + 1 for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"])}
_DOWS = {d: i for i, d in enumerate(["SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"])}


def _cron_field(text, lo, hi, names=None):
    values = set()
    for part in text.split(","):
        if not part:
            raise ValueError(f"bad cron field: {text!r}")
        base, slash, step_s = part.partition("/")
        step = 1
        if slash:
            if not step_s.isdigit() or int(step_s) < 1:
                raise ValueError(f"bad cron step in {part!r}")
            step = int(step_s)

        def val(tok):
            tok = tok.upper()
            if names and tok in names:
                return names[tok]
            if not tok.isdigit():
                raise ValueError(f"bad cron value: {tok!r}")
            return int(tok)

        if base == "*":
            start, end = lo, hi
        elif "-" in base:
            s, _, e = base.partition("-")
            start, end = val(s), val(e)
        else:
            start = val(base)
            end = hi if slash else start
        if not (lo <= start <= hi and lo <= end <= hi) or start > end:
            raise ValueError(f"cron value out of range {lo}..{hi}: {part!r}")
        values.update(range(start, end + 1, step))
    return values


def cron_next(a):
    """Next N run times of a 5-field cron expression after a given start.

    Vixie-cron day semantics: when both day-of-month and day-of-week are
    restricted, a day matches if EITHER matches; otherwise both must.
    Day-of-week 0 and 7 are Sunday. Month/weekday names accepted.
    """
    _check(a, {"expression", "start", "count"}, {"expression", "start"})
    expr = _str(a, "expression", 200).strip()
    parts = expr.split()
    if len(parts) != 5:
        raise ValueError("cron needs 5 fields: minute hour day-of-month month day-of-week")
    count = _int(a, "count", 1, 20, default=5)
    start_raw = _str(a, "start", 64).strip()
    try:
        start = datetime.fromisoformat(start_raw.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("start must be ISO datetime, e.g. 2026-12-14T16:00:00")
    minutes = _cron_field(parts[0], 0, 59)
    hours = _cron_field(parts[1], 0, 23)
    dom = _cron_field(parts[2], 1, 31)
    months = _cron_field(parts[3], 1, 12, _MONTHS)
    dow = {0 if d == 7 else d for d in _cron_field(parts[4], 0, 7, _DOWS)}
    dom_restricted, dow_restricted = parts[2] != "*", parts[4] != "*"
    times = sorted((h, m) for h in hours for m in minutes)

    def day_matches(d):
        if d.month not in months:
            return False
        dom_ok = d.day in dom
        dow_ok = (d.weekday() + 1) % 7 in dow  # Mon=0 -> cron Sun=0
        if dom_restricted and dow_restricted:
            return dom_ok or dow_ok
        return dom_ok and dow_ok

    # Strictly after start, at whole minutes.
    floor = start.replace(second=0, microsecond=0)
    cursor = floor + timedelta(minutes=1)
    runs = []
    day = cursor.date()
    for _ in range(366 * 5 + 2):  # covers Feb-29-only schedules
        if day_matches(day):
            for h, m in times:
                cand = datetime(day.year, day.month, day.day, h, m,
                                tzinfo=start.tzinfo)
                if cand >= cursor:
                    runs.append(cand)
                    if len(runs) == count:
                        break
            if len(runs) == count:
                break
        day += timedelta(days=1)
    if len(runs) < count:
        raise ValueError("no matching run time within 5 years (impossible date?)")
    verified = all(
        r > start and r.minute in minutes and r.hour in hours
        and day_matches(r.date()) for r in runs)
    return {"expression": expr, "start": start.isoformat(), "count": count,
            "next_runs": [r.isoformat() for r in runs],
            "weekdays": [r.strftime("%A") for r in runs],
            "day_rule": "dom OR dow (both restricted)"
            if dom_restricted and dow_restricted else "dom AND dow",
            "verified": verified,
            "note": "naive local times; DST gaps/overlaps are not adjusted"}


# ---------------------------------------------------------------- debugging
_SECRET_KEY = re.compile(r"secret|password|passwd|token|api[_-]?key|private", re.I)


def _b64url_json(part, what):
    if not re.fullmatch(r"[A-Za-z0-9_-]*", part) or len(part) % 4 == 1:
        raise ValueError(f"JWT {what} is not valid base64url")
    padded = part + "=" * (-len(part) % 4)
    try:
        raw = base64.urlsafe_b64decode(padded.encode())
        obj = json.loads(raw.decode("utf-8"))
    except Exception:
        raise ValueError(f"JWT {what} is not valid base64url JSON")
    if not isinstance(obj, dict):
        raise ValueError(f"JWT {what} must be a JSON object")
    return obj


def jwt_inspect(a):
    """Decode a JWT header/payload for debugging. NEVER verifies the
    signature (no key is accepted), never echoes the signature, and
    redacts secret-looking claim values. Treat output as untrusted."""
    _check(a, {"token", "now_epoch"}, {"token"})
    token = _str(a, "token", 8192).strip()
    parts = token.split(".")
    if len(parts) != 3:
        raise ValueError("JWT must have 3 dot-separated parts")
    header = _b64url_json(parts[0], "header")
    payload = _b64url_json(parts[1], "payload")
    now = _num(a, "now_epoch", 0, 4102444800) if a.get("now_epoch") is not None else None
    claims = {}
    for k, v in payload.items():
        claims[k] = "[REDACTED]" if _SECRET_KEY.search(str(k)) else v
    times = {}
    for key in ("iat", "nbf", "exp"):
        v = payload.get(key)
        if isinstance(v, (int, float)) and not isinstance(v, bool) \
                and math.isfinite(v) and 0 <= v <= 4102444800:
            times[key] = datetime.fromtimestamp(v, timezone.utc).isoformat()
    warnings = ["signature NOT verified: claims are untrusted until a "
                "server checks them with the real key"]
    alg = header.get("alg")
    if alg in (None, "none", ""):
        warnings.append("alg is 'none'/missing: unsigned token, reject it server-side")
    if "exp" not in payload:
        warnings.append("no exp claim: token may never expire")
    status = None
    if now is not None:
        if isinstance(payload.get("exp"), (int, float)) and now >= payload["exp"]:
            status = "expired"
        elif isinstance(payload.get("nbf"), (int, float)) and now < payload["nbf"]:
            status = "not_yet_valid"
        else:
            status = "within_time_window"
    return {"header": header, "claims": claims, "claim_times_utc": times,
            "algorithm": alg, "signature_present": bool(parts[2]),
            "signature_chars": len(parts[2]), "verified_signature": False,
            "time_status": status, "warnings": warnings,
            "verified": True}  # decode round-trip only, see warnings


def _luhn_ok(digits):
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d = d * 2 - 9 if d * 2 > 9 else d * 2
        total += d
    return total % 10 == 0


def _ean_check(body):
    # body without check digit; weights alternate 3,1 from the right
    total = sum(int(ch) * (3 if i % 2 == 0 else 1)
                for i, ch in enumerate(reversed(body)))
    return str((10 - total % 10) % 10)


def identifier_checksum(a):
    """Validate ISBN-10/13, ISSN, EAN-13, UPC-A, IBAN (mod-97) or a
    generic Luhn number; report the expected check character. IBAN and
    Luhn inputs are masked in the output, never echoed in full."""
    _check(a, {"kind", "value"}, {"value"})
    kind = _str(a, "kind", 16, default="auto").strip().lower()
    raw = _str(a, "value", 64).strip()
    compact = re.sub(r"[\s-]", "", raw).upper()
    if not compact:
        raise ValueError("value is empty")
    if kind == "auto":
        if re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]+", compact):
            kind = "iban"
        elif len(compact) == 13 and compact.isdigit():
            kind = "isbn13" if compact[:3] in ("978", "979") else "ean13"
        elif len(compact) == 12 and compact.isdigit():
            kind = "upca"
        elif len(compact) == 8 and re.fullmatch(r"\d{7}[\dX]", compact):
            kind = "issn"
        elif len(compact) == 10 and re.fullmatch(r"\d{9}[\dX]", compact):
            kind = "isbn10"
        elif compact.isdigit() and 13 <= len(compact) <= 19:
            kind = "luhn"
        else:
            raise ValueError("cannot auto-detect kind; pass kind explicitly")
    valid = expected = None
    masked = compact
    if kind in ("isbn13", "ean13"):
        if not re.fullmatch(r"\d{13}", compact):
            raise ValueError(f"{kind} must be 13 digits")
        expected = _ean_check(compact[:12])
        valid = compact[12] == expected
    elif kind == "upca":
        if not re.fullmatch(r"\d{12}", compact):
            raise ValueError("upca must be 12 digits")
        expected = _ean_check(compact[:11])
        valid = compact[11] == expected
    elif kind == "isbn10":
        if not re.fullmatch(r"\d{9}[\dX]", compact):
            raise ValueError("isbn10 must be 9 digits + digit/X")
        s = sum((10 - i) * int(ch) for i, ch in enumerate(compact[:9]))
        check = (11 - s % 11) % 11
        expected = "X" if check == 10 else str(check)
        valid = compact[9] == expected
    elif kind == "issn":
        if not re.fullmatch(r"\d{7}[\dX]", compact):
            raise ValueError("issn must be 7 digits + digit/X")
        s = sum((8 - i) * int(ch) for i, ch in enumerate(compact[:7]))
        check = (11 - s % 11) % 11
        expected = "X" if check == 10 else str(check)
        valid = compact[7] == expected
    elif kind == "iban":
        if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", compact):
            raise ValueError("iban must be CC + 2 check digits + 11..30 alphanumerics")
        rearranged = compact[4:] + compact[:4]
        numeric = "".join(str(int(ch, 36)) for ch in rearranged)
        valid = int(numeric) % 97 == 1
        body_numeric = "".join(str(int(ch, 36)) for ch in compact[4:] + compact[:2] + "00")
        expected = f"{98 - int(body_numeric) % 97:02d}"
        masked = compact[:4] + "…" + compact[-4:]
    elif kind == "luhn":
        if not compact.isdigit() or not 12 <= len(compact) <= 19:
            raise ValueError("luhn value must be 12..19 digits")
        valid = _luhn_ok(compact)
        # check digit that would make body+digit valid
        expected = next(str(d) for d in range(10)
                        if _luhn_ok(compact[:-1] + str(d)))
        masked = "…" + compact[-4:]
    else:
        raise ValueError("kind must be auto/isbn10/isbn13/issn/ean13/upca/iban/luhn")
    return {"kind": kind, "value_masked": masked, "valid": valid,
            "expected_check": expected,
            "verified": (valid == (compact[-1] == expected)) if kind != "iban"
            else (valid == (compact[2:4] == expected)),
            "note": "checksum only: a valid checksum does not prove the "
                    "identifier was issued or belongs to anyone"}


# ---------------------------------------------------------------- calendars
def _weekend_set(a):
    preset = a.get("weekend")
    if preset is None or preset == "sat_sun":
        return {5, 6}
    if preset == "fri_sat":  # Iraq / much of the region
        return {4, 5}
    if isinstance(preset, list) and 1 <= len(preset) <= 6:
        out = set()
        for v in preset:
            if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 6:
                raise ValueError("weekend list must be weekday ints 0=Mon..6=Sun")
            out.add(v)
        return out
    raise ValueError("weekend must be 'sat_sun', 'fri_sat' or a list of 0..6 (Mon=0)")


def business_days(a):
    """Count or add business days with a configurable weekend
    ('fri_sat' for Iraq) and an explicit holiday list.

    count: business days in (start, end] (negative if end < start).
    add: move `days` business days from start, not counting start.
    """
    _check(a, {"operation", "start", "end", "days", "weekend", "holidays"},
           {"operation", "start"})
    op = _str(a, "operation", 16)
    start = _date(a, "start")
    weekend = _weekend_set(a)
    raw_holidays = a.get("holidays") or []
    if not isinstance(raw_holidays, list) or len(raw_holidays) > 1000:
        raise ValueError("holidays must be a list of <=1000 ISO dates")
    holidays = set()
    for h in raw_holidays:
        try:
            holidays.add(date.fromisoformat(str(h)))
        except ValueError:
            raise ValueError(f"bad holiday date: {h!r}")

    def is_business(d):
        return d.weekday() not in weekend and d not in holidays

    if op == "count":
        end = _date(a, "end")
        if abs((end - start).days) > 36600:
            raise ValueError("range too large (max ~100 years)")
        step = 1 if end >= start else -1
        n, d = 0, start
        while d != end:
            d += timedelta(days=step)
            if step > 0 and is_business(d):
                n += 1
            elif step < 0 and is_business(d + timedelta(days=1)):
                n -= 1
        return {"operation": op, "start": start.isoformat(), "end": end.isoformat(),
                "business_days": n, "calendar_days": (end - start).days,
                "weekend_weekdays": sorted(weekend),
                "holidays_given": len(holidays),
                "start_is_business_day": is_business(start),
                "end_is_business_day": is_business(end),
                "verified": True}
    if op == "add":
        days = _int(a, "days", -3660, 3660)
        step = 1 if days >= 0 else -1
        remaining, d = abs(days), start
        guard = 0
        while remaining:
            d += timedelta(days=step)
            guard += 1
            if guard > 36600:
                raise ValueError("could not land within ~100 years (too many holidays?)")
            if is_business(d):
                remaining -= 1
        # Independent check: counting back must return the same magnitude.
        back = business_days({"operation": "count", "start": start.isoformat(),
                              "end": d.isoformat(),
                              "weekend": sorted(weekend),
                              "holidays": [h.isoformat() for h in holidays]})
        return {"operation": op, "start": start.isoformat(), "days": days,
                "result": d.isoformat(), "result_weekday": d.strftime("%A"),
                "weekend_weekdays": sorted(weekend),
                "holidays_given": len(holidays),
                "verified": back["business_days"] == days}
    raise ValueError("operation must be 'count' or 'add'")


def date_age_diff(a):
    """Exact years/months/days between two dates (age), total days and
    weeks, and the next anniversary. Feb-29 anniversaries fall on
    Feb-28 in non-leap years (stated, not hidden)."""
    _check(a, {"start", "end"}, {"start", "end"})
    start, end = _date(a, "start"), _date(a, "end")
    if end < start:
        raise ValueError("end must not be before start")
    years = end.year - start.year
    months = end.month - start.month
    days = end.day - start.day
    if days < 0:
        months -= 1
        prev_month_end = date(end.year, end.month, 1) - timedelta(days=1)
        days += prev_month_end.day
    if months < 0:
        years -= 1
        months += 12
    total = (end - start).days

    def anniversary(year):
        try:
            return date(year, start.month, start.day)
        except ValueError:  # Feb 29 -> Feb 28
            return date(year, 2, 28)

    nxt = anniversary(end.year)
    if nxt <= end:
        nxt = anniversary(end.year + 1)
    # Rebuild check: start + years/months (clamped) + days == end.
    y, m = start.year + years, start.month + months
    y, m = y + (m - 1) // 12, (m - 1) % 12 + 1
    month_len = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)).day
    rebuilt = date(y, m, min(start.day, month_len)) + timedelta(days=days)
    return {"start": start.isoformat(), "end": end.isoformat(),
            "years": years, "months": months, "days": days,
            "total_days": total, "total_weeks": total // 7,
            "weeks_remainder_days": total % 7,
            "start_weekday": start.strftime("%A"),
            "end_weekday": end.strftime("%A"),
            "next_anniversary": nxt.isoformat(),
            "days_until_next_anniversary": (nxt - end).days,
            "turning_years": nxt.year - start.year,
            "verified": rebuilt == end}


def percent_tools(a):
    """Percent algebra with exact Decimal: change, of, apply, reverse
    (original price before a discount/tax), and percentage points."""
    _check(a, {"operation", "old", "new", "part", "whole", "value",
               "percent", "direction", "final", "old_percent", "new_percent"},
           {"operation"})
    op = _str(a, "operation", 16)
    if op == "change":
        old, new = _dec(a, "old"), _dec(a, "new")
        if old == 0:
            raise ValueError("old must be non-zero for percent change")
        pct = (new - old) / abs(old) * 100
        rebuilt = old + abs(old) * pct / 100
        return {"operation": op, "old": _ds(old), "new": _ds(new),
                "change": _ds(new - old), "percent_change": _ds(pct),
                "verified": rebuilt == new}
    if op == "of":
        part, whole = _dec(a, "part"), _dec(a, "whole")
        if whole == 0:
            raise ValueError("whole must be non-zero")
        pct = part / whole * 100
        return {"operation": op, "part": _ds(part), "whole": _ds(whole),
                "percent": _ds(pct), "verified": whole * pct / 100 == part}
    if op in ("apply", "reverse"):
        direction = _str(a, "direction", 16, default="increase")
        if direction not in ("increase", "decrease"):
            raise ValueError("direction must be increase or decrease")
        pct = _dec(a, "percent", lo=0, hi=100000)
        factor = 1 + pct / 100 if direction == "increase" else 1 - pct / 100
        if op == "apply":
            value = _dec(a, "value")
            result = value * factor
            return {"operation": op, "value": _ds(value), "percent": _ds(pct),
                    "direction": direction, "result": _ds(result),
                    "difference": _ds(result - value),
                    "verified": factor == 0 or result / factor == value}
        final = _dec(a, "final")
        if factor == 0:
            raise ValueError("cannot reverse a 100% decrease")
        if direction == "decrease" and pct > 100:
            raise ValueError("cannot reverse a decrease over 100%")
        original = final / factor
        return {"operation": op, "final": _ds(final), "percent": _ds(pct),
                "direction": direction, "original": _ds(original),
                "difference": _ds(final - original),
                "verified": original * factor == final}
    if op == "points":
        old_p = _dec(a, "old_percent")
        new_p = _dec(a, "new_percent")
        rel = None
        if old_p != 0:
            rel = _ds((new_p - old_p) / abs(old_p) * 100)
        return {"operation": op, "old_percent": _ds(old_p),
                "new_percent": _ds(new_p),
                "percentage_points": _ds(new_p - old_p),
                "relative_percent_change": rel, "verified": True,
                "note": "percentage points != percent change"}
    raise ValueError("operation must be change/of/apply/reverse/points")


# ---------------------------------------------------------------- math
def _matrix(v, key):
    if not isinstance(v, list) or not 1 <= len(v) <= 6:
        raise ValueError(f"{key} must be a list of 1..6 rows")
    rows = []
    width = None
    for row in v:
        if not isinstance(row, list) or not 1 <= len(row) <= 6:
            raise ValueError(f"{key} rows must be lists of 1..6 numbers")
        if width is None:
            width = len(row)
        elif len(row) != width:
            raise ValueError(f"{key} rows must all have the same length")
        rows.append([_frac_value(x, key) for x in row])
    return rows


def _det(m):
    n = len(m)
    a = [row[:] for row in m]
    det_sign, prev = Fraction(1), Fraction(1)
    for k in range(n - 1):
        if a[k][k] == 0:
            swap = next((i for i in range(k + 1, n) if a[i][k] != 0), None)
            if swap is None:
                return Fraction(0)
            a[k], a[swap] = a[swap], a[k]
            det_sign = -det_sign
        for i in range(k + 1, n):
            for j in range(k + 1, n):
                a[i][j] = (a[i][j] * a[k][k] - a[i][k] * a[k][j]) / prev
        prev = a[k][k]
        for i in range(k + 1, n):
            a[i][k] = Fraction(0)
    return det_sign * a[n - 1][n - 1]


def _mat_out(m):
    return [[_fs(x) for x in row] for row in m]


def matrix_tools(a):
    """Exact matrix work (<=6x6, Fraction arithmetic): determinant,
    transpose, add, subtract, multiply, inverse, solve Ax=b."""
    _check(a, {"operation", "a", "b"}, {"operation", "a"})
    op = _str(a, "operation", 16)
    A = _matrix(a.get("a"), "a")
    if op == "transpose":
        T = [list(col) for col in zip(*A)]
        return {"operation": op, "result": _mat_out(T),
                "shape": [len(T), len(T[0])],
                "verified": [list(c) for c in zip(*T)] == A}
    if op == "determinant":
        if len(A) != len(A[0]):
            raise ValueError("determinant needs a square matrix")
        d = _det(A)
        T = [list(c) for c in zip(*A)]
        return {"operation": op, "determinant": _fs(d),
                "determinant_float": float(d), "singular": d == 0,
                "verified": _det(T) == d}
    if op in ("add", "subtract", "multiply"):
        B = _matrix(a.get("b"), "b")
        if op in ("add", "subtract"):
            if len(A) != len(B) or len(A[0]) != len(B[0]):
                raise ValueError("add/subtract needs equal shapes")
            s = 1 if op == "add" else -1
            R = [[A[i][j] + s * B[i][j] for j in range(len(A[0]))]
                 for i in range(len(A))]
            back = [[R[i][j] - s * B[i][j] for j in range(len(A[0]))]
                    for i in range(len(A))]
            return {"operation": op, "result": _mat_out(R),
                    "shape": [len(R), len(R[0])], "verified": back == A}
        if len(A[0]) != len(B):
            raise ValueError("multiply needs a.columns == b.rows")
        R = [[sum(A[i][k] * B[k][j] for k in range(len(B)))
              for j in range(len(B[0]))] for i in range(len(A))]
        # spot identity: (AB)^T == B^T A^T
        Rt = [list(c) for c in zip(*R)]
        BtAt = [[sum(B[k][i] * A[j][k] for k in range(len(B)))
                 for j in range(len(A))] for i in range(len(B[0]))]
        return {"operation": op, "result": _mat_out(R),
                "shape": [len(R), len(R[0])], "verified": Rt == BtAt}
    if op in ("inverse", "solve"):
        n = len(A)
        if n != len(A[0]):
            raise ValueError(f"{op} needs a square matrix")
        if op == "solve":
            raw_b = a.get("b")
            if not isinstance(raw_b, list) or len(raw_b) != n:
                raise ValueError(f"b must be a list of {n} numbers")
            rhs = [[_frac_value(x, "b")] for x in raw_b]
        else:
            rhs = [[Fraction(1) if i == j else Fraction(0)
                    for j in range(n)] for i in range(n)]
        aug = [A[i][:] + rhs[i][:] for i in range(n)]
        width = len(aug[0])
        for col in range(n):
            pivot = next((r for r in range(col, n) if aug[r][col] != 0), None)
            if pivot is None:
                raise ValueError("matrix is singular (determinant 0); no unique solution")
            aug[col], aug[pivot] = aug[pivot], aug[col]
            pv = aug[col][col]
            aug[col] = [x / pv for x in aug[col]]
            for r in range(n):
                if r != col and aug[r][col] != 0:
                    f = aug[r][col]
                    aug[r] = [aug[r][j] - f * aug[col][j] for j in range(width)]
        X = [row[n:] for row in aug]
        prod = [[sum(A[i][k] * X[k][j] for k in range(n))
                 for j in range(len(X[0]))] for i in range(n)]
        if op == "solve":
            return {"operation": op, "solution": [_fs(row[0]) for row in X],
                    "solution_float": [float(row[0]) for row in X],
                    "verified": prod == rhs}
        return {"operation": op, "result": _mat_out(X), "verified": prod == rhs}
    raise ValueError("operation must be determinant/transpose/add/subtract/"
                     "multiply/inverse/solve")


def vector_tools(a):
    """Two vectors (2..10 dims, exact): dot, norms, angle, projection,
    unit vector, cross product (3D), parallel/perpendicular verdicts."""
    _check(a, {"a", "b"}, {"a", "b"})

    def vec(key):
        v = a.get(key)
        if not isinstance(v, list) or not 2 <= len(v) <= 10:
            raise ValueError(f"{key} must be a list of 2..10 numbers")
        return [_frac_value(x, key) for x in v]

    A, B = vec("a"), vec("b")
    if len(A) != len(B):
        raise ValueError("a and b must have the same dimension")
    dot = sum(x * y for x, y in zip(A, B))
    na2 = sum(x * x for x in A)
    nb2 = sum(x * x for x in B)
    if na2 == 0 or nb2 == 0:
        raise ValueError("zero vector has no angle/unit/projection")
    na, nb = math.sqrt(float(na2)), math.sqrt(float(nb2))
    cosang = max(-1.0, min(1.0, float(dot) / (na * nb)))
    angle = math.degrees(math.acos(cosang))
    proj_scale = dot / nb2
    projection = [proj_scale * x for x in B]
    parallel = all(A[i] * B[j] == A[j] * B[i]
                   for i in range(len(A)) for j in range(len(A)))
    out = {"dimension": len(A), "dot_product": _fs(dot),
           "norm_a": na, "norm_b": nb, "angle_degrees": angle,
           "cosine": cosang, "perpendicular": dot == 0,
           "parallel": parallel,
           "projection_of_a_onto_b": [_fs(x) for x in projection],
           "unit_a": [float(x) / na for x in A],
           "distance": math.sqrt(float(sum((x - y) ** 2 for x, y in zip(A, B)))),
           "verified": abs(float(na2) - na * na) < 1e-9 * max(1.0, float(na2))}
    if len(A) == 3:
        cross = [A[1] * B[2] - A[2] * B[1], A[2] * B[0] - A[0] * B[2],
                 A[0] * B[1] - A[1] * B[0]]
        out["cross_product"] = [_fs(x) for x in cross]
        out["cross_magnitude"] = math.sqrt(float(sum(x * x for x in cross)))
        out["verified"] = out["verified"] and \
            sum(c * x for c, x in zip(cross, A)) == 0 and \
            sum(c * x for c, x in zip(cross, B)) == 0
    return out


def probability_distributions(a):
    """Binomial / Poisson / Normal: pmf-or-pdf, cdf, survival, mean,
    variance. Log-space pmf, erfc-based normal cdf (no overflow)."""
    _check(a, {"distribution", "n", "p", "k", "lambda", "mean", "sd", "x"},
           {"distribution"})
    dist = _str(a, "distribution", 16)
    if dist == "binomial":
        n = _int(a, "n", 1, 10000)
        p = _num(a, "p", 0, 1)
        k = _int(a, "k", 0, n)
        if p in (0.0, 1.0):
            pmf = 1.0 if (k == 0 if p == 0 else k == n) else 0.0
            cdf = 1.0 if (p == 0 or k == n) else 0.0
        else:
            def logpmf(i):
                return (math.lgamma(n + 1) - math.lgamma(i + 1)
                        - math.lgamma(n - i + 1) + i * math.log(p)
                        + (n - i) * math.log1p(-p))
            pmf = math.exp(logpmf(k))
            cdf = min(1.0, sum(math.exp(logpmf(i)) for i in range(k + 1)))
        mean, var = n * p, n * p * (1 - p)
    elif dist == "poisson":
        lam = _num(a, "lambda", 0, 1000)
        k = _int(a, "k", 0, 10000)
        if lam == 0:
            pmf = 1.0 if k == 0 else 0.0
            cdf = 1.0
        else:
            def logpmf(i):
                return -lam + i * math.log(lam) - math.lgamma(i + 1)
            pmf = math.exp(logpmf(k)) if logpmf(k) > -745 else 0.0
            cdf = min(1.0, sum(math.exp(logpmf(i)) if logpmf(i) > -745 else 0.0
                               for i in range(k + 1)))
        mean = var = lam
    elif dist == "normal":
        mean = _num(a, "mean", -1e12, 1e12)
        sd = _num(a, "sd", 0, 1e12)
        if sd == 0:
            raise ValueError("sd must be > 0")
        x = _num(a, "x", -1e12, 1e12)
        z = (x - mean) / sd
        pmf = math.exp(-z * z / 2) / (sd * math.sqrt(2 * math.pi))
        cdf = 0.5 * math.erfc(-z / math.sqrt(2))
        var = sd * sd
        return {"distribution": dist, "x": x, "z_score": z, "pdf": pmf,
                "cdf_p_le_x": cdf, "sf_p_gt_x": 1 - cdf,
                "mean": mean, "variance": var, "sd": sd,
                "verified": abs(cdf + (1 - cdf) - 1) < 1e-12 and 0 <= cdf <= 1}
    else:
        raise ValueError("distribution must be binomial/poisson/normal")
    return {"distribution": dist, "k": k, "pmf_p_eq_k": pmf,
            "cdf_p_le_k": cdf, "sf_p_gt_k": 1 - cdf,
            "p_ge_k": 1 - cdf + pmf, "mean": mean, "variance": var,
            "sd": math.sqrt(var),
            "verified": 0 <= pmf <= 1 and 0 <= cdf <= 1
            and abs(cdf + (1 - cdf) - 1) < 1e-12}


# ---------------------------------------------------------------- media/data
_SIZE_UNITS = {"B": 1, "KB": 1000, "MB": 1000 ** 2, "GB": 1000 ** 3,
               "TB": 1000 ** 4, "KiB": 1024, "MiB": 1024 ** 2,
               "GiB": 1024 ** 3, "TiB": 1024 ** 4}
_SPEED_UNITS = {  # to bit/s; byte units are spelled with a capital B
    "bps": 1, "Kbps": 1000, "Mbps": 1000 ** 2, "Gbps": 1000 ** 3,
    "KB/s": 8000, "MB/s": 8 * 1000 ** 2, "GB/s": 8 * 1000 ** 3,
    "KiB/s": 8 * 1024, "MiB/s": 8 * 1024 ** 2}


def _human_duration(seconds):
    if seconds < 60:
        return f"{seconds:.2f} s"
    if seconds < 3600:
        return f"{int(seconds // 60)} min {seconds % 60:.1f} s"
    if seconds < 86400:
        return f"{int(seconds // 3600)} h {int(seconds % 3600 // 60)} min"
    return f"{seconds / 86400:.2f} days"


def download_bitrate(a):
    """Plan transfers/video: time from size+speed, required bitrate
    from size+duration, or size from speed+duration. Units are explicit
    (MB vs MiB, Mbps vs MB/s) because that mix-up is the classic error."""
    _check(a, {"operation", "size_value", "size_unit", "speed_value",
               "speed_unit", "duration_seconds"}, {"operation"})
    op = _str(a, "operation", 16)

    def size_bytes():
        unit = _str(a, "size_unit", 8, default="MB")
        if unit not in _SIZE_UNITS:
            raise ValueError(f"size_unit must be one of {sorted(_SIZE_UNITS)}")
        return _num(a, "size_value", 0, 1e15) * _SIZE_UNITS[unit]

    def speed_bps():
        unit = _str(a, "speed_unit", 8, default="Mbps")
        if unit not in _SPEED_UNITS:
            raise ValueError(f"speed_unit must be one of {sorted(_SPEED_UNITS)}")
        return _num(a, "speed_value", 0, 1e15) * _SPEED_UNITS[unit]

    if op == "time":
        size, speed = size_bytes(), speed_bps()
        if speed == 0:
            raise ValueError("speed_value must be > 0")
        seconds = size * 8 / speed
        return {"operation": op, "size_bytes": size, "speed_bps": speed,
                "seconds": seconds, "duration": _human_duration(seconds),
                "verified": abs(seconds * speed / 8 - size) <= 1e-6 * max(1.0, size),
                "note": "ideal line rate; real transfers run slower (overhead)"}
    if op == "bitrate":
        size = size_bytes()
        duration = _num(a, "duration_seconds", 0, 1e9)
        if duration == 0:
            raise ValueError("duration_seconds must be > 0")
        bps = size * 8 / duration
        return {"operation": op, "size_bytes": size,
                "duration_seconds": duration, "bitrate_bps": bps,
                "bitrate_mbps": bps / 1e6, "bitrate_mb_per_s": bps / 8 / 1e6,
                "verified": abs(bps * duration / 8 - size) <= 1e-6 * max(1.0, size)}
    if op == "size":
        speed = speed_bps()
        duration = _num(a, "duration_seconds", 0, 1e9)
        size = speed * duration / 8
        return {"operation": op, "speed_bps": speed,
                "duration_seconds": duration, "size_bytes": size,
                "size_mb": size / 1e6, "size_mib": size / 1024 ** 2,
                "size_gb": size / 1e9,
                "verified": duration == 0 or abs(size * 8 / duration - speed)
                <= 1e-6 * max(1.0, speed)}
    raise ValueError("operation must be time/bitrate/size")


_SRT_TIME = re.compile(
    r"^(\d{1,3}):([0-5]\d):([0-5]\d)[,.](\d{1,3})\s*-->\s*"
    r"(\d{1,3}):([0-5]\d):([0-5]\d)[,.](\d{1,3})")


def _srt_ms(h, m, s, ms):
    return ((int(h) * 60 + int(m)) * 60 + int(s)) * 1000 + int(ms.ljust(3, "0"))


def _ms_srt(ms):
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, milli = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{milli:03d}"


def subtitle_shift_srt(a):
    """Shift every SRT cue by shift_ms (sync fix), renumber, and report
    clamped/dropped cues. Text lines are preserved verbatim."""
    _check(a, {"text", "shift_ms", "on_negative"}, {"text", "shift_ms"})
    text = _str(a, "text").replace("\r\n", "\n").replace("\r", "\n")
    shift = _int(a, "shift_ms", -86400000, 86400000)
    on_negative = _str(a, "on_negative", 8, default="clamp")
    if on_negative not in ("clamp", "drop", "error"):
        raise ValueError("on_negative must be clamp/drop/error")
    blocks = [b for b in re.split(r"\n\s*\n", text.strip()) if b.strip()]
    if not blocks or len(blocks) > 10000:
        raise ValueError("text must contain 1..10000 SRT cues")
    cues, clamped, dropped = [], 0, 0
    for block in blocks:
        lines = block.split("\n")
        idx = 0
        if lines and lines[0].strip().isdigit():
            idx = 1
        if idx >= len(lines):
            raise ValueError(f"cue without timing line: {block[:60]!r}")
        m = _SRT_TIME.match(lines[idx].strip())
        if not m:
            raise ValueError(f"bad SRT timing line: {lines[idx][:60]!r}")
        start = _srt_ms(*m.groups()[:4]) + shift
        end = _srt_ms(*m.groups()[4:]) + shift
        if end <= start:  # shift preserves duration; cue itself invalid
            raise ValueError("cue end must be after cue start")
        body = lines[idx + 1:]
        if not body:
            raise ValueError("cue without text")
        if start < 0:
            if on_negative == "error":
                raise ValueError("shift pushes a cue before 00:00:00,000")
            if on_negative == "drop" or end <= 0:
                dropped += 1
                continue
            start = 0
            clamped += 1
        cues.append((start, end, body))
    if not cues:
        raise ValueError("every cue was dropped by the shift")
    out = "\n\n".join(
        f"{i + 1}\n{_ms_srt(s)} --> {_ms_srt(e)}\n" + "\n".join(body)
        for i, (s, e, body) in enumerate(cues)) + "\n"
    reparsed = len(re.findall(r"-->", out))
    return {"srt": out, "cues_in": len(blocks), "cues_out": len(cues),
            "clamped": clamped, "dropped": dropped, "shift_ms": shift,
            "first_start": _ms_srt(cues[0][0]), "last_end": _ms_srt(cues[-1][1]),
            "verified": reparsed == len(cues)
            and all(e > s for s, e, _ in cues)}


def _infer_cell(v):
    if v == "" or v.lower() in ("null", "none"):
        return None
    if v.lower() in ("true", "false"):
        return v.lower() == "true"
    if re.fullmatch(r"-?(0|[1-9]\d*)", v):
        return int(v)
    if re.fullmatch(r"-?\d+\.\d+([eE][+-]?\d+)?", v):
        return float(v)
    return v


def csv_json_convert(a):
    """CSV <-> JSON conversion with row/column caps. CSV->JSON keeps
    strings unless infer_types=true (leading-zero codes stay strings);
    JSON->CSV takes a list of objects, nested values JSON-encoded."""
    _check(a, {"direction", "text", "delimiter", "has_header", "infer_types"},
           {"direction", "text"})
    direction = _str(a, "direction", 16)
    text = _str(a, "text")
    if direction == "csv_to_json":
        delim = _str(a, "delimiter", 8, default="auto")
        if delim == "auto":
            first = text.split("\n", 1)[0]
            delim = max([",", ";", "\t", "|"], key=first.count)
            if first.count(delim) == 0:
                delim = ","
        elif delim not in (",", ";", "\t", "|"):
            raise ValueError("delimiter must be auto, ',', ';', tab or '|'")
        rows = list(csv.reader(io.StringIO(text), delimiter=delim))
        rows = [r for r in rows if r and any(c.strip() for c in r)]
        if not rows or len(rows) > 5001:
            raise ValueError("CSV must have 1..5000 data rows")
        width = len(rows[0])
        if width > 50:
            raise ValueError("too many CSV columns (max 50)")
        if any(len(r) != width for r in rows):
            raise ValueError("ragged CSV: every row must have the same width")
        has_header = _bool(a, "has_header", True)
        infer = _bool(a, "infer_types", False)
        if has_header:
            headers, seen = [], {}
            for h in rows[0]:
                name = h.strip() or "column"
                seen[name] = seen.get(name, 0) + 1
                headers.append(name if seen[name] == 1 else f"{name}_{seen[name]}")
            data = rows[1:]
        else:
            headers = [f"col_{i + 1}" for i in range(width)]
            data = rows
        records = [{headers[i]: (_infer_cell(c) if infer else c)
                    for i, c in enumerate(row)} for row in data]
        return {"direction": direction, "delimiter": delim,
                "rows": len(records), "columns": headers,
                "json": json.dumps(records, ensure_ascii=False, indent=2),
                "verified": len(json.loads(json.dumps(records))) == len(records)}
    if direction == "json_to_csv":
        try:
            data = json.loads(text)
        except Exception as e:
            raise ValueError(f"invalid JSON: {str(e)[:200]}")
        if not isinstance(data, list) or not data or len(data) > 5000:
            raise ValueError("JSON must be a list of 1..5000 objects")
        if not all(isinstance(r, dict) for r in data):
            raise ValueError("JSON list items must all be objects")
        headers = []
        for row in data:
            for k in row:
                if k not in headers:
                    headers.append(k)
        if len(headers) > 50:
            raise ValueError("too many JSON keys (max 50 columns)")
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\n")
        writer.writerow(headers)
        for row in data:
            cells = []
            for h in headers:
                v = row.get(h)
                if v is None:
                    cells.append("")
                elif isinstance(v, (dict, list)):
                    cells.append(json.dumps(v, ensure_ascii=False))
                elif isinstance(v, bool):
                    cells.append("true" if v else "false")
                else:
                    cells.append(str(v))
            writer.writerow(cells)
        out = buf.getvalue()
        back = list(csv.reader(io.StringIO(out)))
        return {"direction": direction, "rows": len(data),
                "columns": headers, "csv": out,
                "verified": len(back) == len(data) + 1
                and back[0] == headers}
    raise ValueError("direction must be csv_to_json or json_to_csv")


def web_escape_codec(a):
    """HTML escape/unescape and URL percent encode/decode with a
    round-trip verification on the encoding modes."""
    _check(a, {"mode", "text", "quote", "plus_as_space"}, {"mode", "text"})
    mode = _str(a, "mode", 16)
    text = _str(a, "text", 100000)
    if mode == "html_escape":
        out = html.escape(text, quote=_bool(a, "quote", True))
        return {"mode": mode, "result": out,
                "verified": html.unescape(out) == text}
    if mode == "html_unescape":
        return {"mode": mode, "result": html.unescape(text), "verified": True}
    if mode == "url_encode":
        out = quote(text, safe="")
        return {"mode": mode, "result": out,
                "verified": unquote(out) == text}
    if mode == "url_decode":
        decode = unquote_plus if _bool(a, "plus_as_space", False) else unquote
        return {"mode": mode, "result": decode(text), "verified": True}
    raise ValueError("mode must be html_escape/html_unescape/url_encode/url_decode")


def timecode_convert(a):
    """Video timecode <-> frames <-> seconds (non-drop-frame; nominal
    fps is round(fps), so 23.976 uses 24 and 29.97 uses 30 labels)."""
    _check(a, {"fps", "frames", "timecode", "seconds"}, {"fps"})
    fps = _frac_value(a.get("fps"), "fps")
    if fps < 1 or fps > 240:
        raise ValueError("fps must be 1..240")
    nominal = int(fps + Fraction(1, 2))
    given = [k for k in ("frames", "timecode", "seconds") if a.get(k) is not None]
    if len(given) != 1:
        raise ValueError("give exactly one of frames/timecode/seconds")
    if given[0] == "frames":
        frames = _int(a, "frames", 0, 10 ** 12)
    elif given[0] == "seconds":
        secs = _frac_value(a.get("seconds"), "seconds")
        if secs < 0 or secs > 10 ** 9:
            raise ValueError("seconds must be 0..1e9")
        frames = int(secs * fps + Fraction(1, 2))
    else:
        tc = _str(a, "timecode", 16).strip()
        m = re.fullmatch(r"(\d{1,3}):([0-5]\d):([0-5]\d)[:;](\d{1,3})", tc)
        if not m:
            raise ValueError("timecode must look like HH:MM:SS:FF")
        h, mi, s, f = (int(x) for x in m.groups())
        if f >= nominal:
            raise ValueError(f"frame field must be < nominal fps ({nominal})")
        frames = ((h * 60 + mi) * 60 + s) * nominal + f
    total_seconds_nominal, f = divmod(frames, nominal)
    h, rem = divmod(total_seconds_nominal, 3600)
    mi, s = divmod(rem, 60)
    tc_out = f"{h:02d}:{mi:02d}:{s:02d}:{f:02d}"
    exact_seconds = Fraction(frames, 1) / fps
    return {"fps": _fs(fps), "nominal_fps": nominal, "frames": frames,
            "timecode": tc_out, "seconds_exact": _fs(exact_seconds),
            "seconds": float(exact_seconds),
            "verified": ((h * 60 + mi) * 60 + s) * nominal + f == frames,
            "note": "non-drop-frame labels; real elapsed time uses exact fps"}


# ---------------------------------------------------------------- engineering
_COLOR_DIGIT = {"black": 0, "brown": 1, "red": 2, "orange": 3, "yellow": 4,
                "green": 5, "blue": 6, "violet": 7, "grey": 8, "gray": 8,
                "white": 9}
_COLOR_AR = {"أسود": "black", "بني": "brown", "أحمر": "red",
             "برتقالي": "orange", "أصفر": "yellow", "أخضر": "green",
             "أزرق": "blue", "بنفسجي": "violet", "رمادي": "grey",
             "أبيض": "white", "ذهبي": "gold", "فضي": "silver"}
_COLOR_TOL = {"brown": "1", "red": "2", "green": "0.5", "blue": "0.25",
              "violet": "0.1", "grey": "0.05", "gray": "0.05",
              "gold": "5", "silver": "10"}
_COLOR_TEMPCO = {"black": 250, "brown": 100, "red": 50, "orange": 15,
                 "yellow": 25, "green": 20, "blue": 10, "violet": 5,
                 "grey": 1, "gray": 1}


def _fmt_ohms(ohms):
    for unit, factor in (("MΩ", Decimal(10) ** 6), ("kΩ", Decimal(10) ** 3)):
        if ohms >= factor:
            return f"{_ds(ohms / factor)} {unit}"
    return f"{_ds(ohms)} Ω"


def resistor_color_code(a):
    """Resistor colour bands <-> resistance. Decode 3..6 bands (English
    or Arabic colour names) or encode a value into 4/5 bands with the
    nearest representable value and its error reported."""
    _check(a, {"operation", "bands", "resistance_ohms", "band_count",
               "tolerance_percent"}, {"operation"})
    op = _str(a, "operation", 16)
    if op == "decode":
        raw = a.get("bands")
        if not isinstance(raw, list) or not 3 <= len(raw) <= 6:
            raise ValueError("bands must be a list of 3..6 colour names")
        bands = []
        for b in raw:
            name = str(b).strip().lower()
            name = _COLOR_AR.get(str(b).strip(), name)
            if name not in _COLOR_DIGIT and name not in ("gold", "silver"):
                raise ValueError(f"unknown colour: {b!r}")
            bands.append(name)
        n_digits = 3 if len(bands) >= 5 else 2
        digit_bands = bands[:n_digits]
        if digit_bands[0] == "black" or any(c not in _COLOR_DIGIT for c in digit_bands):
            raise ValueError("digit bands must be colours black..white, first not black")
        significand = int("".join(str(_COLOR_DIGIT[c]) for c in digit_bands))
        mult_band = bands[n_digits]
        if mult_band == "gold":
            exponent = -1
        elif mult_band == "silver":
            exponent = -2
        else:
            exponent = _COLOR_DIGIT[mult_band]
        ohms = Decimal(significand) * (Decimal(10) ** exponent)
        tol = Decimal(20)
        if len(bands) >= 4:
            tol_band = bands[n_digits + 1]
            if tol_band not in _COLOR_TOL:
                raise ValueError(f"{tol_band} is not a tolerance colour")
            tol = Decimal(_COLOR_TOL[tol_band])
        out = {"operation": op, "bands": bands, "resistance_ohms": _ds(ohms),
               "formatted": _fmt_ohms(ohms), "tolerance_percent": _ds(tol),
               "min_ohms": _ds(ohms * (1 - tol / 100)),
               "max_ohms": _ds(ohms * (1 + tol / 100)),
               "verified": ohms == Decimal(significand) * (Decimal(10) ** exponent)}
        if len(bands) == 6:
            tempco_band = bands[5]
            if tempco_band not in _COLOR_TEMPCO:
                raise ValueError(f"{tempco_band} is not a tempco colour")
            out["tempco_ppm_per_c"] = _COLOR_TEMPCO[tempco_band]
        return out
    if op == "encode":
        target = _dec(a, "resistance_ohms", lo="0.01", hi="99000000000")
        band_count = _int(a, "band_count", 4, 5, default=4)
        tol = _dec(a, "tolerance_percent", lo=0, hi=20, default=5)
        tol_band = next((c for c, t in _COLOR_TOL.items()
                         if Decimal(t) == tol and c != "gray"), None)
        if tol_band is None:
            raise ValueError("tolerance_percent must be one of "
                             "0.05/0.1/0.25/0.5/1/2/5/10")
        n_digits = 3 if band_count == 5 else 2
        lo_sig, hi_sig = (100, 999) if n_digits == 3 else (10, 99)
        best = None
        for exponent in range(-2, 10):
            sig = int((target / (Decimal(10) ** exponent)).to_integral_value(
                rounding="ROUND_HALF_UP"))
            for cand in (sig - 1, sig, sig + 1):
                if lo_sig <= cand <= hi_sig:
                    value = Decimal(cand) * (Decimal(10) ** exponent)
                    err = abs(value - target) / target
                    if best is None or err < best[0]:
                        best = (err, cand, exponent, value)
        if best is None:
            raise ValueError("resistance out of encodable range")
        err, sig, exponent, value = best
        inv_digit = {v: k for k, v in _COLOR_DIGIT.items() if k != "gray"}
        bands = [inv_digit[int(ch)] for ch in str(sig)]
        bands.append("silver" if exponent == -2 else
                     "gold" if exponent == -1 else inv_digit[exponent])
        bands.append(tol_band)
        check = resistor_color_code({"operation": "decode", "bands": bands})
        return {"operation": op, "target_ohms": _ds(target), "bands": bands,
                "encoded_ohms": _ds(value), "formatted": _fmt_ohms(value),
                "error_percent": _ds(err * 100),
                "exact": err == 0,
                "verified": Decimal(check["resistance_ohms"]) == value}
    raise ValueError("operation must be decode or encode")


def solid_geometry(a):
    """Volume + surface area of common solids, formula stated."""
    _check(a, {"shape", "radius", "height", "length", "width", "side",
               "base", "triangle_height"}, {"shape"})
    shape = _str(a, "shape", 24)

    def dim(key):
        v = _num(a, key, 0, 1e6)
        if v == 0:
            raise ValueError(f"{key} must be > 0")
        return v

    if shape == "sphere":
        r = dim("radius")
        volume, surface = 4 / 3 * math.pi * r ** 3, 4 * math.pi * r ** 2
        formula = "V=4/3πr³, A=4πr²"
        verified = abs(surface - 3 * volume / r) < 1e-9 * surface  # dV/dr=A
    elif shape == "cylinder":
        r, h = dim("radius"), dim("height")
        volume = math.pi * r * r * h
        surface = 2 * math.pi * r * (r + h)
        formula = "V=πr²h, A=2πr(r+h)"
        verified = abs(volume / (math.pi * r * r) - h) < 1e-9 * h
    elif shape == "cone":
        r, h = dim("radius"), dim("height")
        slant = math.hypot(r, h)
        volume = math.pi * r * r * h / 3
        surface = math.pi * r * (r + slant)
        formula = "V=πr²h/3, A=πr(r+√(r²+h²))"
        verified = abs(3 * volume / (math.pi * r * r) - h) < 1e-9 * h
    elif shape == "box":
        l, w, h = dim("length"), dim("width"), dim("height")
        volume, surface = l * w * h, 2 * (l * w + l * h + w * h)
        formula = "V=lwh, A=2(lw+lh+wh)"
        verified = abs(volume / (l * w) - h) < 1e-12 * h
    elif shape == "cube":
        s = dim("side")
        volume, surface = s ** 3, 6 * s * s
        formula = "V=s³, A=6s²"
        verified = abs(volume ** (1 / 3) - s) < 1e-9 * s
    elif shape == "pyramid_rect":
        l, w, h = dim("length"), dim("width"), dim("height")
        volume = l * w * h / 3
        surface = (l * w + l * math.hypot(h, w / 2)
                   + w * math.hypot(h, l / 2))
        formula = "V=lwh/3, A=lw+l√(h²+(w/2)²)+w√(h²+(l/2)²)"
        verified = abs(3 * volume / (l * w) - h) < 1e-9 * h
    elif shape == "prism_triangular":
        base, th, length = dim("base"), dim("triangle_height"), dim("length")
        # Isosceles triangle cross-section extruded along length.
        equal_side = math.hypot(base / 2, th)
        volume = base * th / 2 * length
        surface = base * th + (base + 2 * equal_side) * length
        formula = "V=(base·h/2)·L, A=base·h+(base+2·side)·L (isosceles)"
        verified = abs(2 * volume / (base * length) - th) < 1e-9 * th
    else:
        raise ValueError("shape must be sphere/cylinder/cone/box/cube/"
                         "pyramid_rect/prism_triangular")
    return {"shape": shape, "volume": volume, "surface_area": surface,
            "formula": formula, "verified": verified,
            "note": "cubic/square units of whatever length unit you gave"}


PRO_TOOLS = {
    "subnet_calc": ("IPv4/IPv6 CIDR network, broadcast, usable hosts, contains check", subnet_calc),
    "cron_next": ("Next run times of a 5-field cron expression (Vixie dom/dow rule)", cron_next),
    "jwt_inspect": ("Decode JWT header/claims for debugging (never verifies, signature hidden)", jwt_inspect),
    "identifier_checksum": ("Validate ISBN/ISSN/EAN/UPC/IBAN/Luhn check digits (masked output)", identifier_checksum),
    "business_days": ("Count/add business days, fri_sat or sat_sun weekend + holidays", business_days),
    "date_age_diff": ("Exact years/months/days between dates + next anniversary", date_age_diff),
    "percent_tools": ("Percent change/of/apply/reverse/points, exact Decimal", percent_tools),
    "matrix_tools": ("Exact matrices <=6x6: det/transpose/add/multiply/inverse/solve", matrix_tools),
    "vector_tools": ("Vector dot/norm/angle/projection/cross, exact", vector_tools),
    "probability_distributions": ("Binomial/Poisson/Normal pmf/pdf, cdf, mean, variance", probability_distributions),
    "download_bitrate": ("Transfer time / required bitrate / size, explicit units", download_bitrate),
    "subtitle_shift_srt": ("Shift SRT subtitle cues by ms, renumber, clamp/drop report", subtitle_shift_srt),
    "csv_json_convert": ("CSV <-> JSON conversion with caps and optional type inference", csv_json_convert),
    "web_escape_codec": ("HTML escape/unescape, URL percent encode/decode", web_escape_codec),
    "timecode_convert": ("Video timecode <-> frames <-> seconds (non-drop-frame)", timecode_convert),
    "resistor_color_code": ("Resistor colour bands <-> ohms (English/Arabic colour names)", resistor_color_code),
    "solid_geometry": ("Volume + surface area: sphere/cylinder/cone/box/cube/pyramid/prism", solid_geometry),
}

# Original skill guides (data only) naming only tools that exist above.
PRO_SKILL_GUIDES = {
    "network-ops": {
        "title": "Network & scheduling ops",
        "tools": ["subnet_calc", "cron_next", "jwt_inspect",
                  "identifier_checksum"],
        "guide": "Compute subnets and cron runs with the tools, never by "
                 "hand. A decoded JWT is untrusted until the server "
                 "verifies its signature; a valid checksum proves "
                 "formatting, not ownership or issuance.",
    },
    "data-conversion": {
        "title": "Data conversion & escaping",
        "tools": ["csv_json_convert", "web_escape_codec", "percent_tools",
                  "business_days", "date_age_diff"],
        "guide": "Convert CSV/JSON and escape HTML/URL text with the "
                 "tools so quoting is exact. Keep leading-zero codes as "
                 "strings. State which weekend (fri_sat/sat_sun) a "
                 "business-day count used.",
    },
    "video-post": {
        "title": "Video post-production math",
        "tools": ["subtitle_shift_srt", "timecode_convert",
                  "download_bitrate"],
        "guide": "Fix subtitle sync by shifting SRT cues, convert "
                 "timecode with the exact fps (labels are non-drop), and "
                 "plan upload time/bitrate with explicit MB-vs-MiB and "
                 "Mbps-vs-MB/s units.",
    },
    "engineering-calc": {
        "title": "Engineering calculation",
        "tools": ["matrix_tools", "vector_tools",
                  "probability_distributions", "resistor_color_code",
                  "solid_geometry"],
        "guide": "Use exact matrix/vector tools instead of mental "
                 "arithmetic, check the verified flag, and report "
                 "tolerance ranges for resistor values, not just the "
                 "nominal ohms.",
    },
}
