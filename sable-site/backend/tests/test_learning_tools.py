"""Learning batch 2026-12-14: 22 deterministic tools + 6 skill guides.

Exact known values, strict rejections, disjoint registry (not wired into
powertools/server/catalog by design), guide/tool consistency, source scan
for network/exec/filesystem, speed. No network.
"""
import math
import os
import sys
import time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from modules.learning_tools import (  # noqa: E402
    LEARNING_SKILL_GUIDES, LEARNING_TOOLS, list_learning_tools,
    run_learning_tool)

run = run_learning_tool


def close(a, b, tol=1e-9):
    assert abs(a - b) <= tol * max(1, abs(b)), (a, b)


def test_math_values():
    r = run("linear_system_2x2", {"a1": 2, "b1": 3, "c1": 7,
                                  "a2": 1, "b2": -1, "c2": 1})
    assert (r["kind"], r["x_fraction"], r["y_fraction"]) == ("unique", "2", "1")
    assert r["equations"] == ["2x + 3y = 7", "1x - 1y = 1"] and r["verified"]
    r = run("linear_system_2x2", {"a1": "1/2", "b1": 0, "c1": 1,
                                  "a2": 0, "b2": "1/3", "c2": 1})
    assert (r["x_fraction"], r["y_fraction"]) == ("2", "3")
    for c2, kind in ((5, "no_solution"), (4, "infinite_solutions")):
        r = run("linear_system_2x2", {"a1": 1, "b1": 1, "c1": 2,
                                      "a2": 2, "b2": 2, "c2": c2})
        assert r["kind"] == kind and r["x"] is None
    r = run("linear_system_2x2", {"a1": 0, "b1": 0, "c1": 3,
                                  "a2": 1, "b2": 1, "c2": 1})
    assert r["kind"] == "no_solution"

    r = run("prime_factorization", {"n": 360})
    assert r["factorization"] == "2^3 * 3^2 * 5" and not r["is_prime"]
    assert r["divisor_count"] == 24 and r["divisor_sum"] == "1170"
    assert r["euler_totient"] == "96" and r["verified"]
    r = run("prime_factorization", {"n": 999999999989})  # prime near 10^12
    assert r["is_prime"] and r["divisor_count"] == 2

    r = run("gcd_lcm_list", {"numbers": [12, 18, 30]})
    assert (r["gcd"], r["lcm"], r["pairwise_coprime"]) == ("6", "180", False)
    r = run("gcd_lcm_list", {"numbers": [7, 11, 13]})
    assert (r["gcd"], r["lcm"], r["pairwise_coprime"]) == ("1", "1001", True)
    r = run("gcd_lcm_list", {"numbers": [0, 5]})
    assert (r["gcd"], r["lcm"]) == ("5", "0") and r["verified"]

    r = run("polynomial_tools", {"coefficients": [2, -3, 1], "x": "1/2"})
    assert r["degree"] == 2 and r["value_fraction"] == "0"
    assert r["derivative_coefficients"] == ["4", "-3"]
    assert r["integral_coefficients"] == ["2/3", "-3/2", "1", "0"]
    r = run("polynomial_tools", {"coefficients": [0, 0, 5], "x": 99})
    assert r["degree"] == 0 and r["value_fraction"] == "5"
    r = run("polynomial_tools", {"coefficients": [0], "x": 1})
    assert r["degree"] is None and r["value_fraction"] == "0"

    r = run("coordinate_geometry", {"x1": 0, "y1": 0, "x2": 3, "y2": 4})
    close(r["distance"], 5)
    assert r["midpoint"] == {"x": "3/2", "y": "2"} and r["slope"] == "4/3"
    assert r["line_general_form"] == "4x - 3y = 0" and r["verified"]
    r = run("coordinate_geometry", {"x1": 1, "y1": 2, "x2": 1, "y2": 5})
    assert r["slope"] is None and r["slope_kind"] == "vertical"

    r = run("circle_geometry", {"radius": 7, "angle_deg": 90})
    close(r["circumference"], 14 * math.pi)
    close(r["area"], 49 * math.pi)
    close(r["arc_length"], 3.5 * math.pi)
    close(r["sector_area"], 49 * math.pi / 4)
    r = run("circle_geometry", {"area": 25 * math.pi})
    close(r["radius"], 5); close(r["diameter"], 10)

    r = run("unit_circle_angle", {"angle_deg": 210})
    assert r["place"] == "quadrant_3" and r["reference_angle_deg"] == "30"
    assert r["radians_exact"] == "7/6*pi"
    assert (r["exact_sin"], r["exact_cos"]) == ("-1/2", "-sqrt(3)/2")
    close(r["sin"], -0.5); close(r["tan"], 1 / math.sqrt(3))
    r = run("unit_circle_angle", {"angle_deg": -90})
    assert r["normalized_deg"] == "270" and r["tan"] is None
    assert r["exact_sin"] == "-1" and r["exact_cos"] == "0"


