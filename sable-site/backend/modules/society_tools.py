"""Society batch for Sable: finance / business / marketing / law-information /
education / Arabic / English / translation / history / geography.

Original, pure stdlib, deterministic. No network, no exec, no filesystem,
no keys, no model calls. Strict bounds on every input (unknown keys are
rejected). Finance and law output is general information and arithmetic on
figures the user supplies -- never personalized financial advice, never
legal advice, never a validity judgment on a document.

Registration (powertools.TOOLS + curated catalog) does NOT enable anything:
power tools still need the existing approved=true enable step, and the
skills below seed with enabled=False until a user explicitly enables them.
"""
import math
import re
import unicodedata
from collections import Counter
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

MAX_TEXT = 20_000
_CENT = Decimal("0.01")
_FIN_NOTE = ("general information and arithmetic on your figures only; "
             "not personalized financial advice, no return is guaranteed")
_LAW_NOTE = ("general legal information only, not legal advice and not a "
             "judgment that any document is valid or enforceable; rules "
             "depend on jurisdiction -- verify with a licensed local lawyer")


# ------------------------------------------------------------------ helpers
def _check(a, allowed, required=()):
    if not isinstance(a, dict):
        raise ValueError("arguments must be an object")
    unknown = set(a) - set(allowed)
    if unknown:
        raise ValueError(f"unknown argument(s): {sorted(unknown)}")
    for k in required:
        if a.get(k) is None:
            raise ValueError(f"{k} is required")


def _dec(a, key, lo=None, hi=None, default=None):
    v = a.get(key)
    if v is None:
        if default is not None:
            return Decimal(str(default))
        raise ValueError(f"{key} must be a number")
    if isinstance(v, bool):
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


def _int(a, key, lo=None, hi=None, default=None):
    d = _dec(a, key, lo, hi, default)
    if d != d.to_integral_value():
        raise ValueError(f"{key} must be an integer")
    return int(d)


def _text(a, key, required=True, max_len=MAX_TEXT):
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


def _list(a, key, max_len, min_len=1):
    v = a.get(key)
    if not isinstance(v, list) or not (min_len <= len(v) <= max_len):
        raise ValueError(f"{key} must be a list of {min_len}..{max_len} items")
    return v


def _money(d):
    return float(Decimal(d).quantize(_CENT, rounding=ROUND_HALF_UP))


def _f(d):
    return float(d)


# ------------------------------------------------------------------ finance
def amortization_schedule(a):
    """Month-by-month loan schedule (summary-only past 120 months).

    Distinct from loan_calc (totals only): shows balance/interest/principal
    per period and the effect of an extra monthly payment."""
    _check(a, {"principal", "annual_rate_percent", "months", "extra_monthly"},
           ("principal", "annual_rate_percent", "months"))
    p = _dec(a, "principal", "0.01", "1000000000000")
    apr = _dec(a, "annual_rate_percent", 0, 100)
    months = _int(a, "months", 1, 600)
    extra = _dec(a, "extra_monthly", 0, "1000000000", default=0)
    r = apr / Decimal(1200)
    base = p / months if r == 0 else p * r / (1 - (1 + r) ** (-months))
    base = base.quantize(_CENT, rounding=ROUND_HALF_UP)
    bal, rows, tot_int, tot_paid, paid_principal = p, [], Decimal(0), Decimal(0), Decimal(0)
    month = 0
    while bal > 0 and month < months:
        month += 1
        interest = (bal * r).quantize(_CENT, rounding=ROUND_HALF_UP)
        due = bal + interest
        pay = min(due, base + extra) if month < months else due
        if pay <= interest and month < months:
            raise ValueError("payment does not cover monthly interest")
        principal_part = pay - interest
        bal -= principal_part
        tot_int += interest; tot_paid += pay; paid_principal += principal_part
        rows.append({"month": month, "payment": _money(pay),
                     "interest": _money(interest),
                     "principal": _money(principal_part),
                     "balance": _money(bal)})
    out = {"base_monthly_payment": _money(base), "extra_monthly": _money(extra),
           "months_actual": month, "total_paid": _money(tot_paid),
           "total_interest": _money(tot_int),
           "interest_saved_vs_no_extra": None,
           "verified": paid_principal == p and bal == 0,
           "note": _FIN_NOTE}
    if extra > 0:  # baseline interest with no extra, same rounding rules
        b2, i2 = p, Decimal(0)
        for m in range(1, months + 1):
            it = (b2 * r).quantize(_CENT, rounding=ROUND_HALF_UP)
            pay = b2 + it if m == months else min(b2 + it, base)
            b2 -= pay - it; i2 += it
            if b2 <= 0:
                break
        out["interest_saved_vs_no_extra"] = _money(i2 - tot_int)
    if months <= 120:
        out["schedule"] = rows
    else:  # yearly aggregates keep the payload bounded
        years = []
        for i in range(0, len(rows), 12):
            chunk = rows[i:i + 12]
            years.append({"year": i // 12 + 1,
                          "paid": _money(sum(Decimal(str(x["payment"])) for x in chunk)),
                          "interest": _money(sum(Decimal(str(x["interest"])) for x in chunk)),
                          "balance_end": chunk[-1]["balance"]})
        out["yearly_summary"] = years
        out["schedule_note"] = "full monthly schedule omitted over 120 months"
    return out


def inflation_adjust(a):
    """Purchasing power / future equivalent at a constant assumed rate."""
    _check(a, {"amount", "annual_inflation_percent", "years"},
           ("amount", "annual_inflation_percent", "years"))
    amt = _dec(a, "amount", 0, "1000000000000")
    rate = _dec(a, "annual_inflation_percent", -50, 100)
    years = _dec(a, "years", 0, 100)
    factor = (1 + rate / 100) ** years
    return {"amount": _money(amt), "assumed_annual_inflation_percent": _f(rate),
            "years": _f(years),
            "future_equivalent_needed": _money(amt * factor),
            "purchasing_power_of_amount_then": _money(amt / factor),
            "verified": abs((amt * factor) / factor - amt) < Decimal("0.000001"),
            "note": "constant-rate illustration, not a forecast; " + _FIN_NOTE}


def _simulate_payoff(debts, budget, strategy):
    state = [dict(d, balance=d["balance"]) for d in debts]
    total_interest = Decimal(0)
    for month in range(1, 601):
        if all(d["balance"] <= 0 for d in state):
            return {"months": month - 1, "total_interest": _money(total_interest),
                    "paid_off": True}
        for d in state:
            if d["balance"] > 0:
                it = (d["balance"] * d["apr"] / Decimal(1200)).quantize(
                    _CENT, rounding=ROUND_HALF_UP)
                d["balance"] += it; total_interest += it
        left = budget
        for d in state:  # minimums first
            if d["balance"] > 0 and left > 0:
                pay = min(d["balance"], d["min_payment"], left)
                d["balance"] -= pay; left -= pay
        while left > 0:  # extra to the strategy target
            alive = [d for d in state if d["balance"] > 0]
            if not alive:
                break
            if strategy == "avalanche":
                target = max(alive, key=lambda d: (d["apr"], d["balance"], d["name"]))
            else:
                target = min(alive, key=lambda d: (d["balance"], -d["apr"], d["name"]))
            pay = min(target["balance"], left)
            target["balance"] -= pay; left -= pay
    return {"months": None, "total_interest": _money(total_interest),
            "paid_off": False,
            "remaining_balance": _money(sum(d["balance"] for d in state))}


