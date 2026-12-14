"""Creative batch 2026-12-14: 24 deterministic tools + 8 original skills.

Design/video/writing/games/sport/cooking/music/architecture. Exact known
values, strict rejections, disjoint registry, catalog/find-skills wiring,
per-user auto-link, cap 3, source scan, speed. No network, no keys, and
no approval is granted by these tests (enable without approved must fail).
"""
import math
import os
import sys
import tempfile
import time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from pathlib import Path  # noqa: E402
from modules import db, powertools, security, skills  # noqa: E402
from modules.creative_tools import (  # noqa: E402
    CREATIVE_CATALOG, CREATIVE_TOOLS, run_creative_tool)
from modules.curated import CATALOG  # noqa: E402
from modules.deep_tools import DEEP_TOOLS  # noqa: E402
from modules.domain_tools import DOMAIN_TOOLS  # noqa: E402
from modules.field_tools import FIELD_TOOLS  # noqa: E402
from modules.learning_tools import LEARNING_TOOLS  # noqa: E402
from modules.pro_tools import PRO_TOOLS  # noqa: E402

_d = Path(tempfile.mkdtemp(prefix="sable-creative-batch-"))
security.init_secret(_d)
db.init(_d)
USER = "creative-test"

NEW_SKILLS = ["design-systems-craft", "video-postproduction",
              "narrative-structure-craft", "game-balance-systems",
              "strength-conditioning-info", "baking-science-craft",
              "music-composition-lab", "architectural-planning-craft"]


def close(a, b, tol=1e-9):
    assert abs(a - b) <= tol * max(1, abs(b)), (a, b)


def run(name, args):
    return run_creative_tool(name, args)


def test_design_values():
    r = run("type_scale_calc", {"base_px": 16, "ratio": 1.25,
                                "steps_up": 2, "steps_down": 1})
    assert [s["px"] for s in r["scale"]] == [12.8, 16.0, 20.0, 25.0]
    assert r["css_variables"]["--step-2"] == "1.5625rem" and r["verified"]
    r = run("color_harmony_calc", {"hex": "#FF0000", "harmony": "triadic"})
    assert [c["hex"] for c in r["colors"]] == ["#FF0000", "#00FF00", "#0000FF"]
    r = run("color_harmony_calc", {"hex": "#336699"})
    assert r["colors"][1]["offset_deg"] == 180 and r["verified"]
    r = run("print_resolution_calc", {"width_px": 3000, "height_px": 2000,
                                      "dpi": 300, "bleed_mm": 3})
    close(r["print_width_in"], 10)
    close(r["print_width_cm"], 25.4)
    close(r["bleed_px_per_side"], 3 / 25.4 * 300)
    assert r["quality_band"].startswith("print-sharp") and r["verified"]


def test_video_values():
    r = run("shot_timing_plan", {"shots": [{"name": "a", "seconds": 4},
                                           {"name": "b", "seconds": 6}],
                                 "transition_overlap_seconds": 1})
    assert r["total_seconds"] == 9.0 and r["shots"][1]["start_seconds"] == 3.0
    assert r["total_mm_ss"] == "00:09" and r["verified"]
    r = run("subtitle_reading_speed",
            {"cues": [{"text": "x" * 40, "seconds": 1},
                      {"text": "hi", "seconds": 2}]})
    assert r["cues"][0]["cps"] == 40.0 and not r["cues"][0]["ok"]
    assert r["cues"][0]["min_seconds_at_max_cps"] == 2.0
    assert not r["all_ok"] and r["verified"]
    r = run("slow_motion_calc", {"source_fps": 120, "timeline_fps": 30,
                                 "source_seconds": 2, "speed_percent": 25})
    assert r["timeline_seconds"] == 8.0 and r["source_frames"] == 240.0
    assert r["smooth_slow_motion_max_percent"] == 25.0 and r["verified"]


def test_writing_values():
    r = run("dialogue_balance_calc",
            {"text": "قال: «مرحبا بك» ثم مشى. \"hello there\" she said."})
    assert r["dialogue_spans"] == 2 and r["dialogue_words"] == 4
    close(r["dialogue_word_percent"], 400 / 9)
    assert r["verified"]
    r = run("story_structure_beats", {"total": 200, "unit": "pages"})
    beats = {b["beat"]: b["position"] for b in r["beats"]}
    assert beats["inciting_incident"] == 24.0 and beats["midpoint"] == 100.0
    assert [a["length"] for a in r["acts"]] == [50.0, 100.0, 50.0]
    r = run("rhyme_scheme_detect",
            {"lines": ["the cat sat", "a dog ran", "wearing a hat",
                       "as fast as he can", "في النور", "قلب السرور"]})
    assert r["scheme"] == "ABABCC" and r["verified"]