def test_web_app_ui_values():
    r = run("css_color_palette", {"hex": "#336699", "steps": 2})
    assert r["rgb"] == {"r": 51, "g": 102, "b": 153}
    assert r["hsl"] == {"h_deg": 210.0, "s_percent": 50.0, "l_percent": 40.0}
    assert r["tints"] == ["#7799BB", "#BBCCDD"]
    assert r["shades"] == ["#224466", "#112233"] and r["verified"]
    r = run("css_color_palette", {"hex": "#f008"})
    assert r["hex"] == "#FF0000" and abs(r["alpha"] - 0x88 / 255) < 1e-3

    r = run("fluid_clamp_css", {"min_size_px": 16, "max_size_px": 24,
                                "min_viewport_px": 360, "max_viewport_px": 1200})
    assert r["css"] == "clamp(1rem, 0.7857rem + 0.9524vw, 1.5rem)"
    close(r["size_at_min_viewport_px"], 16)
    close(r["size_at_max_viewport_px"], 24)
    assert r["verified"]

    r = run("aspect_ratio_fit", {"width": 1920, "height": 1080,
                                 "box_width": 800, "box_height": 800})
    assert r["ratio"] == "16:9" and r["orientation"] == "landscape"
    close(r["fitted_width"], 800); close(r["fitted_height"], 450)
    close(r["box_fill_percent"], 56.25)
    r = run("aspect_ratio_fit", {"width": 100, "height": 100,
                                 "box_width": 800, "box_height": 400,
                                 "mode": "cover"})
    close(r["fitted_width"], 800); close(r["fitted_height"], 800)

    r = run("grid_layout_calc", {"container_width": 1200, "columns": 4,
                                 "gap_px": 16, "item_count": 10,
                                 "row_height": 200})
    assert r["column_width"] == 288 and r["rows"] == 3
    assert r["last_row_items"] == 2 and r["total_height"] == 632
    assert r["verified"]

    r = run("slug_case_convert", {"text": "My Cool App! café"})
    assert r["slug"] == "my-cool-app-cafe"
    assert r["snake_case"] == "my_cool_app_cafe"
    assert r["camel_case"] == "myCoolAppCafe"
    assert r["pascal_case"] == "MyCoolAppCafe"
    assert r["constant_case"] == "MY_COOL_APP_CAFE"
    r = run("slug_case_convert", {"text": "sableAgent UI"})
    assert r["slug"] == "sable-agent-ui"

    r = run("json_shape_infer", {"text": '{"name":"sable","tags":["a","b"],'
                                         '"age":3,"ok":true,"misc":null}'})
    assert r["top_level_type"] == "object" and r["value_count"] == 8
    keys = r["shape"]["keys"]
    assert keys["tags"]["element_type_counts"] == {"string": 2}
    assert keys["age"]["type"] == "integer"
    assert keys["ok"]["type"] == "boolean" and keys["misc"]["type"] == "null"

    r = run("semver_tools", {"version": "v1.2.3", "compare_to": "1.2.3-rc.1",
                             "bump": "minor"})
    assert r["version"] == "1.2.3" and r["comparison"] == 1
    assert r["relation"] == "newer" and r["bumped"] == "1.3.0"
    # Official semver precedence chain (subset).
    chain = ["1.0.0-alpha", "1.0.0-alpha.1", "1.0.0-alpha.beta",
             "1.0.0-beta", "1.0.0-beta.2", "1.0.0-beta.11", "1.0.0-rc.1",
             "1.0.0"]
    for older, newer in zip(chain, chain[1:]):
        assert run("semver_tools", {"version": older,
                                    "compare_to": newer})["comparison"] == -1
    r = run("semver_tools", {"version": "1.0.0+build.5",
                             "compare_to": "1.0.0+other"})
    assert r["comparison"] == 0 and r["relation"] == "same_precedence"