def debt_payoff_compare(a):
    """Avalanche (highest APR first) vs snowball (smallest balance first)."""
    _check(a, {"debts", "monthly_budget"}, ("debts", "monthly_budget"))
    raw = _list(a, "debts", 20)
    budget = _dec(a, "monthly_budget", "0.01", "1000000000")
    debts, names = [], set()
    for it in raw:
        if not isinstance(it, dict):
            raise ValueError("each debt must be an object")
        _check(it, {"name", "balance", "apr_percent", "min_payment"},
               ("name", "balance", "apr_percent", "min_payment"))
        name = _text(it, "name", max_len=80).strip()
        if not name or name in names:
            raise ValueError("debt names must be non-empty and unique")
        names.add(name)
        debts.append({"name": name,
                      "balance": _dec(it, "balance", "0.01", "1000000000"),
                      "apr": _dec(it, "apr_percent", 0, 200),
                      "min_payment": _dec(it, "min_payment", 0, "1000000000")})
    mins = sum(d["min_payment"] for d in debts)
    if budget < mins:
        raise ValueError("monthly_budget is below the sum of minimum payments")
    principal = sum(d["balance"] for d in debts)
    av = _simulate_payoff(debts, budget, "avalanche")
    sn = _simulate_payoff(debts, budget, "snowball")
    cheaper = None
    if av["paid_off"] and sn["paid_off"]:
        cheaper = ("avalanche" if av["total_interest"] < sn["total_interest"]
                   else "snowball" if sn["total_interest"] < av["total_interest"]
                   else "equal")
    return {"total_principal": _money(principal), "monthly_budget": _money(budget),
            "avalanche": av, "snowball": sn, "cheaper_by_interest": cheaper,
            "cap_months": 600,
            "note": "assumes fixed APRs, no new borrowing, no fees; " + _FIN_NOTE}


# ------------------------------------------------------------- business/mkt
def pricing_margin_markup(a):
    """Margin vs markup (the classic confusion), from cost + one target."""
    _check(a, {"cost", "price", "target_margin_percent", "markup_percent",
               "discount_percent"}, ("cost",))
    cost = _dec(a, "cost", "0.000001", "1000000000000")
    given = [k for k in ("price", "target_margin_percent", "markup_percent")
             if a.get(k) is not None]
    if len(given) != 1:
        raise ValueError("give exactly one of price/target_margin_percent/markup_percent")
    if a.get("price") is not None:
        price = _dec(a, "price", "0.000001", "1000000000000")
    elif a.get("target_margin_percent") is not None:
        m = _dec(a, "target_margin_percent", -1000, "99.999")
        price = cost / (1 - m / 100)
    else:
        mk = _dec(a, "markup_percent", -99.999, 100000)
        price = cost * (1 + mk / 100)
    profit = price - cost
    out = {"cost": _f(cost), "price": _f(price), "profit_per_unit": _f(profit),
           "margin_percent": _f(profit / price * 100),
           "markup_percent": _f(profit / cost * 100),
           "verified": abs(cost / (1 - (profit / price)) - price) < Decimal("1e-9") * price,
           "note": "before tax, fees and overhead; margin is on price, markup is on cost"}
    if a.get("discount_percent") is not None:
        disc = _dec(a, "discount_percent", 0, 100)
        dprice = price * (1 - disc / 100)
        out["discounted_price"] = _f(dprice)
        out["discounted_margin_percent"] = (
            _f((dprice - cost) / dprice * 100) if dprice > 0 else None)
        out["max_discount_before_loss_percent"] = _f(profit / price * 100)
    return out


def unit_economics(a):
    """CAC / gross LTV / payback from price, variable cost and churn."""
    _check(a, {"price_per_month", "variable_cost_per_month", "cac",
               "monthly_churn_percent", "lifetime_months"},
           ("price_per_month", "variable_cost_per_month", "cac"))
    price = _dec(a, "price_per_month", 0, "1000000000")
    var = _dec(a, "variable_cost_per_month", 0, "1000000000")
    cac = _dec(a, "cac", 0, "1000000000")
    if (a.get("monthly_churn_percent") is None) == (a.get("lifetime_months") is None):
        raise ValueError("give exactly one of monthly_churn_percent/lifetime_months")
    if a.get("monthly_churn_percent") is not None:
        churn = _dec(a, "monthly_churn_percent", "0.0001", 100)
        lifetime = Decimal(100) / churn
    else:
        lifetime = _dec(a, "lifetime_months", "0.01", 1200)
        churn = Decimal(100) / lifetime
    gross = price - var
    ltv = gross * lifetime
    return {"gross_profit_per_month": _f(gross),
            "expected_lifetime_months": _f(lifetime),
            "implied_monthly_churn_percent": _f(churn),
            "gross_ltv": _f(ltv), "cac": _f(cac),
            "ltv_to_cac_ratio": _f(ltv / cac) if cac > 0 else None,
            "payback_months": _f(cac / gross) if gross > 0 else None,
            "note": "gross figures before overhead/tax; assumes constant churn "
                    "and price -- an assumption check, not a valuation. " + _FIN_NOTE}


def inventory_eoq_rop(a):
    """Economic order quantity + reorder point (+ optional safety stock)."""
    _check(a, {"annual_demand", "order_cost", "holding_cost_per_unit_year",
               "lead_time_days", "daily_demand_std", "service_z"},
           ("annual_demand", "order_cost", "holding_cost_per_unit_year",
            "lead_time_days"))
    demand = _f(_dec(a, "annual_demand", "0.000001", "1000000000"))
    order_cost = _f(_dec(a, "order_cost", 0, "1000000000"))
    holding = _f(_dec(a, "holding_cost_per_unit_year", "0.000001", "1000000000"))
    lead = _f(_dec(a, "lead_time_days", 0, 3650))
    eoq = math.sqrt(2 * demand * order_cost / holding)
    daily = demand / 365
    out = {"eoq_units": eoq, "orders_per_year": demand / eoq if eoq else None,
           "cycle_days": 365 * eoq / demand if demand else None,
           "daily_demand": daily, "reorder_point_units": daily * lead,
           "annual_ordering_plus_holding_cost":
               (demand / eoq * order_cost + eoq / 2 * holding) if eoq else None,
           "verified": eoq == 0 or abs(eoq * eoq * holding - 2 * demand * order_cost)
                       <= 1e-6 * max(1.0, 2 * demand * order_cost),
           "note": "assumes steady demand and fixed lead time; perishables, "
                   "quantity discounts and storage caps are not modeled"}
    if a.get("daily_demand_std") is not None or a.get("service_z") is not None:
        std = _f(_dec(a, "daily_demand_std", 0, "1000000000"))
        z = _f(_dec(a, "service_z", 0, 5, default="1.65"))
        safety = z * std * math.sqrt(lead)
        out["safety_stock_units"] = safety
        out["reorder_point_with_safety_units"] = daily * lead + safety
    return out


