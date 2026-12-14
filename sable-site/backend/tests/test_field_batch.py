"""Field batch 2026-12-14: 21 deterministic tools + 13 original skills.

Exact known values, strict rejections, registry/catalog/find-skills wiring,
per-user auto-link, cap 3, safety limits, speed. No network."""
import os, sys, tempfile, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from pathlib import Path  # noqa: E402
from modules import db, powertools, security, skills  # noqa: E402
from modules.curated import CATALOG  # noqa: E402
from modules.deep_tools import DEEP_TOOLS  # noqa: E402
from modules.domain_skills import DOMAIN_CATALOG  # noqa: E402
from modules.domain_tools import DOMAIN_TOOLS  # noqa: E402
from modules.field_tools import FIELD_TOOLS  # noqa: E402

_d = Path(tempfile.mkdtemp(prefix="sable-field-batch-"))
security.init_secret(_d); db.init(_d)
USER = "field-test"

NEW_SKILLS = ["mathematics-mastery", "statistics-probability",
              "linguistics-phonetics", "accounting-bookkeeping",
              "materials-science", "public-health-information",
              "nutrition-information", "veterinary-information",
              "oceanography-marine", "aviation-basics",
              "automotive-mechanics", "construction-estimating",
              "journalism-media-literacy"]


def close(a, b, tol=1e-9):
    assert abs(a - b) <= tol * max(1, abs(b)), (a, b)


def run(name, args):
    return FIELD_TOOLS[name][1](args)


def test_values():
    r = run("fraction_simplify", {"numerator": 84, "denominator": -126})
    assert (r["numerator"], r["denominator"], r["mixed"]) == (-2, 3, "-2/3") and r["verified"]
    r = run("quadratic_roots", {"a": 1, "b": -5, "c": 6})
    assert sorted(x["real"] for x in r["roots"]) == [2.0, 3.0] and r["verified"]
    r = run("quadratic_roots", {"a": 1, "b": 0, "c": 1})
    assert r["kind"] == "complex_pair" and r["roots"][0] == {"real": 0.0, "imag": 1.0}
    r = run("combinatorics", {"n": 10, "r": 3})
    assert r["combinations"] == "120" and r["permutations"] == "720" and r["verified"]
    r = run("sequence_series", {"kind": "arithmetic", "first": 1, "difference_or_ratio": 2, "n": 100})
    close(r["nth_term"], 199); close(r["sum_first_n"], 10000)
    r = run("sequence_series", {"kind": "geometric", "first": 3, "difference_or_ratio": 2, "n": 5})
    close(r["nth_term"], 48); close(r["sum_first_n"], 93)
    r = run("triangle_solve", {"a": 3, "b": 4, "c": 5})
    close(r["area"], 6); assert r["type_by_angle"] == "right" and r["verified"]
    close(max(r["angles_deg_sorted_by_side"]), 90)
    r = run("number_base_convert", {"value": "FF", "from_base": 16, "to_base": 2})
    assert r["result"] == "11111111" and r["decimal"] == "255" and r["verified"]
    r = run("kinematics_calc", {"initial_velocity": 10, "acceleration": 2, "time_s": 5})
    close(r["final_velocity"], 20); close(r["displacement"], 75); assert r["verified"]
    r = run("wave_calc", {"frequency_hz": 440, "speed_m_s": 343})
    close(r["wavelength_m"], 343 / 440); close(r["period_s"], 1 / 440)
    r = run("dilution_calc", {"c1": 10, "v1": 5, "c2": 2})
    close(r["v2"], 25); assert r["verified"]
    r = run("half_life_calc", {"initial_amount": 80, "half_life": 2, "elapsed": 6})
    close(r["remaining_amount"], 10); close(r["fraction_remaining"], 0.125)
    r = run("break_even_calc", {"fixed_costs": 1000, "price_per_unit": 50,
                                "variable_cost_per_unit": 30})
    close(r["break_even_units_exact"], 50); assert r["break_even_units_whole"] == 50
    r = run("savings_goal_calc", {"target_amount": 1200, "months": 12, "annual_rate_percent": 0})
    close(r["required_monthly_deposit"], 100); assert r["verified"]
    r = run("progressive_tax_calc", {"income": 60000, "brackets": [
        {"up_to": 10000, "rate_percent": 0},
        {"up_to": 50000, "rate_percent": 10},
        {"up_to": None, "rate_percent": 20}]})
    close(r["tax"], 6000); close(r["effective_rate_percent"], 10)
    close(r["marginal_rate_percent"], 20)
    r = run("roi_cagr_calc", {"initial_amount": 1000, "final_amount": 1210, "years": 2})
    close(r["cagr_percent"], 10); close(r["total_return_percent"], 21); assert r["verified"]
    r = run("split_money_exact", {"amount": "100.00", "ratios": [1, 1, 1]})
    assert r["shares"] == ["33.34", "33.33", "33.33"] and r["verified"]
    r = run("electricity_cost_calc", {"watts": 1000, "hours_per_day": 2,
                                      "days": 30, "price_per_kwh": 0.5})
    close(r["energy_kwh"], 60); close(r["cost"], 30)
    r = run("fuel_economy_calc", {"distance_km": 500, "fuel_liters": 40,
                                  "price_per_liter": 1.5})
    close(r["liters_per_100km"], 8); close(r["km_per_liter"], 12.5)
    close(r["cost_per_km"], 0.12); assert r["verified"]
    r = run("arabic_normalize", {"text": "السَّلَامُ عَلَيْكُم"})
    assert r["normalized"] == "السلام عليكم" and r["verified"]
    r = run("arabic_normalize", {"text": "أإآ", "normalize_ya": True})
    assert r["normalized"] == "ااا"
    r = run("edit_distance", {"a": "kitten", "b": "sitting"})
    assert r["distance"] == 3 and r["verified"]
    r = run("palindrome_anagram", {"text_a": "Madam", "text_b": "adamm"})
    assert r["is_palindrome"] and r["is_anagram"]
    r = run("bmr_tdee_info", {"sex": "male", "weight_kg": 70, "height_cm": 175,
                              "age_years": 30, "activity": "sedentary"})
    close(r["bmr_kcal_per_day"], 1648.75); close(r["tdee_kcal_per_day"], 1978.5)
    assert "not medical" in r["note"]
    print("field tool values ok", len(FIELD_TOOLS))