def test_game_values():
    r = run("dice_distribution", {"dice": 2, "sides": 6, "target": 7})
    assert r["total_outcomes"] == "36" and r["mean"] == "7"
    assert r["variance"] == "35/6"
    assert r["probability_exact_fraction"] == "1/6"
    assert r["probability_at_least_fraction"] == "7/12"
    assert [d["count"] for d in r["distribution"]] == \
        ["1", "2", "3", "4", "5", "6", "5", "4", "3", "2", "1"]
    assert r["verified"]
    r = run("dice_distribution", {"dice": 1, "sides": 20, "target": 20})
    assert r["probability_exact_fraction"] == "1/20"

    r = run("grid_shortest_path", {"grid": ["S..", "##.", "..G"]})
    assert r["reachable"] and r["steps"] == 4 and r["moves"] == "RRDD"
    assert r["path"][0] == {"x": 0, "y": 0}
    assert r["path"][-1] == {"x": 2, "y": 2} and r["verified"]
    r = run("grid_shortest_path", {"grid": ["S#G"]})
    assert not r["reachable"] and r["steps"] is None and r["path"] == []

    r = run("xp_level_curve", {"base_xp": 100, "exponent": 2, "level": 5,
                               "total_xp": 1000})
    assert r["xp_to_advance_from_level"] == 2500
    assert r["cumulative_xp_to_reach_level"] == 3000
    assert r["current_level"] == 3 and r["xp_into_level"] == 500
    assert r["xp_needed_for_next_level"] == 400
    close(r["progress_percent"], 500 / 9)

    r = run("aabb_collision", {"a": {"x": 0, "y": 0, "width": 10, "height": 10},
                               "b": {"x": 8, "y": 2, "width": 10, "height": 10}})
    assert r["colliding"] and r["overlap_area"] == "16"
    assert r["move_b_by"] == {"x": "2", "y": "0"} and r["verified"]
    r = run("aabb_collision", {"a": {"x": 0, "y": 0, "width": 10, "height": 10},
                               "b": {"x": 10, "y": 0, "width": 5, "height": 5}})
    assert not r["colliding"] and r["move_b_by"] == {"x": "0", "y": "0"}
    r = run("aabb_collision", {"a": {"x": 0, "y": 0, "width": 4, "height": 4},
                               "b": {"x": 7, "y": 1, "width": 4, "height": 4}})
    assert not r["colliding"] and r["gap_x"] == "3"


def test_planning_values():
    r = run("spaced_repetition_sm2", {"grades": [5, 5, 5],
                                      "start_date": "2026-01-01"})
    assert [s["interval_days"] for s in r["schedule"]] == [1, 6, 16]
    assert [s["due_date"] for s in r["schedule"]] == \
        ["2026-01-02", "2026-01-08", "2026-01-24"]
    assert r["final_ease"] == 2.8 and r["next_due_date"] == "2026-01-24"
    r = run("spaced_repetition_sm2", {"grades": [5, 5, 2],
                                      "start_date": "2026-01-01"})
    assert r["schedule"][2]["interval_days"] == 1  # lapse resets
    assert r["schedule"][2]["repetitions"] == 0

    r = run("time_block_plan", {"start_time": "23:30", "break_minutes": 10,
                                "available_minutes": 120,
                                "tasks": [{"name": "study", "minutes": 50},
                                          {"name": "code", "minutes": 90}]})
    assert r["blocks"][0]["end"] == "00:20"
    assert r["blocks"][0]["end_day_offset"] == 1
    assert r["blocks"][1]["start"] == "00:30"
    assert r["total_minutes"] == 150 and r["finish_time"] == "02:00"
    assert r["fits"] is False and r["slack_minutes"] == -30

    r = run("decision_matrix", {"options": ["A", "B"], "criteria": [
        {"name": "cost", "weight": 2, "scores": [8, 5]},
        {"name": "speed", "weight": 1, "scores": [6, 9]}]})
    assert r["winner"] == "A" and r["margin"] == "1"
    assert [x["score_fraction"] for x in r["ranking"]] == ["22/3", "19/3"]
    r = run("decision_matrix", {"options": ["A", "B"], "criteria": [
        {"name": "x", "weight": 1, "scores": [5, 5]}]})
    assert r["tie_for_first"] is True

    r = run("goal_pace_plan", {"current_amount": 200, "target_amount": 1000,
                               "today_date": "2026-01-01",
                               "deadline_date": "2026-01-11",
                               "pace_per_day": 50})
    assert r["days_remaining"] == 10 and r["remaining"] == "800"
    assert r["required_per_day_fraction"] == "80"
    assert r["percent_complete"] == 20
    assert r["projected_finish_date"] == "2026-01-17"
    assert r["on_track"] is False and r["verified"]
    r = run("goal_pace_plan", {"start_amount": 90, "current_amount": 85,
                               "target_amount": 75,
                               "today_date": "2026-01-01",
                               "deadline_date": "2026-01-21"})
    assert r["direction"] == "decrease"
    assert r["required_per_day_fraction"] == "1/2"