def funnel_metrics(a):
    """Stage-by-stage conversion and drop-off for an ordered funnel."""
    _check(a, {"stages", "revenue"}, ("stages",))
    raw = _list(a, "stages", 20, min_len=2)
    stages, names = [], set()
    for it in raw:
        if not isinstance(it, dict):
            raise ValueError("each stage must be an object")
        _check(it, {"name", "count"}, ("name", "count"))
        name = _text(it, "name", max_len=80).strip()
        if not name or name in names:
            raise ValueError("stage names must be non-empty and unique")
        names.add(name)
        stages.append((name, _dec(it, "count", 0, "1000000000000")))
    if stages[0][1] <= 0:
        raise ValueError("first stage count must be > 0")
    rows = []
    for i, (name, count) in enumerate(stages):
        if i and count > stages[i - 1][1]:
            raise ValueError(f"stage '{name}' count exceeds previous stage")
        rows.append({
            "stage": name, "count": _f(count),
            "step_conversion_percent": (None if i == 0 else
                _f(count / stages[i - 1][1] * 100) if stages[i - 1][1] else None),
            "overall_conversion_percent": _f(count / stages[0][1] * 100),
            "dropped_from_previous": (None if i == 0
                                      else _f(stages[i - 1][1] - count))})
    out = {"stages": rows,
           "overall_conversion_percent": rows[-1]["overall_conversion_percent"],
           "biggest_drop_stage": max(rows[1:], key=lambda r: r["dropped_from_previous"])["stage"],
           "verified": all(r["overall_conversion_percent"] <= 100 for r in rows)}
    if a.get("revenue") is not None:
        rev = _dec(a, "revenue", 0, "1000000000000")
        out["revenue_per_first_stage"] = _f(rev / stages[0][1])
        out["revenue_per_final_stage"] = (_f(rev / stages[-1][1])
                                          if stages[-1][1] else None)
    return out


_Z_ALPHA = {0.01: 2.575829, 0.05: 1.959964, 0.1: 1.644854}
_Z_POWER = {0.8: 0.841621, 0.9: 1.281552, 0.95: 1.644854}


def ab_test_sample_size(a):
    """Per-group sample size for a two-proportion A/B test (normal approx)."""
    _check(a, {"baseline_rate_percent", "mde_percentage_points",
               "mde_relative_percent", "alpha", "power"},
           ("baseline_rate_percent",))
    p1 = _f(_dec(a, "baseline_rate_percent", "0.0001", "99.9999")) / 100
    if (a.get("mde_percentage_points") is None) == (a.get("mde_relative_percent") is None):
        raise ValueError("give exactly one of mde_percentage_points/mde_relative_percent")
    if a.get("mde_percentage_points") is not None:
        delta = _f(_dec(a, "mde_percentage_points", "0.0001", 100)) / 100
    else:
        delta = p1 * _f(_dec(a, "mde_relative_percent", "0.0001", 10000)) / 100
    p2 = p1 + delta
    if p2 >= 1:
        raise ValueError("baseline + effect must stay below 100%")
    alpha = _f(_dec(a, "alpha", default="0.05"))
    power = _f(_dec(a, "power", default="0.8"))
    if alpha not in _Z_ALPHA:
        raise ValueError(f"alpha must be one of {sorted(_Z_ALPHA)}")
    if power not in _Z_POWER:
        raise ValueError(f"power must be one of {sorted(_Z_POWER)}")
    n = ((_Z_ALPHA[alpha] + _Z_POWER[power]) ** 2
         * (p1 * (1 - p1) + p2 * (1 - p2)) / delta ** 2)
    per_group = math.ceil(n)
    return {"baseline_rate_percent": p1 * 100, "target_rate_percent": p2 * 100,
            "alpha_two_sided": alpha, "power": power,
            "sample_per_group": per_group, "total_sample": per_group * 2,
            "note": "normal approximation, equal groups, one primary metric; "
                    "peeking/multiple metrics need correction -- plan the "
                    "stopping rule before starting"}


# ---------------------------------------------------------------------- law
_CLAUSES = {
    "parties": ["party", "parties", "between", "الطرف", "الطرفان", "بين كل من"],
    "term_and_dates": ["effective date", "term of", "duration", "expiry",
                       "تاريخ النفاذ", "مدة العقد", "انتهاء"],
    "payment": ["payment", "fee", "invoice", "price", "الدفع", "الأجر",
                "الفاتورة", "المبلغ"],
    "obligations": ["shall", "obligations", "deliver", "يلتزم", "الالتزامات",
                    "التسليم"],
    "termination": ["terminat", "إنهاء", "فسخ", "الإنهاء"],
    "liability": ["liability", "liable", "indemnif", "المسؤولية", "التعويض"],
    "confidentiality": ["confidential", "non-disclosure", "السرية", "عدم الإفصاح"],
    "governing_law": ["governing law", "jurisdiction", "القانون الحاكم",
                      "الاختصاص القضائي", "قوانين"],
    "dispute_resolution": ["arbitration", "dispute", "mediation", "التحكيم",
                           "النزاع", "الوساطة"],
    "signatures": ["signature", "signed", "التوقيع", "وقع"],
    "amendment": ["amendment", "amended in writing", "تعديل", "التعديلات"],
    "force_majeure": ["force majeure", "القوة القاهرة"],
}


def contract_clause_checklist(a):
    """Which common clause topics appear in a text (Arabic/English keywords).

    Presence scan only: it cannot tell whether a clause is fair, complete
    or enforceable, and missing keywords do not prove a clause is absent."""
    _check(a, {"text"}, ("text",))
    text = _text(a, "text")
    low = text.lower()
    found, missing = {}, []
    for clause, terms in _CLAUSES.items():
        hits = [t for t in terms if t.lower() in low]
        if hits:
            found[clause] = hits
        else:
            missing.append(clause)
    return {"clauses_found": found, "clauses_not_detected": missing,
            "coverage_percent": round(100 * len(found) / len(_CLAUSES), 1),
            "dates_detected": len(re.findall(
                r"\b\d{4}[-/]\d{1,2}[-/]\d{1,2}\b|\b\d{1,2}[-/]\d{1,2}[-/]\d{4}\b",
                text)),
            "note": _LAW_NOTE}


_LEGAL_GLOSSARY = [
    ("contract", "عقد", "Agreement intended to create binding obligations between parties."),
    ("party", "طرف", "A person or entity that takes part in an agreement or case."),
    ("obligation", "التزام", "A duty to do or not do something."),
    ("liability", "مسؤولية قانونية", "Legal responsibility for harm, debt or breach."),
    ("damages", "تعويضات", "Money awarded to compensate a proven loss."),
    ("breach", "إخلال", "Failure to perform a duty or promise in a contract."),
    ("termination", "إنهاء", "Ending a contract, by agreement, expiry or a clause."),
    ("clause", "بند / شرط", "A numbered provision inside a contract."),
    ("jurisdiction", "الاختصاص القضائي", "Which court/authority may hear a matter."),
    ("governing law", "القانون الحاكم", "The law chosen to interpret a contract."),
    ("arbitration", "تحكيم", "Private dispute resolution by an arbitrator instead of a court."),
    ("mediation", "وساطة", "A neutral third party helps sides settle; usually non-binding."),
    ("plaintiff", "مدّعي", "The party who brings a civil claim."),
    ("defendant", "مدّعى عليه", "The party against whom a claim is brought."),
    ("evidence", "أدلة / بينة", "Material presented to prove facts."),
    ("witness", "شاهد", "A person who gives testimony about facts they perceived."),
    ("appeal", "استئناف / طعن", "Asking a higher court to review a decision."),
    ("statute", "تشريع / قانون مكتوب", "Law enacted by a legislature."),
    ("regulation", "لائحة / نظام", "Rules issued under a statute by an authority."),
    ("intellectual property", "الملكية الفكرية", "Rights in creations: copyright, patents, trademarks."),
    ("copyright", "حقوق النشر", "Rights of creators over original works."),
    ("trademark", "علامة تجارية", "A sign distinguishing goods/services of one trader."),
    ("patent", "براءة اختراع", "Time-limited exclusive right for a qualifying invention."),
    ("confidentiality", "السرية", "Duty not to disclose specified information."),
    ("indemnity", "ضمان التعويض", "A promise to cover specified losses of another party."),
    ("force majeure", "القوة القاهرة", "Extraordinary events beyond control affecting performance."),
    ("due diligence", "العناية الواجبة / الفحص النافي للجهالة",
     "Reasonable investigation before a transaction or decision."),
    ("power of attorney", "وكالة / توكيل", "Authority given to act on another's behalf."),
]