def test_game_values():
    r = run("loot_table_expected_value",
            {"items": [{"name": "common", "weight": 90, "value": 10},
                       {"name": "rare", "weight": 10, "value": 100}]})
    assert r["expected_value"] == 19.0 and r["variance"] == 729.0
    assert r["standard_deviation"] == 27.0 and r["verified"]
    r = run("elo_rating_calc", {"rating_a": 1600, "rating_b": 1600,
                                "score_a": 1})
    assert r["expected_score_a"] == 0.5
    assert (r["new_rating_a"], r["new_rating_b"]) == (1616.0, 1584.0)
    r = run("elo_rating_calc", {"rating_a": 2000, "rating_b": 1600,
                                "score_a": 0.5, "k_factor": 20})
    close(r["expected_score_a"], 1 / (1 + 10 ** -1))
    r = run("damage_falloff_calc",
            {"base_damage": 100, "falloff_start": 10, "falloff_end": 30,
             "min_multiplier": 0.5, "distances": [0, 20, 50]})
    assert [s["damage"] for s in r["samples"]] == [100.0, 75.0, 50.0]
    assert r["verified"]


def test_sport_values():
    r = run("one_rep_max_estimate", {"weight_kg": 100, "reps": 5})
    close(r["epley_1rm_kg"], 350 / 3)
    close(r["brzycki_1rm_kg"], 112.5)
    close(r["estimated_1rm_kg"], (350 / 3 + 112.5) / 2)
    assert "not a training prescription" in r["note"]
    r = run("heart_rate_zones_info", {"age": 30, "resting_hr": 60})
    assert r["max_hr"] == 190.0 and r["method"].startswith("Karvonen")
    assert r["zones"][0]["bpm_range"] == [125.0, 138.0]
    assert r["zones"][-1]["bpm_range"][1] == 190.0
    assert "not medical advice" in r["note"]
    r = run("training_load_calc",
            {"sessions": [{"minutes": 60, "rpe": 7},
                          {"minutes": 30, "rpe": 5}],
             "chronic_weekly_load": 500})
    assert r["total_load_au"] == 570.0
    close(r["acute_chronic_ratio"], 1.14)


def test_cooking_values():
    r = run("bakers_percentage_calc",
            {"ingredients": [{"name": "flour", "grams": 500,
                              "is_flour": True},
                             {"name": "water", "grams": 350},
                             {"name": "salt", "grams": 10}],
             "target_flour_g": 1000})
    assert r["hydration_percent_if_water_named"] == 70.0
    assert [i["scaled_grams"] for i in r["ingredients"]] == [1000.0, 700.0,
                                                             20.0]
    assert r["verified"]
    r = run("cooking_temperature_convert", {"celsius": 180})
    assert r["fahrenheit"] == 356.0 and r["fan_celsius"] == 160.0
    assert r["nearest_gas_mark"] == "4"
    r = run("cooking_temperature_convert", {"fahrenheit": 350})
    close(r["celsius"], (350 - 32) * 5 / 9)
    r = run("ingredient_substitution_ratio",
            {"substitution": "butter_to_oil", "amount": 200})
    assert r["ratio"] == "3/4" and r["substitute_amount"] == 150.0


def test_music_values():
    r = run("note_frequency_calc", {"note": "A4", "measured_hz": 445})
    assert r["midi"] == 69 and r["frequency_hz"] == 440.0
    close(r["cents_deviation"], 1200 * math.log2(445 / 440))
    r = run("note_frequency_calc", {"midi": 60})
    assert r["note"] == "C4"
    close(r["frequency_hz"], 440 * 2 ** (-9 / 12))
    r = run("chord_builder_calc", {"root": "C4", "quality": "major7",
                                   "inversion": 1})
    assert r["notes"] == ["E4", "G4", "B4", "C5"] and r["verified"]
    r = run("chord_builder_calc", {"root": "A3", "quality": "minor"})
    assert r["notes"] == ["A3", "C4", "E4"]
    r = run("tempo_delay_calc", {"bpm": 120, "beats_per_bar": 4, "bars": 8})
    assert r["beat_seconds"] == 0.5 and r["total_seconds"] == 16.0
    assert r["delay_ms"]["dotted_eighth"] == 375.0 and r["verified"]