REJECTIONS = [
    ("linear_system_2x2", {"a1": 1, "b1": 1, "c1": 1, "a2": 1, "b2": 1}),
    ("linear_system_2x2", {"a1": True, "b1": 1, "c1": 1, "a2": 1, "b2": 1, "c2": 1}),
    ("linear_system_2x2", {"a1": 1, "b1": 1, "c1": 1, "a2": 1, "b2": 1, "c2": 1, "zz": 1}),
    ("prime_factorization", {"n": 1}),
    ("prime_factorization", {"n": 10**12 + 1}),
    ("prime_factorization", {"n": 3.5}),
    ("gcd_lcm_list", {"numbers": [0, 0]}),
    ("gcd_lcm_list", {"numbers": [5]}),
    ("gcd_lcm_list", {"numbers": [999999999989, 999999999937, 999999999929, 999999999893]}),
    ("polynomial_tools", {"coefficients": [], "x": 1}),
    ("polynomial_tools", {"coefficients": [1] * 22, "x": 1}),
    ("polynomial_tools", {"coefficients": [1, 2], "x": "1/0"}),
    ("coordinate_geometry", {"x1": 1, "y1": 1, "x2": 1, "y2": 1}),
    ("circle_geometry", {}),
    ("circle_geometry", {"radius": 1, "area": 3}),
    ("circle_geometry", {"radius": -2}),
    ("circle_geometry", {"radius": float("nan")}),
    ("unit_circle_angle", {"angle_deg": float("inf")}),
    ("unit_circle_angle", {"angle_deg": 36001}),
    ("css_color_palette", {"hex": "red"}),
    ("css_color_palette", {"hex": "#12345"}),
    ("css_color_palette", {"hex": "#112233", "steps": 0}),
    ("fluid_clamp_css", {"min_size_px": 24, "max_size_px": 16,
                         "min_viewport_px": 360, "max_viewport_px": 1200}),
    ("fluid_clamp_css", {"min_size_px": 16, "max_size_px": 24,
                         "min_viewport_px": 1200, "max_viewport_px": 1200}),
    ("aspect_ratio_fit", {"width": 0, "height": 10}),
    ("aspect_ratio_fit", {"width": 10, "height": 10, "box_width": 5}),
    ("aspect_ratio_fit", {"width": 10, "height": 10, "mode": "stretch"}),
    ("grid_layout_calc", {"container_width": 100, "columns": 4,
                          "gap_px": 40, "item_count": 4}),
    ("grid_layout_calc", {"container_width": 100, "columns": 0, "item_count": 4}),
    ("slug_case_convert", {"text": "!!! ---"}),
    ("slug_case_convert", {"text": "x" * 201}),
    ("json_shape_infer", {"text": "{not json"}),
    ("json_shape_infer", {"text": "[" * 5000 + "]" * 5000}),
    ("json_shape_infer", {"text": "x" * 50001}),
    ("semver_tools", {"version": "1.02.3"}),
    ("semver_tools", {"version": "1.2"}),
    ("semver_tools", {"version": "1.2.3", "bump": "huge"}),
    ("dice_distribution", {"dice": 0, "sides": 6}),
    ("dice_distribution", {"dice": 20, "sides": 100}),
    ("dice_distribution", {"dice": 2, "sides": 6, "target": 13}),
    ("grid_shortest_path", {"grid": ["S..", ".G"]}),
    ("grid_shortest_path", {"grid": ["SSG"]}),
    ("grid_shortest_path", {"grid": ["SxG"]}),
    ("grid_shortest_path", {"grid": ["S.."]}),
    ("xp_level_curve", {"base_xp": 100, "exponent": 5, "level": 2}),
    ("xp_level_curve", {"base_xp": 0, "exponent": 2, "level": 2}),
    ("aabb_collision", {"a": {"x": 0, "y": 0, "width": 0, "height": 1},
                        "b": {"x": 0, "y": 0, "width": 1, "height": 1}}),
    ("aabb_collision", {"a": {"x": 0, "y": 0, "width": 1},
                        "b": {"x": 0, "y": 0, "width": 1, "height": 1}}),
    ("spaced_repetition_sm2", {"grades": [6], "start_date": "2026-01-01"}),
    ("spaced_repetition_sm2", {"grades": [5], "start_date": "2026-02-30"}),
    ("spaced_repetition_sm2", {"grades": [], "start_date": "2026-01-01"}),
    ("time_block_plan", {"start_time": "24:00",
                         "tasks": [{"name": "a", "minutes": 5}]}),
    ("time_block_plan", {"start_time": "09:00",
                         "tasks": [{"name": " ", "minutes": 5}]}),
    ("time_block_plan", {"start_time": "09:00",
                         "tasks": [{"name": "a", "minutes": 0}]}),
    ("decision_matrix", {"options": ["A", "A"], "criteria": [
        {"name": "x", "weight": 1, "scores": [1, 2]}]}),
    ("decision_matrix", {"options": ["A", "B"], "criteria": [
        {"name": "x", "weight": 1, "scores": [1]}]}),
    ("decision_matrix", {"options": ["A", "B"], "criteria": [
        {"name": "x", "weight": 0, "scores": [1, 2]}]}),
    ("decision_matrix", {"options": ["A", "B"], "criteria": [
        {"name": "x", "weight": 1, "scores": [1, 11]}]}),
    ("goal_pace_plan", {"current_amount": 10, "target_amount": 10,
                        "today_date": "2026-01-01",
                        "deadline_date": "2026-01-02"}),
    ("goal_pace_plan", {"current_amount": 0, "target_amount": 10,
                        "today_date": "2026-01-02",
                        "deadline_date": "2026-01-02"}),
    ("goal_pace_plan", {"current_amount": 50, "target_amount": 10,
                        "today_date": "2026-01-01",
                        "deadline_date": "2026-01-02"}),
]


