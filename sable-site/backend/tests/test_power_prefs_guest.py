"""Power tools + per-user prefs + strict email + guest limits."""
import os, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from modules import db, security, auth, powertools, prefs

def setup():
    d = Path(tempfile.mkdtemp())
    security.init_secret(d); db.init(d)

def test_strict_email():
    for good in ("you@example.com", "a.b+tag@sub.domain.co", "x@y.io"):
        assert auth.valid_email(good), good
    for bad in ("plain", "a@b", "a..b@c.com", ".a@c.com", "a@c..com",
                "a@-c.com", "a@c.c", "a b@c.com", "a@@c.com", "", None):
        assert not auth.valid_email(bad), bad

def test_guest_isolated():
    g = auth.guest("127.0.0.1")
    assert g["guest"] and g["user_id"].startswith("g_")
    assert auth.authenticate(g["token"]) == g["user_id"]
    assert auth.me(g["user_id"])["guest"] is True
    try:
        prefs.save(g["user_id"], {"approved": True, "prefs": {"api_mode": "unlimited"}})
        assert False, "guest must not customize"
    except PermissionError as e:
        assert "guest_limited" in str(e)

def test_powertools_all_run():
    cases = {
        "text_stats": {"text": "hello sable hello"}, "diff": {"old": "a\nb", "new": "a\nc"},
        "json": {"text": '{"x":1}'}, "regex_test": {"pattern": r"\d+", "text": "a12b3"},
        "hash": {"text": "sable"}, "uuid": {"count": 3},
        "date_calc": {"date": "2026-12-14T00:00:00", "add_days": 1},
        "unit_convert": {"value": 1, "from": "km", "to": "m"},
        "csv_stats": {"text": "n\n1\n2\n3"}, "url_parse": {"url": "https://x.com/a?b=1"},
        "color": {"value": "#ff8800"}, "base64": {"text": "sable"},
        "cron_explain": {"expression": "0 9 * * 1"}, "semver_compare": {"a": "1.2.0", "b": "1.1.9"},
        "similarity": {"a": "sable", "b": "sable"}, "token_estimate": {"text": "hello world"},
        "markdown_table": {"rows": [["a", "b"], [1, 2]]},
        "loan_calc": {"principal": 12000, "annual_rate_percent": 6, "months": 12},
        "compound_interest": {"principal": 1000, "annual_rate_percent": 10, "years": 2},
        "bmi_info": {"weight_kg": 70, "height_m": 1.75},
        "gpa_calc": {"courses": [{"points": 4, "credits": 3}]},
        "recipe_scale": {"ingredients": [{"name": "flour", "amount": 500, "unit": "g"}], "factor": 2},
        "pace_calc": {"distance_km": 10, "minutes": 50},
        "ohm_power": {"voltage": 12, "resistance": 4},
        "ideal_gas": {"pressure_kpa": 101.325, "volume_l": 22.414, "temp_k": 273.15},
        "ph_calc": {"h_mol_per_l": 0.001}, "molarity_calc": {"moles": 2, "liters": 1},
        "geo_distance": {"lat1": 33.3, "lon1": 44.4, "lat2": 30.5, "lon2": 47.8},
        "roman_numerals": {"number": 2026},
        # deep tools (added after this test was written; values mirror
        # tests/test_deep_tools.py, which checks exact results)
        "stats_regression": {"x": [1, 2, 3, 4], "y": [3, 5, 7, 9]},
        "molar_mass": {"formula": "Ca(OH)2"},
        "npv_irr": {"cashflows": [-1000, 600, 600], "discount_rate_percent": 10},
        "projectile": {"speed_mps": 20, "angle_deg": 45},
        "contrast_wcag": {"foreground": "#000000", "background": "#ffffff"},
        "timezone_convert": {"datetime": "2026-12-14T16:00:00",
                             "from_tz": "Asia/Baghdad", "to_tz": "UTC"},
        "geo_bearing": {"lat1": 33.3152, "lon1": 44.3661,
                        "lat2": 30.5085, "lon2": 47.7804},
        "password_entropy": {"password": "correct horse battery staple 9!"},
        "readability": {"text": "العراق بلد عظيم. بغداد عاصمته وتاريخها طويل."},
        # field tools (values mirror tests/test_field_batch.py)
        "fraction_simplify": {"numerator": 84, "denominator": -126},
        "quadratic_roots": {"a": 1, "b": -5, "c": 6},
        "combinatorics": {"n": 10, "r": 3},
        "sequence_series": {"kind": "arithmetic", "first": 1,
                            "difference_or_ratio": 2, "n": 100},
        "triangle_solve": {"a": 3, "b": 4, "c": 5},
        "number_base_convert": {"value": "FF", "from_base": 16, "to_base": 2},
        "kinematics_calc": {"initial_velocity": 10, "acceleration": 2, "time_s": 5},
        "wave_calc": {"frequency_hz": 440, "speed_m_s": 343},
        "dilution_calc": {"c1": 10, "v1": 5, "c2": 2},
        "half_life_calc": {"initial_amount": 80, "half_life": 2, "elapsed": 6},
        "break_even_calc": {"fixed_costs": 1000, "price_per_unit": 50,
                            "variable_cost_per_unit": 30},
        "savings_goal_calc": {"target_amount": 1200, "months": 12,
                              "annual_rate_percent": 0},
        "progressive_tax_calc": {"income": 60000, "brackets": [
            {"up_to": 10000, "rate_percent": 0},
            {"up_to": 50000, "rate_percent": 10},
            {"up_to": None, "rate_percent": 20}]},
        "roi_cagr_calc": {"initial_amount": 1000, "final_amount": 1210, "years": 2},
        "split_money_exact": {"amount": "100.00", "ratios": [1, 1, 1]},
        "electricity_cost_calc": {"watts": 1000, "hours_per_day": 2,
                                  "days": 30, "price_per_kwh": 0.5},
        "fuel_economy_calc": {"distance_km": 500, "fuel_liters": 40,
                              "price_per_liter": 1.5},
        "arabic_normalize": {"text": "السَّلَامُ عَلَيْكُم"},
        "edit_distance": {"a": "kitten", "b": "sitting"},
        "palindrome_anagram": {"text_a": "Madam", "text_b": "adamm"},
        "bmr_tdee_info": {"sex": "male", "weight_kg": 70, "height_cm": 175,
                          "age_years": 30, "activity": "sedentary"},
    }
    assert set(cases) == set(powertools.TOOLS), (
        "every tool tested; missing="
        f"{sorted(set(powertools.TOOLS) - set(cases))} "
        f"extra={sorted(set(cases) - set(powertools.TOOLS))}")
    for name, args in cases.items():
        out = powertools.run("u_test", {"name": name, "args": args})
        assert out["tool"] == name and out["result"], name
    assert powertools.run("u_test", {"name": "unit_convert",
        "args": {"value": 100, "from": "C", "to": "F"}})["result"]["result"] == 212
    try:
        powertools.run("u_test", {"name": "hash", "args": {"text": "x" * 200001}})
        assert False
    except ValueError: pass
    try:
        powertools.enable("u_test", {"names": ["hash"]})  # no approval
        assert False
    except PermissionError: pass
    assert powertools.enable("u_test", {"approved": True})["count"] == len(powertools.TOOLS)

def test_prefs_isolated_and_capped():
    a, b = "u_alice", "u_bob"
    prefs.save(a, {"approved": True, "prefs": {"api_mode": "unlimited", "routing": "local_only"}})
    assert prefs.get(a)["api_mode"] == "unlimited"
    assert prefs.get(b)["api_mode"] == "limited"  # isolation
    assert prefs.api_budget(a)["remaining"] is None
    try:
        prefs.save(a, {"approved": True, "prefs": {"approvals": "off"}})
        assert False, "approvals can never be off"
    except ValueError: pass
    try:
        prefs.save(a, {"prefs": {"max_tokens": 512}})  # no approval
        assert False
    except PermissionError: pass

if __name__ == "__main__":
    setup()
    test_strict_email(); test_guest_isolated(); test_powertools_all_run()
    test_prefs_isolated_and_capped()
    print("POWER/PREFS/GUEST TESTS: 4/4 PASS")
