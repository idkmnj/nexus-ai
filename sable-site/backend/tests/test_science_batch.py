"""Science/health/environment batch 2026-12-14: 14 tools + 7 skills.

Exact known values, strict rejections, registry/catalog/find-skills
wiring, approval-gated enabling (nothing auto-allowed), safety wording,
no network/exec/filesystem imports, speed. Health = information only.
"""
import os, sys, tempfile, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from pathlib import Path  # noqa: E402
from modules import db, powertools, security, skills  # noqa: E402
from modules.curated import CATALOG  # noqa: E402
from modules.deep_tools import DEEP_TOOLS  # noqa: E402
from modules.domain_skills import DOMAIN_CATALOG  # noqa: E402
from modules.domain_tools import DOMAIN_TOOLS  # noqa: E402
from modules.field_tools import FIELD_TOOLS  # noqa: E402
from modules.learning_tools import LEARNING_TOOLS  # noqa: E402
from modules.pro_tools import PRO_TOOLS  # noqa: E402
from modules.science_tools import SCIENCE_TOOLS  # noqa: E402

_d = Path(tempfile.mkdtemp(prefix="sable-science-batch-"))
security.init_secret(_d); db.init(_d)
USER = "science-test"

NEW_SKILLS = ["physics-energy-optics", "chemistry-solutions-stoichiometry",
              "genetics-molecular-biology", "medical-informatics-information",
              "climate-energy-accounting", "astronomy-orbital-observing",
              "irrigation-crop-planning"]


def close(a, b, tol=1e-9):
    assert abs(a - b) <= tol * max(1, abs(b)), (a, b)


def run(name, args):
    return SCIENCE_TOOLS[name][1](args)