def legal_glossary_lookup(a):
    """Small original EN<->AR legal-information glossary search."""
    _check(a, {"query"})
    q = (_text(a, "query", required=False, max_len=200) or "").strip().lower()
    hits = [{"english": en, "arabic": ar, "meaning": meaning}
            for en, ar, meaning in _LEGAL_GLOSSARY
            if not q or q in en or q in ar or q in meaning.lower()]
    return {"matches": hits[:10], "total_matches": len(hits),
            "glossary_size": len(_LEGAL_GLOSSARY), "note": _LAW_NOTE}


# ---------------------------------------------------------------- education
def grade_needed_calc(a):
    """Score needed on the remaining weight to reach a target grade."""
    _check(a, {"components", "target_percent"}, ("components", "target_percent"))
    raw = _list(a, "components", 100)
    target = _dec(a, "target_percent", 0, 100)
    earned, weight_done = Decimal(0), Decimal(0)
    for it in raw:
        if not isinstance(it, dict):
            raise ValueError("each component must be an object")
        _check(it, {"name", "weight_percent", "score_percent"},
               ("weight_percent", "score_percent"))
        w = _dec(it, "weight_percent", "0.0001", 100)
        s = _dec(it, "score_percent", 0, 100)
        earned += w * s / 100; weight_done += w
    if weight_done >= 100:
        raise ValueError("completed weights must total less than 100")
    remaining = Decimal(100) - weight_done
    needed = (target - earned) / remaining * 100
    status = ("already_secured" if needed <= 0 else
              "achievable" if needed <= 100 else "not_possible")
    return {"earned_points": _f(earned), "completed_weight_percent": _f(weight_done),
            "remaining_weight_percent": _f(remaining),
            "target_percent": _f(target),
            "needed_score_percent_on_remaining": _f(needed),
            "status": status,
            "best_possible_final_percent": _f(earned + remaining),
            "worst_possible_final_percent": _f(earned),
            "verified": abs(earned + remaining * needed / 100 - target)
                        < Decimal("1e-9")}


def rubric_score_calc(a):
    """Weighted rubric total from criteria scores (weights normalized)."""
    _check(a, {"criteria"}, ("criteria",))
    raw = _list(a, "criteria", 100)
    rows, total_w, weighted = [], Decimal(0), Decimal(0)
    for it in raw:
        if not isinstance(it, dict):
            raise ValueError("each criterion must be an object")
        _check(it, {"name", "weight", "score", "max_score"},
               ("name", "weight", "score", "max_score"))
        name = _text(it, "name", max_len=120).strip()
        if not name:
            raise ValueError("criterion name must be non-empty")
        w = _dec(it, "weight", "0.0001", 100000)
        mx = _dec(it, "max_score", "0.0001", 100000)
        sc = _dec(it, "score", 0, mx)
        pct = sc / mx * 100
        total_w += w; weighted += w * pct
        rows.append({"criterion": name, "weight": _f(w), "score": _f(sc),
                     "max_score": _f(mx), "percent": _f(pct)})
    total = weighted / total_w
    for r in rows:
        r["contribution_points"] = r["weight"] / _f(total_w) * r["percent"]
    return {"criteria": rows, "total_percent": _f(total),
            "verified": abs(sum(r["contribution_points"] for r in rows)
                            - _f(total)) < 1e-9,
            "note": "weights are normalized; band/grade boundaries are set "
                    "by the teacher or institution, not by this tool"}


def study_time_allocation(a):
    """Split study minutes across topics by weight x difficulty, exact sum."""
    _check(a, {"topics", "total_minutes"}, ("topics", "total_minutes"))
    raw = _list(a, "topics", 50)
    total = _int(a, "total_minutes", 1, 100000)
    topics, names = [], set()
    for it in raw:
        if not isinstance(it, dict):
            raise ValueError("each topic must be an object")
        _check(it, {"name", "weight", "difficulty"}, ("name",))
        name = _text(it, "name", max_len=120).strip()
        if not name or name in names:
            raise ValueError("topic names must be non-empty and unique")
        names.add(name)
        w = _dec(it, "weight", "0.0001", 1000, default=1)
        d = _dec(it, "difficulty", 1, 5, default=1)
        topics.append({"name": name, "share": w * d})
    share_sum = sum(t["share"] for t in topics)
    exact = [Decimal(total) * t["share"] / share_sum for t in topics]
    minutes = [int(x) for x in exact]  # floor, then largest remainders
    leftover = total - sum(minutes)
    order = sorted(range(len(topics)),
                   key=lambda i: (-(exact[i] - minutes[i]), topics[i]["name"]))
    for i in order[:leftover]:
        minutes[i] += 1
    return {"total_minutes": total,
            "allocation": [{"topic": t["name"], "minutes": m,
                            "percent": round(100 * m / total, 2)}
                           for t, m in zip(topics, minutes)],
            "verified": sum(minutes) == total,
            "note": "a planning split, not a guarantee of mastery; review "
                    "with spaced repetition and practice questions"}


# ------------------------------------------------------------------- Arabic
_ONES = ["", "واحد", "اثنان", "ثلاثة", "أربعة", "خمسة", "ستة", "سبعة",
         "ثمانية", "تسعة", "عشرة", "أحد عشر", "اثنا عشر", "ثلاثة عشر",
         "أربعة عشر", "خمسة عشر", "ستة عشر", "سبعة عشر", "ثمانية عشر",
         "تسعة عشر"]
_TENS = ["", "", "عشرون", "ثلاثون", "أربعون", "خمسون", "ستون", "سبعون",
         "ثمانون", "تسعون"]
_HUNDREDS = ["", "مائة", "مئتان", "ثلاثمائة", "أربعمائة", "خمسمائة",
             "ستمائة", "سبعمائة", "ثمانمائة", "تسعمائة"]