def test_rejections():
    for name, args in REJECTIONS:
        try:
            run(name, args)
        except ValueError as exc:
            assert str(exc), (name, args)
        else:
            raise AssertionError(f"{name} accepted {args!r}")
    for bad in (("nope", {}), ("gcd_lcm_list", [1, 2]), (None, {})):
        try:
            run(*bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"dispatcher accepted {bad!r}")
    print("rejections", len(REJECTIONS) + 3)


def test_registry_guides_and_source():
    assert len(LEARNING_TOOLS) == 22
    assert [t["name"] for t in list_learning_tools()] == \
        sorted(LEARNING_TOOLS)
    assert all(desc and callable(fn) for desc, fn in LEARNING_TOOLS.values())
    # Wired into the live registry by the coordinator batch.
    from modules import powertools
    assert set(LEARNING_TOOLS) <= set(powertools.TOOLS)
    assert len(LEARNING_SKILL_GUIDES) == 6
    for guide in LEARNING_SKILL_GUIDES.values():
        assert guide["title"] and len(guide["guide"]) > 200
        assert guide["tools"] and \
            all(t in LEARNING_TOOLS for t in guide["tools"])
    src_path = os.path.join(os.path.dirname(__file__), "..", "modules",
                            "learning_tools.py")
    with open(src_path, encoding="utf-8") as fh:
        src = fh.read()
    for banned in ("import os", "import sys", "socket", "urllib", "requests",
                   "subprocess", "eval(", "exec(", "open(", "__import__",
                   "import random", "time.time", "datetime.now", "date.today"):
        assert banned not in src, banned
    print("registry 22 tools, 6 guides, wired into powertools",
          len(powertools.TOOLS))


def test_speed():
    start = time.perf_counter()
    for _ in range(200):
        run("dice_distribution", {"dice": 4, "sides": 20, "target": 42})
        run("grid_shortest_path", {"grid": ["S....", ".##..", "..#..",
                                            "..#.G"]})
        run("fluid_clamp_css", {"min_size_px": 16, "max_size_px": 24,
                                "min_viewport_px": 360,
                                "max_viewport_px": 1200})
    ms = (time.perf_counter() - start) * 1000 / 600
    assert ms < 5, ms
    start = time.perf_counter()
    run("prime_factorization", {"n": 999999999989})
    worst = time.perf_counter() - start
    assert worst < 2, worst
    print(f"speed {ms:.3f} ms/call; worst prime {worst:.3f}s")


if __name__ == "__main__":
    test_math_values()
    test_web_app_ui_values()
    test_game_values()
    test_planning_values()
    test_rejections()
    test_registry_guides_and_source()
    test_speed()
    print("LEARNING TOOLS TESTS PASS")