def test_values():
    r = run("energy_work_calc", {"mass_kg": 2, "velocity_m_s": 3,
                                 "height_m": 10, "force_n": 10,
                                 "distance_m": 5, "angle_deg": 60})
    close(r["kinetic_energy_j"], 9); close(r["potential_energy_j"], 196.133)
    close(r["work_j"], 25); close(r["mechanical_energy_j"], 205.133)
    assert r["verified"]
    r = run("lens_mirror_calc", {"focal_length_m": 0.1,
                                 "object_distance_m": 0.3})
    close(r["image_distance_m"], 0.15); close(r["magnification"], -0.5)
    close(r["optical_power_diopters"], 10)
    assert r["image_kind"] == "real" and r["orientation"] == "inverted"
    assert "not an eye" in r["note"] and r["verified"]

    r = run("stoichiometry_calc", {"reactant_moles": 2, "coeff_reactant": 2,
                                   "coeff_product": 1,
                                   "molar_mass_reactant_g_mol": 2,
                                   "molar_mass_product_g_mol": 18})
    close(r["product_moles"], 1); close(r["reactant_mass_g"], 4)
    close(r["product_mass_g"], 18); assert r["verified"]
    assert "not a preparation procedure" in r["note"]
    r = run("solution_concentration_calc",
            {"solute_g": 5, "solution_volume_ml": 500,
             "molar_mass_g_mol": 50, "solution_density_g_ml": 1})
    close(r["grams_per_liter"], 10); close(r["percent_weight_per_volume"], 1)
    close(r["milligrams_per_liter"], 10000); close(r["molarity_mol_per_l"], 0.2)
    close(r["percent_weight_per_weight"], 1); assert r["verified"]

    r = run("punnett_square", {"parent1": "Aa", "parent2": "Aa"})
    assert r["genotypes"]["AA"]["percent"] == 25
    assert r["genotypes"]["Aa"] == {"count_of_4": 2, "fraction": "1/2",
                                    "percent": 50.0}
    assert r["phenotypes_complete_dominance"]["dominant_trait_percent"] == 75
    assert "not a personal genetic" in r["note"] and r["verified"]
    r = run("punnett_square", {"parent1": "AA", "parent2": "aa"})
    assert list(r["genotypes"]) == ["Aa"]
    r = run("dna_sequence_stats", {"sequence": "atgc ATGC"})
    assert r["length"] == 8 and r["counts"] == {"A": 2, "C": 2, "G": 2, "T": 2}
    close(r["gc_percent"], 50); assert r["reverse_complement"] == "GCATGCAT"
    assert r["mrna_if_coding_strand"] == "AUGCAUGC" and r["verified"]

    r = run("lab_unit_convert_info", {"analyte": "glucose", "value": 180,
                                      "from_unit": "mg_dl"})
    close(r["converted"], 9.9918); assert r["to_unit"] == "mmol_l"
    assert "not a diagnosis" in r["note"] and r["verified"]
    r = run("lab_unit_convert_info", {"analyte": "hemoglobin", "value": 140,
                                      "from_unit": "g_l"})
    close(r["converted"], 14)
    r = run("epi_rate_calc", {"cases": 50, "population": 10000,
                              "exposed_cases": 20, "exposed_total": 100,
                              "unexposed_cases": 10, "unexposed_total": 100})
    close(r["per_100k"], 500); close(r["percent"], 0.5)
    close(r["relative_risk"], 2); close(r["odds_ratio"], 2.25)
    assert r["relative_risk_95ci"][0] < 2 < r["relative_risk_95ci"][1]
    assert "not a diagnosis" in r["note"] and r["verified"]
    r = run("epi_rate_calc", {"cases": 0, "population": 100,
                              "exposed_cases": 0, "exposed_total": 50,
                              "unexposed_cases": 5, "unexposed_total": 50})
    assert r["relative_risk"] is None and "zero cell" in r["ci_note"]

    r = run("carbon_footprint_calc", {"items": [
        {"name": "electricity", "amount": 100, "unit": "kWh",
         "factor_kg_co2e_per_unit": 0.5},
        {"name": "fuel", "amount": 10, "unit": "L",
         "factor_kg_co2e_per_unit": 2}]})
    close(r["total_kg_co2e"], 70); close(r["total_tonnes_co2e"], 0.07)
    close(r["items"][0]["share_percent"], 50 * 100 / 70); assert r["verified"]
    r = run("solar_yield_calc", {"capacity_kw": 5,
                                 "peak_sun_hours_per_day": 5, "days": 30,
                                 "performance_ratio": 0.8,
                                 "emission_factor_kg_per_kwh": 0.5})
    close(r["energy_kwh"], 600); close(r["average_kwh_per_day"], 20)
    close(r["avoided_kg_co2e_if_factor_applies"], 300); assert r["verified"]

    r = run("kepler_orbit_calc", {"semi_major_axis_au": 1})
    close(r["period_years"], 1); close(r["circular_orbit_speed_km_s_approx"],
                                       29.7847)
    assert r["verified"]
    r = run("kepler_orbit_calc", {"period_years": 8})
    close(r["semi_major_axis_au"], 4)
    r = run("magnitude_distance_calc", {"apparent_magnitude": 10,
                                        "absolute_magnitude": 0})
    close(r["distance_parsecs"], 1000); close(r["distance_light_years"], 3261.56)
    assert r["verified"]
    r = run("magnitude_distance_calc", {"distance_parsecs": 10,
                                        "absolute_magnitude": 5})
    close(r["apparent_magnitude"], 5)

    r = run("irrigation_water_calc", {"area": 1, "area_unit": "dunum",
                                      "water_depth_mm": 10,
                                      "efficiency_percent": 80,
                                      "duration_hours": 5})
    close(r["area_m2"], 2500); close(r["net_liters"], 25000)
    close(r["gross_liters_at_efficiency"], 31250)
    close(r["required_flow_liters_per_hour"], 6250); assert r["verified"]
    r = run("fertilizer_npk_calc", {"area": 4, "area_unit": "dunum",
                                    "target_n_kg_per_ha": 100,
                                    "n_grade_percent": 46})
    close(r["area_hectares"], 1)
    close(r["nutrients"]["n"]["product_kg"], 100 * 100 / 46)
    assert "not a recommendation" in r["note"] and r["verified"]
    print("science tool values ok", len(SCIENCE_TOOLS))