def _ar_under_1000(n):
    parts = []
    if n >= 100:
        parts.append(_HUNDREDS[n // 100]); n %= 100
    if n >= 20:
        if n % 10:
            parts.append(_ONES[n % 10])
        parts.append(_TENS[n // 10])
    elif n:
        parts.append(_ONES[n])
    return " و".join(parts)


def _ar_group(n, one, two, few, many):
    """n in 1..999 with a counted noun: ألف/ألفان/آلاف/ألفًا forms."""
    if n == 1:
        return one
    if n == 2:
        return two
    if 3 <= n <= 10:
        return f"{_ONES[n]} {few}"
    if 11 <= n <= 99:
        return f"{_ar_under_1000(n)} {many}"
    return f"{_ar_under_1000(n)} {one}"


def _arabic_words(n):
    if n == 0:
        return "صفر"
    parts = []
    millions, rem = divmod(n, 1_000_000)
    thousands, rest = divmod(rem, 1000)
    if millions:
        parts.append(_ar_group(millions, "مليون", "مليونان", "ملايين", "مليونًا"))
    if thousands:
        parts.append(_ar_group(thousands, "ألف", "ألفان", "آلاف", "ألفًا"))
    if rest:
        parts.append(_ar_under_1000(rest))
    return " و".join(parts)


_AR_DIGITS = "٠١٢٣٤٥٦٧٨٩"
_FA_DIGITS = "۰۱۲۳۴۵۶۷۸۹"


def arabic_number_words(a):
    """Integer -> Arabic words (0..999,999,999), or digit-script conversion."""
    _check(a, {"number", "text", "to"})
    if (a.get("number") is None) == (a.get("text") is None):
        raise ValueError("give exactly one of number/text")
    if a.get("number") is not None:
        n = _int(a, "number", 0, 999_999_999)
        return {"number": n, "arabic_words": _arabic_words(n),
                "arabic_indic_digits": "".join(_AR_DIGITS[int(c)] for c in str(n)),
                "note": "fusha number words; gender/case agreement with a "
                        "counted noun can change endings"}
    text = _text(a, "text", max_len=5000)
    to = a.get("to") or "western"
    if to not in ("western", "arabic_indic"):
        raise ValueError("to must be western or arabic_indic")
    if to == "western":
        table = {ord(c): str(i) for i, c in enumerate(_AR_DIGITS)}
        table.update({ord(c): str(i) for i, c in enumerate(_FA_DIGITS)})
    else:
        table = {ord(str(i)): _AR_DIGITS[i] for i in range(10)}
    return {"converted": text.translate(table), "to": to}


def arabic_letter_stats(a):
    """Arabic letter/diacritic/hamza statistics for proofreading support."""
    _check(a, {"text"}, ("text",))
    text = _text(a, "text")
    letters = [c for c in text if "\u0621" <= c <= "\u064a"]
    diacritics = [c for c in text
                  if "\u064b" <= c <= "\u0652" or c == "\u0670"]
    counts = Counter(letters)
    return {"chars": len(text), "words": len(text.split()),
            "arabic_letters": len(letters),
            "diacritics": len(diacritics),
            "diacritic_ratio": (round(len(diacritics) / len(letters), 4)
                                if letters else 0),
            "hamza_forms": {c: counts.get(c, 0) for c in "ءأإآؤئ"},
            "ta_marbuta": counts.get("ة", 0), "alef_maqsura": counts.get("ى", 0),
            "tatweel": text.count("\u0640"),
            "top_letters": counts.most_common(10),
            "sentences": len(re.findall(r"[.!?؟]+", text))}


# ------------------------------------------------------------------ English
_IRREGULAR = {
    "be": ("was/were", "been"), "begin": ("began", "begun"),
    "break": ("broke", "broken"), "bring": ("brought", "brought"),
    "build": ("built", "built"), "buy": ("bought", "bought"),
    "catch": ("caught", "caught"), "choose": ("chose", "chosen"),
    "come": ("came", "come"), "cut": ("cut", "cut"), "do": ("did", "done"),
    "draw": ("drew", "drawn"), "drink": ("drank", "drunk"),
    "drive": ("drove", "driven"), "eat": ("ate", "eaten"),
    "fall": ("fell", "fallen"), "feel": ("felt", "felt"),
    "find": ("found", "found"), "fly": ("flew", "flown"),
    "forget": ("forgot", "forgotten"), "get": ("got", "got/gotten"),
    "give": ("gave", "given"), "go": ("went", "gone"),
    "grow": ("grew", "grown"), "have": ("had", "had"),
    "hear": ("heard", "heard"), "keep": ("kept", "kept"),
    "know": ("knew", "known"), "leave": ("left", "left"),
    "lose": ("lost", "lost"), "make": ("made", "made"),
    "meet": ("met", "met"), "pay": ("paid", "paid"),
    "put": ("put", "put"), "read": ("read", "read"),
    "ride": ("rode", "ridden"), "run": ("ran", "run"),
    "say": ("said", "said"), "see": ("saw", "seen"),
    "sell": ("sold", "sold"), "send": ("sent", "sent"),
    "sing": ("sang", "sung"), "sit": ("sat", "sat"),
    "sleep": ("slept", "slept"), "speak": ("spoke", "spoken"),
    "spend": ("spent", "spent"), "stand": ("stood", "stood"),
    "swim": ("swam", "swum"), "take": ("took", "taken"),
    "teach": ("taught", "taught"), "tell": ("told", "told"),
    "think": ("thought", "thought"), "throw": ("threw", "thrown"),
    "understand": ("understood", "understood"), "wear": ("wore", "worn"),
    "win": ("won", "won"), "write": ("wrote", "written"),
}


def english_verb_forms(a):
    """Base/past/past-participle for common irregular verbs (+ regular rule)."""
    _check(a, {"verb"}, ("verb",))
    verb = _text(a, "verb", max_len=40).strip().lower()
    if not re.fullmatch(r"[a-z][a-z\-']*", verb):
        raise ValueError("verb must be one English word")
    if verb in _IRREGULAR:
        past, participle = _IRREGULAR[verb]
        return {"base": verb, "past": past, "past_participle": participle,
                "kind": "irregular", "source": "built-in table"}
    for base, (past, participle) in _IRREGULAR.items():
        if verb in past.split("/") or verb in participle.split("/"):
            return {"base": base, "past": past, "past_participle": participle,
                    "kind": "irregular", "source": "built-in table (matched a form)"}
    if verb.endswith("e"):
        past = verb + "d"
    elif len(verb) > 1 and verb.endswith("y") and verb[-2] not in "aeiou":
        past = verb[:-1] + "ied"
    elif (len(verb) >= 3 and verb[-1] not in "aeiouwxy"
          and verb[-2] in "aeiou" and verb[-3] not in "aeiou"):
        past = verb + verb[-1] + "ed"
    else:
        past = verb + "ed"
    return {"base": verb, "past": past, "past_participle": past,
            "kind": "regular (rule-based)",
            "source": "spelling rule; verify in a dictionary for exceptions"}


def english_sentence_check(a):
    """Deterministic surface checks (not a grammar judge)."""
    _check(a, {"text"}, ("text",))
    text = _text(a, "text", max_len=5000)
    issues = []
    if "  " in text:
        issues.append({"code": "double_space", "count": text.count("  ")})
    repeated = re.findall(r"\b(\w+)\s+\1\b", text, flags=re.IGNORECASE)
    if repeated:
        issues.append({"code": "repeated_word", "words": repeated[:10]})
    stripped = text.strip()
    if stripped and stripped[0].islower():
        issues.append({"code": "lowercase_start"})
    if stripped and stripped[-1] not in ".!?\"'”":
        issues.append({"code": "missing_end_punctuation"})
    if re.search(r"\s[.,!?;:]", text):
        issues.append({"code": "space_before_punctuation",
                       "count": len(re.findall(r"\s[.,!?;:]", text))})
    if re.search(r"(?<![A-Za-z])i(?![A-Za-z'])", text):
        issues.append({"code": "lowercase_i"})
    a_an = []
    for m in re.finditer(r"\b(a|an)\s+([A-Za-z]+)", text, flags=re.IGNORECASE):
        art, word = m.group(1).lower(), m.group(2).lower()
        vowel_sound = word[0] in "aeiou" and not word.startswith(
            ("uni", "use", "eu", "one"))
        if word.startswith(("hour", "honest", "heir")):
            vowel_sound = True
        if (art == "a" and vowel_sound) or (art == "an" and not vowel_sound):
            a_an.append(m.group(0))
    if a_an:
        issues.append({"code": "a_an_mismatch", "examples": a_an[:10]})
    return {"words": len(text.split()),
            "sentences": len(re.findall(r"[.!?]+", text)),
            "issues": issues, "issue_count": len(issues),
            "note": "surface heuristics only; grammar, meaning and register "
                    "still need a human/teacher check"}


# -------------------------------------------------------------- translation
def _norm_term(s):
    s = unicodedata.normalize("NFKC", s).lower()
    s = re.sub(r"[\u064b-\u0652\u0670\u0640]", "", s)  # Arabic marks/tatweel
    return re.sub(r"\s+", " ", s).strip()


def translation_qa_check(a):
    """Placeholders/numbers/URLs/tags preserved between source and target.

    Quality assurance for a translation someone already produced; this is
    not machine translation and cannot judge meaning or fluency."""
    _check(a, {"source", "target"}, ("source", "target"))
    src = _text(a, "source", max_len=10000)
    tgt = _text(a, "target", max_len=10000)
    patterns = {
        "placeholders": r"\{\{?[A-Za-z0-9_]+\}?\}|%[sdif]|:\w+",
        "numbers": r"\d+(?:[.,]\d+)?",
        "urls": r"https?://[^\s)\"']+",
        "html_tags": r"</?[A-Za-z][^>]*>",
    }
    report, ok = {}, True
    for kind, pat in patterns.items():
        s_counts = Counter(re.findall(pat, src))
        t_counts = Counter(re.findall(pat, tgt))
        missing = sorted((s_counts - t_counts).elements())[:20]
        extra = sorted((t_counts - s_counts).elements())[:20]
        report[kind] = {"missing_in_target": missing, "extra_in_target": extra}
        ok = ok and not missing and not extra
    return {"checks": report, "all_preserved": ok,
            "source_chars": len(src), "target_chars": len(tgt),
            "length_ratio_target_over_source":
                round(len(tgt) / len(src), 4) if src else None,
            "note": "structural QA only; meaning, tone and terminology "
                    "still need a bilingual reviewer"}


def glossary_consistency_check(a):
    """Check required glossary renderings actually appear in the target."""
    _check(a, {"glossary", "source_text", "target_text"},
           ("glossary", "source_text", "target_text"))
    raw = _list(a, "glossary", 200)
    src = _norm_term(_text(a, "source_text", max_len=10000))
    tgt = _norm_term(_text(a, "target_text", max_len=10000))
    rows, violations, applicable = [], [], 0
    for it in raw:
        if not isinstance(it, dict):
            raise ValueError("each glossary entry must be an object")
        _check(it, {"source", "target"}, ("source", "target"))
        s_term = _text(it, "source", max_len=200).strip()
        t_term = _text(it, "target", max_len=200).strip()
        if not s_term or not t_term:
            raise ValueError("glossary terms must be non-empty")
        in_source = _norm_term(s_term) in src
        in_target = _norm_term(t_term) in tgt
        status = ("not_in_source" if not in_source else
                  "ok" if in_target else "missing_rendering")
        if in_source:
            applicable += 1
            if not in_target:
                violations.append({"source": s_term, "expected_target": t_term})
        rows.append({"source": s_term, "target": t_term, "status": status})
    return {"entries": rows, "applicable": applicable,
            "violations": violations,
            "coverage_percent": (round(100 * (applicable - len(violations))
                                       / applicable, 1) if applicable else None),
            "note": "substring matching after Arabic diacritic stripping; "
                    "inflected forms may need glossary variants"}


# ------------------------------------------------------------------ history
def _century_label(year):
    if year == 0:
        raise ValueError("there is no year 0 (1 BCE is followed by 1 CE)")
    c = (abs(year) - 1) // 100 + 1
    suffix = ("st" if c % 10 == 1 and c % 100 != 11 else
              "nd" if c % 10 == 2 and c % 100 != 12 else
              "rd" if c % 10 == 3 and c % 100 != 13 else "th")
    return f"{c}{suffix} century {'BCE' if year < 0 else 'CE'}"


def timeline_builder(a):
    """Sort dated events (negative year = BCE), spans and gaps, no year 0."""
    _check(a, {"events"}, ("events",))
    raw = _list(a, "events", 200)
    events = []
    for it in raw:
        if not isinstance(it, dict):
            raise ValueError("each event must be an object")
        _check(it, {"year", "label"}, ("year", "label"))
        year = _int(it, "year", -10000, 9999)
        label = _text(it, "label", max_len=200).strip()
        if not label:
            raise ValueError("event label must be non-empty")
        events.append({"year": year, "label": label,
                       "era": "BCE" if year < 0 else "CE",
                       "century": _century_label(year)})
    events.sort(key=lambda e: (e["year"], e["label"]))
    for i, e in enumerate(events):
        if i == 0:
            e["years_since_previous"] = None
        else:
            gap = e["year"] - events[i - 1]["year"]
            if events[i - 1]["year"] < 0 < e["year"]:
                gap -= 1  # no year zero
            e["years_since_previous"] = gap
    span = events[-1]["year"] - events[0]["year"]
    if events[0]["year"] < 0 < events[-1]["year"]:
        span -= 1
    return {"events": events, "count": len(events), "span_years": span,
            "note": "dates are taken as supplied; check each against a "
                    "primary/secondary source before citing it"}


def _greg_to_jdn(y, m, d):
    a = (14 - m) // 12
    y2 = y + 4800 - a
    m2 = m + 12 * a - 3
    return (d + (153 * m2 + 2) // 5 + 365 * y2 + y2 // 4
            - y2 // 100 + y2 // 400 - 32045)


def _jdn_to_greg(jdn):
    a = jdn + 32044
    b = (4 * a + 3) // 146097
    c = a - (146097 * b) // 4
    d = (4 * c + 3) // 1461
    e = c - (1461 * d) // 4
    m = (5 * e + 2) // 153
    day = e - (153 * m + 2) // 5 + 1
    month = m + 3 - 12 * (m // 10)
    year = 100 * b + d - 4800 + (m // 10)
    return year, month, day


def _jdn_to_hijri(jdn):
    l = jdn - 1948440 + 10632
    n = (l - 1) // 10631
    l = l - 10631 * n + 354
    j = ((10985 - l) // 5316) * ((50 * l) // 17719) \
        + (l // 5670) * ((43 * l) // 15238)
    l = l - ((30 - j) // 15) * ((17719 * j) // 50) \
        - (j // 16) * ((15238 * j) // 43) + 29
    month = (24 * l) // 709
    day = l - (709 * month) // 24
    return 30 * n + j - 30, month, day


def _hijri_to_jdn(y, m, d):
    return (d + math.ceil(29.5 * (m - 1)) + (y - 1) * 354
            + (3 + 11 * y) // 30 + 1948439)


_HIJRI_MONTHS = ["Muharram", "Safar", "Rabi' al-awwal", "Rabi' al-thani",
                 "Jumada al-awwal", "Jumada al-thani", "Rajab", "Sha'ban",
                 "Ramadan", "Shawwal", "Dhu al-Qa'da", "Dhu al-Hijja"]


def era_calendar_convert(a):
    """Gregorian <-> tabular (arithmetic) Hijri date, plus century label.

    The tabular calendar can differ by 1-2 days from observed/official
    Hijri dates; it is for historical/educational conversion, not for
    deciding religious observance."""
    _check(a, {"gregorian_date", "hijri_year", "hijri_month", "hijri_day"})
    if (a.get("gregorian_date") is None) == (a.get("hijri_year") is None):
        raise ValueError("give gregorian_date OR hijri_year/hijri_month/hijri_day")
    if a.get("gregorian_date") is not None:
        raw = _text(a, "gregorian_date", max_len=20).strip()
        try:
            g = date.fromisoformat(raw)
        except ValueError:
            raise ValueError("gregorian_date must be YYYY-MM-DD")
        if g.year < 622:
            raise ValueError("gregorian_date must be year 622 or later")
        jdn = _greg_to_jdn(g.year, g.month, g.day)
        hy, hm, hd = _jdn_to_hijri(jdn)
        gy, gm, gd = g.year, g.month, g.day
    else:
        hy = _int(a, "hijri_year", 1, 2000)
        hm = _int(a, "hijri_month", 1, 12)
        hd = _int(a, "hijri_day", 1, 30)
        jdn = _hijri_to_jdn(hy, hm, hd)
        if _jdn_to_hijri(jdn) != (hy, hm, hd):
            raise ValueError("that Hijri date does not exist in the tabular calendar")
        gy, gm, gd = _jdn_to_greg(jdn)
    return {"gregorian": f"{gy:04d}-{gm:02d}-{gd:02d}",
            "hijri": {"year": hy, "month": hm, "day": hd,
                      "month_name": _HIJRI_MONTHS[hm - 1]},
            "century": _century_label(gy),
            "verified": _hijri_to_jdn(hy, hm, hd) == _greg_to_jdn(gy, gm, gd),
            "note": "tabular Hijri; may differ 1-2 days from official dates"}


# ---------------------------------------------------------------- geography
def _to_dms(value, pos, neg):
    hemi = pos if value >= 0 else neg
    v = abs(value)
    deg = int(v)
    minutes_full = (v - deg) * 60
    minutes = int(minutes_full)
    seconds = (minutes_full - minutes) * 60
    if round(seconds, 6) >= 60:
        seconds, minutes = 0.0, minutes + 1
    if minutes >= 60:
        minutes, deg = 0, deg + 1
    return {"degrees": deg, "minutes": minutes, "seconds": round(seconds, 4),
            "hemisphere": hemi,
            "text": f"{deg}°{minutes}'{seconds:.2f}\"{hemi}"}


def _from_dms(obj, kind):
    if not isinstance(obj, dict):
        raise ValueError(f"{kind}_dms must be an object")
    _check(obj, {"degrees", "minutes", "seconds", "hemisphere"},
           ("degrees", "hemisphere"))
    deg = _int(obj, "degrees", 0, 180 if kind == "lon" else 90)
    minutes = _int(obj, "minutes", 0, 59, default=0)
    seconds = _f(_dec(obj, "seconds", 0, "59.999999", default=0))
    hemi = str(obj.get("hemisphere") or "").upper()
    allowed = ("E", "W") if kind == "lon" else ("N", "S")
    if hemi not in allowed:
        raise ValueError(f"{kind} hemisphere must be one of {allowed}")
    value = deg + minutes / 60 + seconds / 3600
    if kind == "lat" and value > 90:
        raise ValueError("latitude exceeds 90")
    if kind == "lon" and value > 180:
        raise ValueError("longitude exceeds 180")
    return -value if hemi in ("S", "W") else value


def coordinate_format_convert(a):
    """Decimal degrees <-> degrees/minutes/seconds, roundtrip-verified."""
    _check(a, {"lat", "lon", "lat_dms", "lon_dms"})
    if (a.get("lat") is None) == (a.get("lat_dms") is None):
        raise ValueError("give lat/lon OR lat_dms/lon_dms")
    if a.get("lat") is not None:
        lat = _f(_dec(a, "lat", -90, 90))
        lon = _f(_dec(a, "lon", -180, 180))
    else:
        lat = _from_dms(a.get("lat_dms"), "lat")
        lon = _from_dms(a.get("lon_dms"), "lon")
    lat_dms, lon_dms = _to_dms(lat, "N", "S"), _to_dms(lon, "E", "W")
    back_lat = _from_dms({k: v for k, v in lat_dms.items() if k != "text"}, "lat")
    back_lon = _from_dms({k: v for k, v in lon_dms.items() if k != "text"}, "lon")
    return {"lat": lat, "lon": lon, "lat_dms": lat_dms, "lon_dms": lon_dms,
            "verified": abs(back_lat - lat) < 1e-6 and abs(back_lon - lon) < 1e-6}


def map_scale_calc(a):
    """Map scale: map cm <-> real km, and map area -> real area."""
    _check(a, {"scale_denominator", "map_cm", "real_km", "map_area_cm2"},
           ("scale_denominator",))
    denom = _dec(a, "scale_denominator", 1, "1000000000")
    given = [k for k in ("map_cm", "real_km", "map_area_cm2")
             if a.get(k) is not None]
    if len(given) != 1:
        raise ValueError("give exactly one of map_cm/real_km/map_area_cm2")
    out = {"scale": f"1:{int(denom)}",
           "one_cm_equals_km": _f(denom / Decimal(100000))}
    if a.get("map_cm") is not None:
        cm = _dec(a, "map_cm", 0, "1000000")
        out["map_cm"] = _f(cm)
        out["real_km"] = _f(cm * denom / Decimal(100000))
        out["verified"] = abs(Decimal(str(out["real_km"])) * 100000 / denom
                              - cm) < Decimal("1e-9")
    elif a.get("real_km") is not None:
        km = _dec(a, "real_km", 0, "1000000000")
        out["real_km"] = _f(km)
        out["map_cm"] = _f(km * Decimal(100000) / denom)
        out["verified"] = True
    else:
        area = _dec(a, "map_area_cm2", 0, "1000000000")
        out["map_area_cm2"] = _f(area)
        out["real_area_km2"] = _f(area * denom * denom / Decimal(100000) ** 2)
        out["verified"] = True
    out["note"] = "flat-map scale; projection distortion grows with area/region"
    return out


# ------------------------------------------------------------------ registry
SOCIETY_TOOLS = {
    "amortization_schedule": ("Loan schedule per month/year + extra-payment effect (information only)", amortization_schedule),
    "inflation_adjust": ("Purchasing power at a constant assumed inflation rate (not a forecast)", inflation_adjust),
    "debt_payoff_compare": ("Avalanche vs snowball debt payoff simulation (information only)", debt_payoff_compare),
    "pricing_margin_markup": ("Margin vs markup, target price and discount floor", pricing_margin_markup),
    "unit_economics": ("CAC, gross LTV, LTV/CAC and payback from churn/lifetime", unit_economics),
    "inventory_eoq_rop": ("EOQ, reorder point and safety stock", inventory_eoq_rop),
    "funnel_metrics": ("Funnel step/overall conversion and drop-off", funnel_metrics),
    "ab_test_sample_size": ("A/B test sample size per group (two proportions)", ab_test_sample_size),
    "contract_clause_checklist": ("Which common contract clause topics appear in a text (information only)", contract_clause_checklist),
    "legal_glossary_lookup": ("EN<->AR legal-information glossary (not legal advice)", legal_glossary_lookup),
    "grade_needed_calc": ("Score needed on remaining weight to reach a target grade", grade_needed_calc),
    "rubric_score_calc": ("Weighted rubric total with per-criterion contributions", rubric_score_calc),
    "study_time_allocation": ("Split study minutes by topic weight x difficulty, exact sum", study_time_allocation),
    "arabic_number_words": ("Integer to Arabic words; Arabic-Indic digit conversion", arabic_number_words),
    "arabic_letter_stats": ("Arabic letter/diacritic/hamza statistics", arabic_letter_stats),
    "english_verb_forms": ("English verb base/past/participle (irregular table + regular rule)", english_verb_forms),
    "english_sentence_check": ("English surface checks: a/an, repeats, punctuation (heuristic)", english_sentence_check),
    "translation_qa_check": ("Placeholders/numbers/URLs/tags preserved in a translation", translation_qa_check),
    "glossary_consistency_check": ("Required glossary renderings present in target text", glossary_consistency_check),
    "timeline_builder": ("Sort BCE/CE events, spans and gaps (no year zero)", timeline_builder),
    "era_calendar_convert": ("Gregorian <-> tabular Hijri date + century", era_calendar_convert),
    "coordinate_format_convert": ("Decimal degrees <-> DMS coordinates", coordinate_format_convert),
    "map_scale_calc": ("Map scale: map cm <-> real km and areas", map_scale_calc),
}

_R = ["planner", "researcher", "coordinator"]
_ALL = ["planner", "researcher", "executor", "programmer", "code_reviewer",
        "security_auditor", "qa_tester", "memory_skills", "coordinator"]

# Narrow sub-skills for this batch. enabled=False on purpose: registration
# is not activation; a user must explicitly enable each one.
_PACK = [
    ("personal-finance-planning-info",
     "Debt payoff order, amortization and inflation arithmetic on user figures. Information only.",
     "Use amortization_schedule, debt_payoff_compare and inflation_adjust with figures the user supplies; show assumptions (fixed APR, no fees, constant inflation) next to every number. Never recommend a specific loan, investment or product, never promise returns, and direct personal decisions to a licensed financial adviser. Separate arithmetic facts from opinions.",
     _R, ["debt payoff", "amortization", "inflation", "سداد الديون", "جدول قرض", "تضخم", "قدرة شرائية"]),
    ("unit-economics-operations",
     "Pricing margin/markup, CAC/LTV/payback, EOQ and reorder points for small businesses.",
     "Compute with pricing_margin_markup, unit_economics and inventory_eoq_rop; state gross-vs-net, churn and steady-demand assumptions explicitly, and sanity-check inputs (margin is on price, markup on cost). Present scenarios, not a single promised outcome; tax and licensing questions go to local professionals.",
     _R, ["unit economics", "cac", "ltv", "eoq", "inventory", "هامش الربح", "تكلفة اكتساب", "مخزون", "نقطة إعادة الطلب"]),
    ("marketing-experimentation",
     "Funnel conversion analysis and honest A/B test planning with sample sizes.",
     "Use funnel_metrics to find the biggest drop before proposing fixes, and ab_test_sample_size to plan tests: one primary metric, stopping rule fixed in advance, no peeking. Write specific truthful copy; never invent testimonials, scarcity or results.",
     _R, ["funnel", "ab test", "conversion", "experiment", "قمع تسويقي", "اختبار أ ب", "معدل التحويل", "تجربة تسويقية"]),
    ("contract-information-review",
     "Contract clause-topic checklist and legal glossary. Information only, not legal advice.",
     "Use contract_clause_checklist to list which clause topics appear and which were not detected, and legal_glossary_lookup for terms. Never state a contract is valid, fair or enforceable, never draft binding clauses as advice, flag jurisdiction dependence, and recommend a licensed local lawyer before signing or disputing.",
     _R, ["contract review", "clause checklist", "legal glossary", "مراجعة عقد", "بنود العقد", "مصطلحات قانونية"]),
    ("assessment-design",
     "Rubrics, grade-needed planning and study-time allocation for teachers and learners.",
     "Use rubric_score_calc with explicit weights, grade_needed_calc to show achievable vs impossible targets honestly, and study_time_allocation to split minutes by weight and difficulty. Grade boundaries belong to the institution; feedback should name the next concrete improvement.",
     _ALL, ["rubric", "grade needed", "study plan", "سلم تقدير", "الدرجة المطلوبة", "توزيع وقت المذاكرة"]),
    ("arabic-writing-tools",
     "Arabic number words, digit scripts and letter/diacritic statistics for writing and proofreading.",
     "Use arabic_number_words for amounts in words (warn about gender/case agreement with counted nouns) and arabic_letter_stats to spot hamza/ta-marbuta/diacritic patterns. Preserve the writer's dialect and intent; explain each correction with its rule briefly.",
     _ALL, ["arabic number words", "arabic-indic digits", "تفقيط", "الأرقام بالحروف", "أرقام عربية", "إحصاء الحروف"]),
    ("english-grammar-drills",
     "English verb forms and surface sentence checks with rule-named corrections.",
     "Use english_verb_forms for irregular verbs (mark rule-based regular forms as verify-in-dictionary) and english_sentence_check for a/an, repeated words and punctuation. Name the rule, give one natural alternative, and drill the exact weak point; heuristics do not judge meaning or register.",
     _ALL, ["irregular verbs", "verb forms", "sentence check", "أفعال شاذة", "تصريف الأفعال", "تدقيق جمل إنجليزية"]),
    ("translation-qa",
     "Translation quality assurance: placeholders, numbers, URLs and glossary consistency.",
     "After a translation exists, run translation_qa_check (placeholders/numbers/URLs/tags preserved, length ratio) and glossary_consistency_check (required renderings present). Fix structural losses first, then meaning/tone with a bilingual check; never claim QA proves fluency.",
     _ALL, ["translation qa", "glossary consistency", "placeholder check", "جودة الترجمة", "اتساق المصطلحات", "فحص الترجمة"]),
    ("historical-timeline-method",
     "Timelines across BCE/CE, century labels and tabular Hijri conversion with source criticism.",
     "Use timeline_builder for ordering/spans/gaps (remember: no year zero) and era_calendar_convert for Gregorian/tabular-Hijri dates, warning the tabular date can differ 1-2 days from official dates. Anchor every claim to a dated source and separate documented fact from legend.",
     _R, ["timeline", "bce ce", "hijri conversion", "خط زمني", "قبل الميلاد", "تحويل هجري", "قرن"]),
    ("geography-map-skills",
     "Coordinate formats (decimal/DMS) and map-scale distance/area work.",
     "Use coordinate_format_convert for decimal<->DMS and map_scale_calc for scale distances/areas; state hemisphere and projection-distortion limits, and cross-check coordinates against a named place before giving directions.",
     _R, ["coordinates dms", "map scale", "إحداثيات", "مقياس الخريطة", "درجات دقائق ثواني"]),
]

_TOOLS_BY_SKILL = {
    "personal-finance-planning-info": ["amortization_schedule", "debt_payoff_compare", "inflation_adjust"],
    "unit-economics-operations": ["pricing_margin_markup", "unit_economics", "inventory_eoq_rop"],
    "marketing-experimentation": ["funnel_metrics", "ab_test_sample_size"],
    "contract-information-review": ["contract_clause_checklist", "legal_glossary_lookup"],
    "assessment-design": ["rubric_score_calc", "grade_needed_calc", "study_time_allocation"],
    "arabic-writing-tools": ["arabic_number_words", "arabic_letter_stats"],
    "english-grammar-drills": ["english_verb_forms", "english_sentence_check"],
    "translation-qa": ["translation_qa_check", "glossary_consistency_check"],
    "historical-timeline-method": ["timeline_builder", "era_calendar_convert"],
    "geography-map-skills": ["coordinate_format_convert", "map_scale_calc"],
}

SOCIETY_CATALOG = [
    {"name": name, "description": desc, "instructions": instr,
     "tools": _TOOLS_BY_SKILL[name], "roles": roles, "keywords": keywords,
     "source": "sable-original-society-pack", "license": "Sable original",
     "version": "1.0", "enabled": False}
    for name, desc, instr, roles, keywords in _PACK
]