def test_architecture_values():
    r = run("room_area_layout_calc",
            {"rooms": [{"name": "living", "length_m": 5, "width_m": 4},
                       {"name": "bed", "length_m": 4, "width_m": 3}],
             "total_footprint_m2": 40})
    assert r["total_room_area_m2"] == 32.0 and r["non_room_percent"] == 20.0
    assert r["rooms"][0]["share_percent"] == 62.5 and r["verified"]
    r = run("stair_calc", {"floor_height_m": 3.0})
    assert r["risers"] == 17 and r["treads"] == 16
    close(r["riser_m"] * 17, 3.0)
    close(r["total_run_m"], 4.48)
    assert r["blondel_in_common_range"] and "licensed" in r["note"]
    r = run("daylight_window_ratio_calc", {"floor_area_m2": 20,
                                           "window_area_m2": 3})
    assert r["window_to_floor_percent"] == 15.0
    assert r["additional_window_m2"] == 0.0 and r["verified"]


BAD = [
    ("type_scale_calc", {"base_px": 16, "ratio": 1}),
    ("type_scale_calc", {"base_px": True, "ratio": 1.25}),
    ("color_harmony_calc", {"hex": "red"}),
    ("color_harmony_calc", {"hex": "#FF0000", "harmony": "rainbow"}),
    ("print_resolution_calc", {"width_px": 0, "height_px": 10, "dpi": 300}),
    ("shot_timing_plan", {"shots": []}),
    ("shot_timing_plan", {"shots": [{"seconds": 2}, {"seconds": 1}],
                          "transition_overlap_seconds": 1}),
    ("subtitle_reading_speed", {"cues": [{"text": "x", "seconds": 0}]}),
    ("slow_motion_calc", {"source_fps": 0, "timeline_fps": 30,
                          "source_seconds": 1}),
    ("dialogue_balance_calc", {"text": "   "}),
    ("dialogue_balance_calc", {"text": "x" * 50001}),
    ("story_structure_beats", {"total": 0}),
    ("rhyme_scheme_detect", {"lines": ["123 !!!"]}),
    ("loot_table_expected_value", {"items": [{"weight": 0, "value": 5}]}),
    ("elo_rating_calc", {"rating_a": 1600, "rating_b": 1600,
                         "score_a": 0.7}),
    ("damage_falloff_calc", {"base_damage": 10, "falloff_start": 30,
                             "falloff_end": 30, "distances": [1]}),
    ("one_rep_max_estimate", {"weight_kg": 100, "reps": 31}),
    ("heart_rate_zones_info", {"age": 30, "max_hr": 190}),
    ("heart_rate_zones_info", {"max_hr": 120, "resting_hr": 130}),
    ("training_load_calc", {"sessions": [{"minutes": 60, "rpe": 11}]}),
    ("bakers_percentage_calc", {"ingredients": [{"name": "water",
                                                 "grams": 350}]}),
    ("cooking_temperature_convert", {"celsius": 180, "fahrenheit": 356}),
    ("ingredient_substitution_ratio", {"substitution": "magic",
                                       "amount": 1}),
    ("note_frequency_calc", {"note": "H4"}),
    ("note_frequency_calc", {"note": "A4", "midi": 69}),
    ("chord_builder_calc", {"root": "C4", "quality": "spicy"}),
    ("tempo_delay_calc", {"bpm": float("nan")}),
    ("room_area_layout_calc", {"rooms": [{"length_m": 5, "width_m": 4}],
                               "total_footprint_m2": 10}),
    ("stair_calc", {"floor_height_m": 0}),
    ("daylight_window_ratio_calc", {"floor_area_m2": 0,
                                    "window_area_m2": 1}),
    ("type_scale_calc", {"base_px": 16, "ratio": 1.25, "surprise": 1}),
]


def test_rejections():
    for name, args in BAD:
        try:
            run(name, args)
        except ValueError:
            continue
        raise AssertionError(f"{name} accepted bad args {args!r}")
    for name, args in [("nope", {}), ("stair_calc", "x"),
                       (None, {})]:
        try:
            run(name, args)
        except ValueError:
            continue
        raise AssertionError(f"dispatch accepted {name!r} {args!r}")