def test_rejections():
    bad = [
        ("energy_work_calc", {"mass_kg": 1}),
        ("energy_work_calc", {"mass_kg": True, "velocity_m_s": 1}),
        ("energy_work_calc", {"mass_kg": "nan", "velocity_m_s": 1}),
        ("lens_mirror_calc", {"focal_length_m": 0.1}),
        ("lens_mirror_calc", {"focal_length_m": 0, "object_distance_m": 1}),
        ("lens_mirror_calc", {"focal_length_m": 0.1, "object_distance_m": 0.1,
                              "image_distance_m": 1}),
        ("stoichiometry_calc", {"reactant_moles": 1, "coeff_reactant": 0,
                                "coeff_product": 1}),
        ("solution_concentration_calc", {"solute_g": 1,
                                         "solution_volume_ml": 0}),
        ("punnett_square", {"parent1": "Aa", "parent2": "Bb"}),
        ("punnett_square", {"parent1": "Ab", "parent2": "Aa"}),
        ("punnett_square", {"parent1": "A", "parent2": "Aa"}),
        ("dna_sequence_stats", {"sequence": "ATGN"}),
        ("dna_sequence_stats", {"sequence": "A" * 10001}),
        ("dna_sequence_stats", {"sequence": ""}),
        ("lab_unit_convert_info", {"analyte": "glucose", "value": 1,
                                   "from_unit": "g_l"}),
        ("lab_unit_convert_info", {"analyte": "unknown", "value": 1,
                                   "from_unit": "mg_dl"}),
        ("lab_unit_convert_info", {"analyte": "glucose", "value": -1,
                                   "from_unit": "mg_dl"}),
        ("epi_rate_calc", {"cases": 11, "population": 10}),
        ("epi_rate_calc", {"cases": 1, "population": 10,
                           "exposed_cases": 5, "exposed_total": 4,
                           "unexposed_cases": 1, "unexposed_total": 10}),
        ("carbon_footprint_calc", {"items": []}),
        ("carbon_footprint_calc", {"items": [
            {"amount": 1, "factor_kg_co2e_per_unit": 1}] * 101}),
        ("carbon_footprint_calc", {"items": [
            {"amount": -1, "factor_kg_co2e_per_unit": 1}]}),
        ("solar_yield_calc", {"capacity_kw": 5,
                              "peak_sun_hours_per_day": 25, "days": 1}),
        ("solar_yield_calc", {"capacity_kw": 5,
                              "peak_sun_hours_per_day": 5, "days": 0}),
        ("kepler_orbit_calc", {"semi_major_axis_au": 1, "period_years": 1}),
        ("kepler_orbit_calc", {}),
        ("magnitude_distance_calc", {"apparent_magnitude": 1}),
        ("magnitude_distance_calc", {"distance_parsecs": 0,
                                     "absolute_magnitude": 1}),
        ("irrigation_water_calc", {"area": 1, "area_unit": "acre",
                                   "water_depth_mm": 10}),
        ("irrigation_water_calc", {"area": 1, "water_depth_mm": 10,
                                   "efficiency_percent": 0}),
        ("fertilizer_npk_calc", {"area": 1, "target_n_kg_per_ha": 100}),
        ("fertilizer_npk_calc", {"area": 1}),
        ("fertilizer_npk_calc", {"area": 1, "target_n_kg_per_ha": 100,
                                 "n_grade_percent": 101}),
    ]
    for name, args in bad:
        try:
            run(name, args)
        except ValueError:
            continue
        raise AssertionError(f"{name} accepted {args}")
    print("rejections ok", len(bad))