def test_rejections():
    bad = [
        ("fraction_simplify", {"numerator": 1, "denominator": 0}),
        ("fraction_simplify", {"numerator": 1.5, "denominator": 2}),
        ("quadratic_roots", {"a": 0, "b": 1, "c": 1}),
        ("combinatorics", {"n": 5, "r": 6}),
        ("combinatorics", {"n": 501, "r": 1}),
        ("sequence_series", {"kind": "geometric", "first": 1, "difference_or_ratio": 10, "n": 10000}),
        ("sequence_series", {"kind": "fibonacci", "first": 1, "difference_or_ratio": 1, "n": 5}),
        ("triangle_solve", {"a": 1, "b": 2, "c": 10}),
        ("number_base_convert", {"value": "2", "from_base": 2, "to_base": 10}),
        ("number_base_convert", {"value": "10", "from_base": 1, "to_base": 10}),
        ("kinematics_calc", {"initial_velocity": True, "acceleration": 1, "time_s": 1}),
        ("wave_calc", {"frequency_hz": 440}),
        ("wave_calc", {"frequency_hz": 440, "wavelength_m": 1, "speed_m_s": 343}),
        ("dilution_calc", {"c1": 1, "v1": 1}),
        ("half_life_calc", {"initial_amount": 1, "half_life": 0, "elapsed": 1}),
        ("break_even_calc", {"fixed_costs": 1, "price_per_unit": 10, "variable_cost_per_unit": 10}),
        ("savings_goal_calc", {"target_amount": 100, "months": 0, "annual_rate_percent": 5}),
        ("progressive_tax_calc", {"income": 100, "brackets": [{"up_to": 50, "rate_percent": 10}]}),
        ("progressive_tax_calc", {"income": 100, "brackets": [
            {"up_to": 50, "rate_percent": 10}, {"up_to": 40, "rate_percent": 10},
            {"up_to": None, "rate_percent": 10}]}),
        ("roi_cagr_calc", {"initial_amount": 0, "final_amount": 1, "years": 1}),
        ("split_money_exact", {"amount": "10.001", "ratios": [1, 1]}),
        ("split_money_exact", {"amount": 10, "ratios": [1, 0]}),
        ("electricity_cost_calc", {"watts": 100, "hours_per_day": 25, "days": 1, "price_per_kwh": 1}),
        ("fuel_economy_calc", {"distance_km": 0, "fuel_liters": 1}),
        ("arabic_normalize", {"text": "x" * 20001}),
        ("arabic_normalize", {"text": "سلام", "strip_diacritics": "yes"}),
        ("edit_distance", {"a": "x" * 401, "b": "y"}),
        ("palindrome_anagram", {"text_a": "!!!"}),
        ("bmr_tdee_info", {"sex": "male", "weight_kg": 70, "height_cm": 175, "age_years": 10}),
        ("bmr_tdee_info", {"sex": "x", "weight_kg": 70, "height_cm": 175, "age_years": 30}),
    ]
    for name, args in bad:
        try:
            run(name, args)
        except ValueError:
            continue
        raise AssertionError(f"{name} accepted {args}")
    print("rejections ok", len(bad))


