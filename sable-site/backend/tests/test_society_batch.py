"""Society batch 2026-12-14: finance/business/marketing/law-information/
education/Arabic/English/translation/history/geography.

23 deterministic stdlib tools + 10 narrow skills. Registration is NOT
activation: tools need the existing approved=true enable step and skills
seed enabled=False. No network, no keys, no binding financial/legal advice.
"""
import os, sys, tempfile, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from pathlib import Path  # noqa: E402
from modules import db, powertools, security, skills  # noqa: E402
from modules.curated import CATALOG  # noqa: E402
from modules.deep_tools import DEEP_TOOLS  # noqa: E402
from modules.domain_tools import DOMAIN_TOOLS  # noqa: E402
from modules.field_tools import FIELD_TOOLS  # noqa: E402
from modules.learning_tools import LEARNING_TOOLS  # noqa: E402
from modules.pro_tools import PRO_TOOLS  # noqa: E402
from modules.society_tools import SOCIETY_CATALOG, SOCIETY_TOOLS  # noqa: E402

_d = Path(tempfile.mkdtemp(prefix="sable-society-batch-"))
security.init_secret(_d); db.init(_d)
USER = "society-test"


def close(a, b, tol=1e-9):
    assert abs(a - b) <= tol * max(1, abs(b)), (a, b)


def run(name, args):
    return SOCIETY_TOOLS[name][1](args)


