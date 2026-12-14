"""Domain calculators: exact values, edge rejection, registry wiring, speed."""
import os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from modules import powertools  # noqa: E402
from modules.domain_tools import DOMAIN_TOOLS  # noqa: E402

def close(a, b, tol=1e-9):
    assert abs(a - b) <= tol * max(1, abs(b)), (a, b)

def test_values():
    r = DOMAIN_TOOLS["loan_calc"][1]({"principal": 12000, "annual_rate_percent": 0, "months": 12})
    close(r["monthly_payment"], 1000); close(r["total_interest"], 0)
    r = DOMAIN_TOOLS["compound_interest"][1]({"principal": 1000, "annual_rate_percent": 10, "years": 1, "compounds_per_year": 1})
    close(r["amount"], 1100)
    r = DOMAIN_TOOLS["bmi_info"][1]({"weight_kg": 70, "height_m": 1.75})
    close(r["bmi"], 22.857142857142858); assert "not a diagnosis" in r["note"]
    r = DOMAIN_TOOLS["gpa_calc"][1]({"courses": [{"points": 4, "credits": 3}, {"points": 3, "credits": 1}]})
    close(r["gpa"], 3.75)
    r = DOMAIN_TOOLS["ohm_power"][1]({"voltage": 12, "resistance": 4})
    close(r["current_a"], 3); close(r["power_w"], 36)
    r = DOMAIN_TOOLS["ideal_gas"][1]({"pressure_kpa": 101.325, "volume_l": 22.414, "temp_k": 273.15})
    close(r["moles"], 1.0, 1e-3)
    r = DOMAIN_TOOLS["ph_calc"][1]({"h_mol_per_l": 0.001}); close(r["ph"], 3)
    r = DOMAIN_TOOLS["geo_distance"][1]({"lat1": 33.3152, "lon1": 44.3661, "lat2": 33.3152, "lon2": 44.3661})
    close(r["distance_km"], 0)
    assert DOMAIN_TOOLS["roman_numerals"][1]({"number": 2026})["roman"] == "MMXXVI"
    assert DOMAIN_TOOLS["roman_numerals"][1]({"roman": "MMXXVI"})["number"] == 2026
    print("domain tool values ok", len(DOMAIN_TOOLS))

def test_rejections():
    bad = [
        ("loan_calc", {"principal": -1, "annual_rate_percent": 5, "months": 12}),
        ("bmi_info", {"weight_kg": 70, "height_m": 0}),
        ("gpa_calc", {"courses": []}),
        ("ohm_power", {"voltage": 12}),
        ("ideal_gas", {"pressure_kpa": 1, "volume_l": 1}),
        ("ph_calc", {}),
        ("geo_distance", {"lat1": 999, "lon1": 0, "lat2": 0, "lon2": 0}),
        ("roman_numerals", {"number": 4000}),
        ("compound_interest", {"principal": "nan", "annual_rate_percent": 5, "years": 1}),
    ]
    for name, args in bad:
        try:
            DOMAIN_TOOLS[name][1](args)
        except ValueError:
            continue
        raise AssertionError(f"{name} accepted {args}")
    print("rejections ok", len(bad))

def test_registry_and_speed():
    assert set(DOMAIN_TOOLS) <= set(powertools.TOOLS)
    assert len(powertools.TOOLS) >= 29
    start = time.perf_counter()
    for _ in range(1000):
        DOMAIN_TOOLS["loan_calc"][1]({"principal": 50000, "annual_rate_percent": 6, "months": 240})
    ms = (time.perf_counter() - start) * 1000 / 1000
    assert ms < 5, ms
    print(f"registry {len(powertools.TOOLS)} tools, loan_calc {ms:.3f} ms/call")

if __name__ == "__main__":
    test_values(); test_rejections(); test_registry_and_speed()
    print("DOMAIN TOOLS TESTS PASS")