def test_registry_catalog_find_skills():
    # No silent overwrite: batches are disjoint and all land in powertools,
    # which catalog.py iterates verbatim into the searchable tool catalog.
    assert not (set(FIELD_TOOLS) & set(DOMAIN_TOOLS))
    assert not (set(FIELD_TOOLS) & set(DEEP_TOOLS))
    assert set(FIELD_TOOLS) <= set(powertools.TOOLS)
    assert len(powertools.TOOLS) >= 17 + len(DOMAIN_TOOLS) + len(DEEP_TOOLS) + len(FIELD_TOOLS)  # later batches add more
    # Skills: in curated catalog exactly once, auto-linked per user.
    names = [c["name"] for c in CATALOG]
    assert len(names) == len(set(names))
    for n in NEW_SKILLS:
        assert names.count(n) == 1, n
    local = {s["name"]: s for s in skills.list_skills(USER)["local"]}
    for n in NEW_SKILLS:
        assert n in local and local[n]["enabled"], n
    by = {c["name"]: c for c in DOMAIN_CATALOG}
    assert "never present a guess as a proof" in by["mathematics-mastery"]["instructions"].lower()
    assert "never diagnose or prescribe" in by["public-health-information"]["instructions"].lower()
    assert "never give drug doses" in by["veterinary-information"]["instructions"].lower()
    assert "not flight instruction" in by["aviation-basics"]["description"]
    assert "never invent quotes" in by["journalism-media-literacy"]["instructions"].lower()
    assert all(by[n]["license"] == "Sable original" for n in NEW_SKILLS)
    cases = [
        ("اشرح رياضيات الجبر والتفاضل والتكامل والبرهان", "mathematics-mastery"),
        ("احتمالات وتوزيع وتباين وانحراف عينة", "statistics-probability"),
        ("لسانيات صوتيات فونيم ودلالة", "linguistics-phonetics"),
        ("قيود دفتر أستاذ وتسوية محاسبية", "accounting-bookkeeping"),
        ("سبائك وبوليمر وسيراميك وتآكل المواد", "materials-science"),
        ("وباء ولقاح ووقاية وصحة عامة", "public-health-information"),
        ("تغذية سعرات بروتين وفيتامينات", "nutrition-information"),
        ("بيطرة حيوانات أليفة قطط وكلاب", "veterinary-information"),
        ("محيطات أمواج مد وجزر وسواحل", "oceanography-marine"),
        ("طيران إقلاع وهبوط طائرة", "aviation-basics"),
        ("فرامل وقير وصيانة سيارة", "automotive-mechanics"),
        ("مقاولات كميات خرسانة وتسعير بناء", "construction-estimating"),
        ("صحافة خبر تحقق وإعلام", "journalism-media-literacy"),
    ]
    for request, expected in cases:
        r = skills.find_skills(USER, {"request": request})
        applied = [a["name"] for a in r["applied"]]
        assert expected in applied, (request, applied, r["candidates"][:3])
        assert len(applied) <= 3
    print("registry", len(powertools.TOOLS), "tools; catalog", len(CATALOG),
          "skills; find-skills picks ok", len(cases))


def test_speed():
    start = time.perf_counter()
    for _ in range(1000):
        run("triangle_solve", {"a": 3, "b": 4, "c": 5})
        run("arabic_normalize", {"text": "السَّلَامُ عَلَيْكُم ورحمة الله"})
    ms = (time.perf_counter() - start) * 1000 / 2000
    assert ms < 5, ms
    print(f"speed {ms:.3f} ms/call")


if __name__ == "__main__":
    test_values(); test_rejections(); test_registry_catalog_find_skills(); test_speed()
    print("FIELD BATCH TESTS PASS")