def test_registry_and_catalog():
    others = set()
    for registry in (DOMAIN_TOOLS, DEEP_TOOLS, FIELD_TOOLS,
                     LEARNING_TOOLS, PRO_TOOLS):
        assert not (set(CREATIVE_TOOLS) & set(registry)), registry
        others |= set(registry)
    assert len(CREATIVE_TOOLS) == 24
    for name in CREATIVE_TOOLS:
        assert powertools.TOOLS[name][1] is CREATIVE_TOOLS[name][1]
    names = [c["name"] for c in CATALOG]
    assert len(names) == len(set(names)), "duplicate skill names in catalog"
    for skill in CREATIVE_CATALOG:
        assert skill["name"] in names
        assert skill["tools"] and set(skill["tools"]) <= set(CREATIVE_TOOLS)
        assert "POST /api/tools/run" in skill["instructions"]
    # Every creative tool is claimed by exactly one new skill.
    claimed = [t for s in CREATIVE_CATALOG for t in s["tools"]]
    assert sorted(claimed) == sorted(CREATIVE_TOOLS)
    assert [s["name"] for s in CREATIVE_CATALOG] == NEW_SKILLS
    print("registry", len(powertools.TOOLS), "tools; catalog",
          len(CATALOG), "skills")


def test_wiring_no_approval_granted():
    # Catalog lists the tools; enabling still needs explicit approval and
    # this test never grants it.
    catalog = powertools.catalog(USER)
    listed = {t["name"] for t in catalog["tools"]}
    assert set(CREATIVE_TOOLS) <= listed
    try:
        powertools.enable(USER, {"names": ["stair_calc"]})
    except PermissionError:
        pass
    else:
        raise AssertionError("enable without approval must fail")
    # Running a pure tool through the live registry works.
    out = powertools.run(USER, {"name": "tempo_delay_calc",
                                "args": {"bpm": 60}})
    assert out["result"]["beat_seconds"] == 1.0
    # Skills auto-link per user (curated seed), enabled, tools attached.
    local = {s["name"]: s for s in skills.list_skills(USER, limit=0)["local"]}
    for name in NEW_SKILLS:
        assert name in local and local[name]["enabled"], name
        assert local[name]["tools"], name


def test_find_skills_arabic_and_english():
    cases = [
        ("أريد مقياس خط وتناسق ألوان ودقة طباعة", "design-systems-craft"),
        ("توقيت لقطات وترجمة مرئية وحركة بطيئة للمونتاج",
         "video-postproduction"),
        ("توازن حوار وبنية قصة وقافية", "narrative-structure-craft"),
        ("loot table elo damage falloff game balance",
         "game-balance-systems"),
        ("أقصى وزن ونبض القلب وحمل تدريبي", "strength-conditioning-info"),
        ("نسبة خباز وحرارة فرن وبدائل مكونات للعجين", "baking-science-craft"),
        ("تردد نغمة وبناء كورد وإيقاع bpm", "music-composition-lab"),
        ("مساحة غرف وحساب درج وإضاءة طبيعية لمخطط بيت",
         "architectural-planning-craft"),
    ]
    for request, expected in cases:
        found = skills.find_skills(USER, {"request": request})
        assert len(found["applied"]) <= 3
        seen = {c["name"] for c in found["candidates"]}
        assert expected in seen, (request, expected, seen)


def test_source_scan_and_speed():
    src = Path(os.path.join(os.path.dirname(__file__), "..", "modules",
                            "creative_tools.py")).read_text(encoding="utf-8")
    for banned in ("import os", "import sys", "socket", "urllib", "requests",
                   "subprocess", "eval(", "exec(", "open(", "__import__",
                   "import random", "time.time", "datetime.now", "date.today",
                   "api_key", "password"):
        assert banned not in src, banned
    start = time.perf_counter()
    for _ in range(200):
        run("loot_table_expected_value",
            {"items": [{"weight": i + 1, "value": i} for i in range(20)]})
        run("color_harmony_calc", {"hex": "#336699", "harmony": "tetradic"})
        run("rhyme_scheme_detect", {"lines": ["the cat sat"] * 20})
    elapsed = time.perf_counter() - start
    assert elapsed < 2.0, elapsed
    print(f"600 creative tool calls in {elapsed:.3f}s")


if __name__ == "__main__":
    test_design_values(); test_video_values(); test_writing_values()
    test_game_values(); test_sport_values(); test_cooking_values()
    test_music_values(); test_architecture_values(); test_rejections()
    test_registry_and_catalog(); test_wiring_no_approval_granted()
    test_find_skills_arabic_and_english(); test_source_scan_and_speed()
    print("CREATIVE BATCH TESTS PASS")