def test_values():
    r = run("amortization_schedule",
            {"principal": 12000, "annual_rate_percent": 0, "months": 12})
    assert r["base_monthly_payment"] == 1000 and r["total_interest"] == 0
    assert r["schedule"][-1]["balance"] == 0 and r["verified"]
    r = run("amortization_schedule",
            {"principal": 100000, "annual_rate_percent": 6, "months": 360,
             "extra_monthly": 100})
    close(r["base_monthly_payment"], 599.55)
    assert r["months_actual"] == 252 and r["interest_saved_vs_no_extra"] > 39000
    assert "yearly_summary" in r and "schedule" not in r and r["verified"]

    r = run("inflation_adjust",
            {"amount": 1000, "annual_inflation_percent": 10, "years": 2})
    assert r["future_equivalent_needed"] == 1210
    close(r["purchasing_power_of_amount_then"], 826.45)

    r = run("debt_payoff_compare",
            {"monthly_budget": 600, "debts": [
                {"name": "small-low", "balance": 1000, "apr_percent": 5,
                 "min_payment": 50},
                {"name": "big-high", "balance": 6000, "apr_percent": 25,
                 "min_payment": 150}]})
    assert r["avalanche"]["paid_off"] and r["snowball"]["paid_off"]
    assert r["avalanche"]["total_interest"] < r["snowball"]["total_interest"]
    assert r["cheaper_by_interest"] == "avalanche"

    r = run("pricing_margin_markup",
            {"cost": 80, "target_margin_percent": 20, "discount_percent": 10})
    close(r["price"], 100); close(r["margin_percent"], 20)
    close(r["markup_percent"], 25); close(r["discounted_price"], 90)
    close(r["max_discount_before_loss_percent"], 20); assert r["verified"]

    r = run("unit_economics",
            {"price_per_month": 50, "variable_cost_per_month": 20, "cac": 300,
             "monthly_churn_percent": 5})
    close(r["expected_lifetime_months"], 20); close(r["gross_ltv"], 600)
    close(r["ltv_to_cac_ratio"], 2); close(r["payback_months"], 10)

    r = run("inventory_eoq_rop",
            {"annual_demand": 10000, "order_cost": 50,
             "holding_cost_per_unit_year": 2, "lead_time_days": 7,
             "daily_demand_std": 5})
    close(r["eoq_units"], 707.1067811865476)
    close(r["reorder_point_units"], 10000 / 365 * 7)
    assert r["safety_stock_units"] > 0 and r["verified"]

    r = run("funnel_metrics",
            {"stages": [{"name": "visits", "count": 10000},
                        {"name": "signup", "count": 2000},
                        {"name": "paid", "count": 500}], "revenue": 25000})
    close(r["overall_conversion_percent"], 5)
    assert r["biggest_drop_stage"] == "signup"
    close(r["revenue_per_final_stage"], 50)

    r = run("ab_test_sample_size",
            {"baseline_rate_percent": 10, "mde_percentage_points": 2})
    assert r["sample_per_group"] == 3839 and r["total_sample"] == 7678

    r = run("contract_clause_checklist",
            {"text": "Agreement between the parties. Payment by invoice. "
                     "Termination clause. Signed: X. Governing law: Iraq. "
                     "Dated 2026-12-14."})
    assert {"parties", "payment", "termination", "signatures",
            "governing_law"} <= set(r["clauses_found"])
    assert "confidentiality" in r["clauses_not_detected"]
    assert r["dates_detected"] == 1 and "not legal advice" in r["note"]

    r = run("legal_glossary_lookup", {"query": "تحكيم"})
    assert r["matches"][0]["english"] == "arbitration"
    assert "not legal advice" in r["note"]

    r = run("grade_needed_calc",
            {"components": [{"weight_percent": 40, "score_percent": 80}],
             "target_percent": 90})
    close(r["needed_score_percent_on_remaining"], 96.6666667, 1e-6)
    assert r["status"] == "achievable" and r["verified"]
    r = run("grade_needed_calc",
            {"components": [{"weight_percent": 90, "score_percent": 50}],
             "target_percent": 90})
    assert r["status"] == "not_possible"

    r = run("rubric_score_calc",
            {"criteria": [{"name": "a", "weight": 2, "score": 8, "max_score": 10},
                          {"name": "b", "weight": 1, "score": 5, "max_score": 10}]})
    close(r["total_percent"], 70); assert r["verified"]

    r = run("study_time_allocation",
            {"topics": [{"name": "math", "weight": 2, "difficulty": 5},
                        {"name": "history", "weight": 1, "difficulty": 1}],
             "total_minutes": 110})
    assert [x["minutes"] for x in r["allocation"]] == [100, 10] and r["verified"]

    assert run("arabic_number_words", {"number": 0})["arabic_words"] == "صفر"
    assert run("arabic_number_words", {"number": 1234})["arabic_words"] == \
        "ألف ومئتان وأربعة وثلاثون"
    assert run("arabic_number_words", {"number": 11000})["arabic_words"] == \
        "أحد عشر ألفًا"
    assert run("arabic_number_words",
               {"text": "سنة ٢٠٢٦", "to": "western"})["converted"] == "سنة 2026"
    assert run("arabic_number_words",
               {"text": "2026", "to": "arabic_indic"})["converted"] == "٢٠٢٦"

    r = run("arabic_letter_stats", {"text": "السَّلامُ عليكم، أهلاً وسهلاً!"})
    assert r["arabic_letters"] == 20 and r["diacritics"] == 5
    assert r["hamza_forms"]["أ"] == 1

    r = run("english_verb_forms", {"verb": "write"})
    assert (r["past"], r["past_participle"]) == ("wrote", "written")
    assert run("english_verb_forms", {"verb": "went"})["base"] == "go"
    assert run("english_verb_forms", {"verb": "study"})["past"] == "studied"
    assert run("english_verb_forms", {"verb": "stop"})["past"] == "stopped"

    r = run("english_sentence_check",
            {"text": "i saw a apple and an university  the the end"})
    codes = {i["code"] for i in r["issues"]}
    assert {"double_space", "repeated_word", "lowercase_start",
            "missing_end_punctuation", "lowercase_i",
            "a_an_mismatch"} <= codes
    r = run("english_sentence_check", {"text": "An hour ago, a university opened."})
    assert r["issue_count"] == 0, r

    r = run("translation_qa_check",
            {"source": "Hello {name}, 3 messages https://x.co/a",
             "target": "مرحبا، 5 رسائل"})
    assert r["all_preserved"] is False
    assert r["checks"]["placeholders"]["missing_in_target"] == ["{name}"]
    assert r["checks"]["numbers"]["missing_in_target"] == ["3"]
    r = run("translation_qa_check",
            {"source": "Hi {name}, 3 left", "target": "مرحبا {name}، بقي 3"})
    assert r["all_preserved"] is True

    r = run("glossary_consistency_check",
            {"glossary": [{"source": "contract", "target": "عقد"},
                          {"source": "court", "target": "محكمة"}],
             "source_text": "The contract and court", "target_text": "العقد فقط"})
    assert r["coverage_percent"] == 50
    assert r["violations"][0]["source"] == "court"

    r = run("timeline_builder",
            {"events": [{"year": 2026, "label": "now"},
                        {"year": -44, "label": "Caesar"},
                        {"year": 1, "label": "1CE"}]})
    assert [e["year"] for e in r["events"]] == [-44, 1, 2026]
    assert r["events"][1]["years_since_previous"] == 44  # no year zero
    assert r["span_years"] == 2069
    assert r["events"][0]["century"] == "1st century BCE"

    r = run("era_calendar_convert", {"gregorian_date": "2026-12-14"})
    assert r["hijri"] == {"year": 1448, "month": 7, "day": 4,
                          "month_name": "Rajab"} and r["verified"]
    r = run("era_calendar_convert",
            {"hijri_year": 1, "hijri_month": 1, "hijri_day": 1})
    assert r["gregorian"] == "0622-07-19" and r["verified"]
    r = run("era_calendar_convert",
            {"hijri_year": 1447, "hijri_month": 1, "hijri_day": 1})
    assert r["gregorian"] == "2025-06-27"  # tabular, may differ from official

    r = run("coordinate_format_convert", {"lat": 33.3152, "lon": 44.3661})
    assert r["lat_dms"]["text"] == "33°18'54.72\"N" and r["verified"]
    r2 = run("coordinate_format_convert",
             {"lat_dms": {"degrees": 33, "minutes": 18, "seconds": 54.72,
                          "hemisphere": "N"},
              "lon_dms": {"degrees": 44, "minutes": 21, "seconds": 57.96,
                          "hemisphere": "E"}})
    close(r2["lat"], 33.3152, 1e-6); close(r2["lon"], 44.3661, 1e-6)

    r = run("map_scale_calc", {"scale_denominator": 50000, "map_cm": 4})
    close(r["real_km"], 2); assert r["verified"]
    r = run("map_scale_calc", {"scale_denominator": 50000, "map_area_cm2": 4})
    close(r["real_area_km2"], 1)
    print("society tool values ok", len(SOCIETY_TOOLS))