def test_registry_catalog_find_skills():
    for other in (DOMAIN_TOOLS, DEEP_TOOLS, FIELD_TOOLS,
                  LEARNING_TOOLS, PRO_TOOLS):
        assert not (set(SCIENCE_TOOLS) & set(other)), set(other)
    assert set(SCIENCE_TOOLS) <= set(powertools.TOOLS)
    assert len(SCIENCE_TOOLS) == 14
    # Wired through the real runner; enabling stays approval-gated.
    r = powertools.run(USER, {"name": "kepler_orbit_calc",
                              "args": {"semi_major_axis_au": 1}})
    close(r["result"]["period_years"], 1)
    try:
        powertools.enable(USER, {"names": ["kepler_orbit_calc"]})
        raise AssertionError("enable without approval was allowed")
    except PermissionError:
        pass
    assert powertools.enable(
        USER, {"names": ["kepler_orbit_calc"], "approved": True}
    )["enabled"] == ["kepler_orbit_calc"]
    cat = {t["name"] for t in powertools.catalog(USER)["tools"]}
    assert set(SCIENCE_TOOLS) <= cat

    names = [c["name"] for c in CATALOG]
    assert len(names) == len(set(names))
    for n in NEW_SKILLS:
        assert names.count(n) == 1, n
    local = {s["name"]: s for s in skills.list_skills(USER)["local"]}
    for n in NEW_SKILLS:
        assert n in local and local[n]["enabled"], n
    by = {c["name"]: c for c in DOMAIN_CATALOG}
    assert "never present a lens calculation as an eye" in \
        by["physics-energy-optics"]["instructions"]
    assert "never give preparation procedures for hazardous" in \
        by["chemistry-solutions-stoichiometry"]["instructions"]
    assert "never turn a teaching model into a personal genetic" in \
        by["genetics-molecular-biology"]["instructions"]
    assert "Never diagnose, prescribe, or give a dose" in \
        by["medical-informatics-information"]["instructions"]
    assert "Never invent emission factors" in \
        by["climate-energy-accounting"]["instructions"]
    assert "Never recommend fertilizer rates" in \
        by["irrigation-crop-planning"]["instructions"]
    assert all(by[n]["license"] == "Sable original" for n in NEW_SKILLS)
    cases = [
        ("احسب طاقة حركية وطاقة وضع وعدسة ومرآة وبصريات",
         "physics-energy-optics"),
        ("ستويكيومتري وتركيز محلول ونسبة مولية", "chemistry-solutions-stoichiometry"),
        ("مربع بانيت ونمط وراثي وأليل وجينات", "genetics-molecular-biology"),
        ("وحدات مختبر وانتشار مرض وخطر نسبي ومعلوماتية طبية وتحاليل",
         "medical-informatics-information"),
        ("بصمة كربونية وانبعاثات وإنتاج ألواح شمسية", "climate-energy-accounting"),
        ("كبلر ومدار كوكب وقدر ظاهري وفرسخ فلكي", "astronomy-orbital-observing"),
        ("حجم ري وسماد npk وتنقيط ودونم وتسميد", "irrigation-crop-planning"),
    ]
    for request, expected in cases:
        r = skills.find_skills(USER, {"request": request})
        applied = [a["name"] for a in r["applied"]]
        assert expected in applied, (request, applied, r["candidates"][:3])
        assert len(applied) <= 3
    print("registry", len(powertools.TOOLS), "tools; catalog", len(CATALOG),
          "skills; find-skills picks ok", len(cases))


def test_no_dangerous_surface_and_speed():
    src = Path(__file__).with_name("..").joinpath(
        "modules/science_tools.py").resolve().read_text(encoding="utf-8")
    for banned in ("import os", "import sys", "subprocess", "socket",
                   "urllib", "requests", "eval(", "exec(", "open(",
                   "__import__"):
        assert banned not in src, banned
    start = time.perf_counter()
    for _ in range(1000):
        run("kepler_orbit_calc", {"semi_major_axis_au": 1.52})
        run("dna_sequence_stats", {"sequence": "ATGC" * 25})
    ms = (time.perf_counter() - start) * 1000 / 2000
    assert ms < 5, ms
    print(f"no dangerous surface; speed {ms:.3f} ms/call")


if __name__ == "__main__":
    test_values(); test_rejections(); test_registry_catalog_find_skills()
    test_no_dangerous_surface_and_speed()
    print("SCIENCE BATCH TESTS PASS")