def test_rejections():
    bad = [
        ("amortization_schedule", {"principal": -1, "annual_rate_percent": 5, "months": 12}),
        ("amortization_schedule", {"principal": 100, "annual_rate_percent": 5, "months": 601}),
        ("amortization_schedule", {"principal": True, "annual_rate_percent": 5, "months": 12}),
        ("inflation_adjust", {"amount": 100, "annual_inflation_percent": 101, "years": 1}),
        ("debt_payoff_compare", {"monthly_budget": 10, "debts": [
            {"name": "x", "balance": 100, "apr_percent": 5, "min_payment": 50}]}),
        ("pricing_margin_markup", {"cost": 80, "price": 100, "markup_percent": 25}),
        ("pricing_margin_markup", {"cost": 80, "target_margin_percent": 100}),
        ("unit_economics", {"price_per_month": 50, "variable_cost_per_month": 20, "cac": 1}),
        ("inventory_eoq_rop", {"annual_demand": 0, "order_cost": 1,
                               "holding_cost_per_unit_year": 1, "lead_time_days": 1}),
        ("funnel_metrics", {"stages": [{"name": "a", "count": 10},
                                       {"name": "b", "count": 20}]}),
        ("ab_test_sample_size", {"baseline_rate_percent": 99,
                                 "mde_percentage_points": 2}),
        ("ab_test_sample_size", {"baseline_rate_percent": 10,
                                 "mde_percentage_points": 2, "alpha": 0.2}),
        ("contract_clause_checklist", {"text": "x" * 20001}),
        ("grade_needed_calc", {"components": [{"weight_percent": 100,
                                               "score_percent": 50}],
                               "target_percent": 90}),
        ("rubric_score_calc", {"criteria": [{"name": "a", "weight": 1,
                                             "score": 11, "max_score": 10}]}),
        ("study_time_allocation", {"topics": [{"name": "a", "difficulty": 6}],
                                   "total_minutes": 60}),
        ("arabic_number_words", {"number": 1000000000}),
        ("arabic_number_words", {"number": 5, "text": "5"}),
        ("english_verb_forms", {"verb": "two words"}),
        ("translation_qa_check", {"source": "x" * 10001, "target": "y"}),
        ("timeline_builder", {"events": [{"year": 0, "label": "zero"}]}),
        ("era_calendar_convert", {"gregorian_date": "0600-01-01"}),
        ("era_calendar_convert", {"hijri_year": 1447, "hijri_month": 2,
                                  "hijri_day": 30}),
        ("coordinate_format_convert", {"lat": 91, "lon": 0}),
        ("map_scale_calc", {"scale_denominator": 50000, "map_cm": 1, "real_km": 1}),
        ("map_scale_calc", {"scale_denominator": 50000, "map_cm": 1, "evil": 1}),
    ]
    for name, args in bad:
        try:
            run(name, args)
        except ValueError:
            continue
        raise AssertionError(f"{name} accepted bad args {args}")
    print("society rejections ok", len(bad))


def test_registration_not_activation():
    previous = (set(DOMAIN_TOOLS) | set(DEEP_TOOLS) | set(FIELD_TOOLS)
                | set(LEARNING_TOOLS) | set(PRO_TOOLS))
    assert not (set(SOCIETY_TOOLS) & previous), "tool name duplicates an old batch"
    assert set(SOCIETY_TOOLS) <= set(powertools.TOOLS)
    assert len(SOCIETY_TOOLS) == 23 and len(SOCIETY_CATALOG) == 10
    names = [c["name"] for c in CATALOG]
    assert len(names) == len(set(names)), "duplicate skill names in catalog"
    society = [c for c in CATALOG if c["name"] in {s["name"] for s in SOCIETY_CATALOG}]
    assert len(society) == 10
    assert all(c["enabled"] is False for c in society), "must seed disabled"
    for c in society:
        assert c["tools"] and all(t in SOCIETY_TOOLS for t in c["tools"])
        assert c["keywords"] and c["roles"] and c["license"] == "Sable original"
    # Seeded for a fresh user but NOT enabled, and find-skills (no approval)
    # must not apply them.
    data = skills.list_skills(USER)
    seeded = {s["name"]: s for s in data["local"]}
    for c in society:
        assert c["name"] in seeded and not seeded[c["name"]]["enabled"]
    r = skills.find_skills(USER, {"request": "سداد الديون وجدول قرض وتضخم"})
    applied = [a["name"] for a in r["applied"]]
    assert "personal-finance-planning-info" not in applied, applied
    assert len(applied) <= 3
    # Power-tool catalog: present, disabled for this user; enable needs approval.
    cat = powertools.catalog(USER)
    by_name = {t["name"]: t for t in cat["tools"]}
    assert all(by_name[n]["enabled"] is False for n in SOCIETY_TOOLS)
    try:
        powertools.enable(USER, {"names": ["funnel_metrics"]})
        raise AssertionError("enable without approval succeeded")
    except PermissionError:
        pass
    print("registration ok: tools", len(powertools.TOOLS),
          "catalog", len(CATALOG), "society skills disabled")


def test_safety_limits_and_source():
    by = {c["name"]: c["instructions"].lower() for c in SOCIETY_CATALOG}
    assert "never recommend a specific loan" in by["personal-finance-planning-info"]
    assert "never state a contract is valid" in by["contract-information-review"]
    assert "licensed local lawyer" in by["contract-information-review"]
    assert "no year zero" in by["historical-timeline-method"]
    src = Path(__file__).with_name("..").joinpath(
        "modules", "society_tools.py").resolve().read_text(encoding="utf-8")
    for banned in ("import os", "import sys", "subprocess", "socket",
                   "urllib", "requests", "open(", "eval(", "exec(",
                   "api_key", "password", "token"):
        assert banned not in src, banned
    print("safety limits + clean source ok")


def test_speed():
    cases = [
        ("amortization_schedule", {"principal": 100000, "annual_rate_percent": 6, "months": 360}),
        ("debt_payoff_compare", {"monthly_budget": 600, "debts": [
            {"name": "a", "balance": 1000, "apr_percent": 5, "min_payment": 50},
            {"name": "b", "balance": 6000, "apr_percent": 25, "min_payment": 150}]}),
        ("contract_clause_checklist", {"text": "payment termination signed " * 500}),
        ("timeline_builder", {"events": [{"year": 1900 + i, "label": str(i)}
                                         for i in range(100)]}),
    ]
    t0 = time.perf_counter()
    for _ in range(50):
        for name, args in cases:
            run(name, args)
    elapsed = time.perf_counter() - t0
    assert elapsed < 5, elapsed
    print(f"society speed ok {elapsed:.3f}s for 200 runs")


if __name__ == "__main__":
    test_values(); test_rejections(); test_registration_not_activation()
    test_safety_limits_and_source(); test_speed()
    print("SOCIETY BATCH TESTS PASS")
