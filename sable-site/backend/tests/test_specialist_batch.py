"""Specialist batch 2026-12-14: 22 deterministic tools + 10 skills.

Engineering/data/DevOps/databases/robotics/electronics/logistics/
psychometrics/logic/geology-weather. Exact known values, strict
rejections, registry wiring, skills seeded DISABLED (no allow: they
appear as find-skills candidates but are never applied without the
user's explicit approval), tools not enabled for a fresh user, speed.
No network, no keys, no approved=true anywhere in this file.
"""
import math, os, sys, tempfile, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from pathlib import Path  # noqa: E402
from modules import db, powertools, security, skills  # noqa: E402
from modules.curated import CATALOG  # noqa: E402
from modules.domain_skills import DOMAIN_CATALOG  # noqa: E402
from modules.specialist_tools import SPECIALIST_TOOLS  # noqa: E402

_d = Path(tempfile.mkdtemp(prefix="sable-specialist-batch-"))
security.init_secret(_d); db.init(_d)
USER = "specialist-test"

NEW_SKILLS = ["structural-mechanics-checks", "data-profiling-quality",
              "slo-reliability-ops", "sql-safety-indexing",
              "robotics-control-kinematics",
              "analog-electronics-measurement",
              "inventory-route-optimization", "psychometrics-surveys-info",
              "formal-logic-bayes", "weather-earth-hazards-info"]


def close(a, b, tol=1e-9):
    assert abs(a - b) <= tol * max(1, abs(b)), (a, b)


def run(name, args):
    return SPECIALIST_TOOLS[name][1](args)


def test_values():
    r = run("beam_bending_calc", {"span_m": 4, "load_n": 1000})
    close(r["reaction_each_n"], 500); close(r["max_moment_nm"], 1000)
    assert r["verified"] and r["max_deflection_m"] is None
    r = run("beam_bending_calc", {"kind": "uniform_total", "span_m": 4,
                                  "load_n": 800})
    close(r["max_moment_nm"], 400)  # WL/8
    r = run("torque_power_calc", {"torque_nm": 100, "rpm": 1500})
    close(r["power_w"], 100 * 2 * math.pi * 25); assert r["verified"]
    r = run("torque_power_calc", {"power_w": r["power_w"], "rpm": 1500})
    close(r["torque_nm"], 100)
    r = run("data_profile_calc", {"values": [1, 2, 3, 4, None, 100]})
    assert (r["nulls"], r["median"], r["q1"], r["q3"]) == (1, 3.0, 2.0, 4.0)
    assert r["outliers_iqr_count"] == 1 and r["verified"]
    r = run("rank_correlation_calc", {"x": [1, 2, 3, 4], "y": [1, 3, 2, 4]})
    close(r["spearman_rho"], 0.8); close(r["kendall_tau_b"], 2 / 3)
    assert r["verified"]
    r = run("rank_correlation_calc", {"x": [1, 1, 2], "y": [1, 2, 2]})
    close(r["spearman_rho"], 0.5)  # tied ranks averaged
    r = run("slo_error_budget_calc", {"target_percent": 99.9,
                                      "window_days": 30,
                                      "downtime_minutes": 20})
    close(r["allowed_downtime_minutes"], 43.2, 1e-6)
    assert r["status"] == "within_budget" and r["verified"]
    r = run("slo_error_budget_calc", {"target_percent": 99,
                                      "window_days": 1,
                                      "downtime_minutes": 100})
    assert r["status"] == "budget_exhausted" and r["burn_rate"] > 1
    r = run("retry_backoff_plan", {"attempts": 4, "base_ms": 100,
                                   "multiplier": 2, "cap_ms": 500})
    assert r["delays_ms"] == [100.0, 200.0, 400.0, 500.0]
    a1 = run("retry_backoff_plan", {"attempts": 5, "base_ms": 100,
                                    "jitter": "full", "seed": 42})
    a2 = run("retry_backoff_plan", {"attempts": 5, "base_ms": 100,
                                    "jitter": "full", "seed": 42})
    assert a1 == a2 and a1["verified"]  # deterministic seeded jitter
    r = run("sql_parameterized_where", {"conditions": [
        {"column": "users.age", "op": ">=", "value": 18},
        {"column": "name", "op": "IN", "value": ["a'; DROP TABLE t--", "b"]},
        {"column": "deleted_at", "op": "IS_NULL"}]})
    assert r["sql"] == ("WHERE users.age >= ? AND name IN (?, ?) "
                        "AND deleted_at IS NULL")
    assert "DROP" not in r["sql"] and r["params"][1].startswith("a'")
    assert r["verified"]
    r = run("btree_index_estimate", {"rows": 1_000_000, "key_bytes": 8})
    assert r["entries_per_page"] == 460 and r["leaf_pages"] == 2174
    assert r["depth"] == 3 and r["verified"]
    r = run("robot_arm_2link_ik", {"l1": 1, "l2": 1, "x": 1, "y": 1})
    assert r["reachable"] and r["verified"]
    assert {(round(s["theta1_deg"]), round(s["theta2_deg"]))
            for s in r["solutions"]} == {(0, 90), (90, -90)}
    r = run("robot_arm_2link_ik", {"l1": 1, "l2": 1, "x": 3, "y": 0})
    assert not r["reachable"] and r["solutions"] == []
    r = run("pid_step_sim", {"setpoint": 1, "kp": 5, "ki": 2,
                             "dt_s": 0.01, "steps": 2000, "tau_s": 0.5})
    assert r["verified"] and abs(r["steady_state_error"]) < 0.02
    assert r["settled_within_2pct"] and r["settling_time_s"] is not None
    r = run("rc_filter_calc", {"resistance_ohm": 1000,
                               "capacitance_f": 1e-6,
                               "frequency_hz": 1000 / (2 * math.pi)})
    close(r["cutoff_hz"], 1000 / (2 * math.pi)); close(r["gain"], 1 / math.sqrt(2))
    close(r["phase_deg"], -45); assert r["verified"]
    r = run("voltage_divider_loaded_calc",
            {"vin_v": 10, "r1_ohm": 1000, "r2_ohm": 1000, "load_ohm": 1000})
    close(r["vout_v"], 10 / 3); close(r["vout_unloaded_v"], 5)
    assert r["verified"]
    r = run("adc_resolution_calc", {"bits": 10, "vref_v": 3.3,
                                   "input_v": 1.65})
    assert r["code"] == 512 and r["levels"] == 1024 and r["verified"]
    close(r["ideal_snr_db"], 61.96)
    r = run("adc_resolution_calc", {"bits": 8, "vref_v": 5, "input_v": 9})
    assert r["code"] == 255 and r["saturated"]
    r = run("eoq_reorder_calc", {"annual_demand": 10000, "order_cost": 50,
                                 "holding_cost_per_unit_year": 2,
                                 "lead_time_days": 7,
                                 "daily_demand_std": 5})
    close(r["eoq_units"], math.sqrt(500000)); assert r["verified"]
    close(r["annual_ordering_cost"], r["annual_holding_cost"])
    assert r["reorder_point_units"] > 10000 / 365 * 7
    r = run("route_tsp_2opt", {"points": [[0, 0], [1, 0], [1, 1], [0, 1]]})
    close(r["distance"], 4); assert r["verified"]
    r = run("route_tsp_2opt", {"points": [[0, 0], [2, 2], [0, 2], [2, 0],
                                          [1, 1]]})
    assert r["distance"] <= r["nearest_neighbor_distance"] and r["verified"]
    r = run("likert_scale_score", {"responses": [5, 1, 4],
                                   "reverse_indices": [1]})
    assert r["scored_responses"] == [5, 5, 4] and r["sum"] == 14
    close(r["normalized_0_100"], 100 * (14 / 3 - 1) / 4)
    assert "not a diagnosis" in r["note"]
    r = run("cronbach_alpha_calc",
            {"matrix": [[1, 2], [2, 3], [3, 4], [4, 5]]})
    close(r["cronbach_alpha"], 1.0); assert r["verified"]
    r = run("truth_table_calc", {"expression": "(A AND B) IMPLIES A"})
    assert r["classification"] == "tautology" and r["satisfying_rows"] == 4
    r = run("truth_table_calc", {"expression": "A AND NOT A"})
    assert r["classification"] == "contradiction"
    r = run("truth_table_calc", {"expression": "NOT A OR B IFF A IMPLIES B"})
    assert r["classification"] == "tautology"  # precedence check
    r = run("bayes_update_calc", {"prior": 0.01,
                                  "p_evidence_given_true": 0.99,
                                  "p_evidence_given_false": 0.05})
    close(r["posterior"], 1 / 6); assert r["verified"]
    r = run("dewpoint_heat_calc", {"temp_c": 20, "rh_percent": 100})
    close(r["dewpoint_c"], 20); assert r["verified"]
    r = run("dewpoint_heat_calc", {"temp_c": 30, "rh_percent": 50})
    close(r["dewpoint_c"], 18.42, 1e-3); assert r["heat_index_c"] > 30
    r = run("earthquake_energy_calc", {"magnitude": 6,
                                       "reference_magnitude": 5})
    close(r["amplitude_ratio_vs_reference"], 10)
    close(r["energy_ratio_vs_reference"], 10 ** 1.5)
    assert "Not a prediction" in r["note"]
    r = run("manning_flow_calc", {"width_m": 3, "depth_m": 1,
                                  "slope": 0.001, "roughness_n": 0.03})
    close(r["area_m2"], 3); close(r["discharge_m3_s"],
                                  r["area_m2"] * r["velocity_m_s"])
    assert r["regime"] == "subcritical" and r["verified"]
    print("values ok", len(SPECIALIST_TOOLS))


def test_rejections():
    bad = [
        ("beam_bending_calc", {"span_m": 0, "load_n": 1}),
        ("beam_bending_calc", {"span_m": 1, "load_n": -1}),
        ("beam_bending_calc", {"span_m": 1, "load_n": 1, "c_m": 0.1}),
        ("torque_power_calc", {"torque_nm": 1}),
        ("torque_power_calc", {"torque_nm": 1, "rpm": 1, "power_w": 1}),
        ("torque_power_calc", {"torque_nm": True, "rpm": 1}),
        ("data_profile_calc", {"values": [None, None]}),
        ("data_profile_calc", {"values": [1, "x"]}),
        ("data_profile_calc", {"values": [float("nan")]}),
        ("rank_correlation_calc", {"x": [1, 1, 1], "y": [1, 2, 3]}),
        ("rank_correlation_calc", {"x": [1, 2], "y": [1, 2]}),
        ("slo_error_budget_calc", {"target_percent": 100, "window_days": 1}),
        ("slo_error_budget_calc", {"target_percent": 99, "window_days": 1,
                                   "downtime_minutes": 99999}),
        ("retry_backoff_plan", {"attempts": 31, "base_ms": 1}),
        ("retry_backoff_plan", {"attempts": 2, "base_ms": 1,
                                "jitter": "full"}),  # seed required
        ("sql_parameterized_where", {"conditions": [
            {"column": "x; DROP TABLE t", "op": "=", "value": 1}]}),
        ("sql_parameterized_where", {"conditions": [
            {"column": "x", "op": "REGEXP", "value": 1}]}),
        ("sql_parameterized_where", {"conditions": [
            {"column": "x", "op": "IN", "value": []}]}),
        ("btree_index_estimate", {"rows": 10, "key_bytes": 4000,
                                  "page_bytes": 512}),
        ("robot_arm_2link_ik", {"l1": 0, "l2": 1, "x": 0, "y": 0}),
        ("pid_step_sim", {"setpoint": 1, "kp": 1, "dt_s": 2, "steps": 10,
                          "tau_s": 1}),  # dt > tau unstable step
        ("pid_step_sim", {"setpoint": 1, "kp": 1, "dt_s": 0.1,
                          "steps": 5001}),
        ("rc_filter_calc", {"resistance_ohm": 0, "capacitance_f": 1e-6}),
        ("voltage_divider_loaded_calc", {"vin_v": 5, "r1_ohm": 0,
                                         "r2_ohm": 1}),
        ("adc_resolution_calc", {"bits": 33, "vref_v": 3.3}),
        ("eoq_reorder_calc", {"annual_demand": 100, "order_cost": 0,
                              "holding_cost_per_unit_year": 1}),
        ("eoq_reorder_calc", {"annual_demand": 100, "order_cost": 1,
                              "holding_cost_per_unit_year": 1,
                              "daily_demand_std": 1,
                              "service_level_percent": 93}),
        ("route_tsp_2opt", {"points": [[0, 0]]}),
        ("route_tsp_2opt", {"points": [[0, 0], [1]]}),
        ("likert_scale_score", {"responses": [6]}),
        ("likert_scale_score", {"responses": [3], "reverse_indices": [1]}),
        ("cronbach_alpha_calc", {"matrix": [[1, 2], [1, 2]]}),
        ("cronbach_alpha_calc", {"matrix": [[1, 2], [3]]}),
        ("truth_table_calc", {"expression": "A AND"}),
        ("truth_table_calc", {"expression": "A; __import__('os')"}),
        ("truth_table_calc", {"expression": "A AND B AND C AND D AND E "
                                            "AND F AND G"}),
        ("bayes_update_calc", {"prior": 0, "p_evidence_given_true": 1,
                               "p_evidence_given_false": 0}),
        ("bayes_update_calc", {"prior": 0.5, "p_evidence_given_true": 0,
                               "p_evidence_given_false": 0}),
        ("dewpoint_heat_calc", {"temp_c": 30, "rh_percent": 0}),
        ("dewpoint_heat_calc", {"temp_c": 30, "rh_percent": 101}),
        ("earthquake_energy_calc", {"magnitude": 11}),
        ("manning_flow_calc", {"width_m": 1, "depth_m": 1, "slope": 0,
                               "roughness_n": 0.03}),
    ]
    for name, args in bad:
        try:
            run(name, args)
        except ValueError:
            continue
        raise AssertionError(f"{name} accepted {args}")
    print("rejections ok", len(bad))


def test_registration_no_allow():
    # Tools registered in the one registry, names unique catalog-wide.
    assert set(SPECIALIST_TOOLS) <= set(powertools.TOOLS)
    names = [c["name"] for c in CATALOG]
    assert len(names) == len(set(names)), "duplicate skill names"
    by = {c["name"]: c for c in DOMAIN_CATALOG}
    for n in NEW_SKILLS:
        assert n in by and by[n]["enabled"] is False, n
        assert by[n]["tools"] and set(by[n]["tools"]) <= set(SPECIALIST_TOOLS)
    # Fresh user: tools present in catalog but NOT enabled; enabling
    # without approval is refused (no allow used here).
    cat = powertools.catalog(USER)
    mine = {t["name"]: t for t in cat["tools"]
            if t["name"] in SPECIALIST_TOOLS}
    assert len(mine) == len(SPECIALIST_TOOLS)
    assert not any(t["enabled"] for t in mine.values())
    try:
        powertools.enable(USER, {"names": ["beam_bending_calc"]})
        raise AssertionError("enable without approval succeeded")
    except PermissionError:
        pass
    # Pure run path works through the registry dispatcher.
    out = powertools.run(USER, {"name": "bayes_update_calc", "args": {
        "prior": 0.5, "p_evidence_given_true": 0.9,
        "p_evidence_given_false": 0.1}})
    close(out["result"]["posterior"], 0.9)
    # Skills seeded disabled; find-skills shows them as candidates but
    # does not apply them without explicit user approval.
    local = {s["name"]: s for s in skills.list_skills(USER)["local"]}
    for n in NEW_SKILLS:
        assert n in local and not local[n]["enabled"], n
    cases = [
        ("احسب انحناء عارضة وترخيم beam bending", "structural-mechanics-checks"),
        ("جودة بيانات قيم مفقودة وقيم شاذة", "data-profiling-quality"),
        ("slo error budget burn rate", "slo-reliability-ops"),
        ("parameterized sql btree index size", "sql-safety-indexing"),
        ("inverse kinematics pid tuning robot arm", "robotics-control-kinematics"),
        ("rc filter cutoff adc resolution lsb", "analog-electronics-measurement"),
        ("eoq reorder point safety stock", "inventory-route-optimization"),
        ("likert scale cronbach alpha", "psychometrics-surveys-info"),
        ("truth table tautology bayes posterior", "formal-logic-bayes"),
        ("dew point heat index earthquake energy", "weather-earth-hazards-info"),
    ]
    for request, expected in cases:
        r = skills.find_skills(USER, {"request": request})
        cand = [c["name"] for c in r["candidates"]]
        applied = [a["name"] for a in r["applied"]]
        assert expected in cand, (request, cand[:5])
        assert expected not in applied, (request, applied)
        assert len(applied) <= 3
    print("registration/no-allow ok; tools", len(powertools.TOOLS),
          "catalog", len(CATALOG))


def test_safety_and_source():
    by = {c["name"]: c["instructions"].lower() for c in DOMAIN_CATALOG}
    assert "never certify" in by["structural-mechanics-checks"]
    assert "never diagnose" in by["psychometrics-surveys-info"]
    assert "never forecasts" in by["weather-earth-hazards-info"] \
        or "never" in by["weather-earth-hazards-info"]
    assert "explicit user approval" in by["sql-safety-indexing"]
    src = Path(__file__).with_name("..").joinpath(
        "modules", "specialist_tools.py").resolve().read_text()
    for banned in ("eval(", "exec(", "subprocess", "socket", "urllib",
                   "requests", "open(", "import os", "api_key"):
        assert banned not in src, banned
    print("safety/source ok")


def test_speed():
    t0 = time.time()
    for _ in range(200):
        run("truth_table_calc", {"expression": "(A AND B) OR (C XOR D)"})
        run("data_profile_calc", {"values": list(range(500))})
        run("route_tsp_2opt", {"points": [[i, i * i % 17]
                                          for i in range(20)]})
    dt = time.time() - t0
    assert dt < 5, dt
    print("speed ok", round(dt, 3), "s / 600 runs")


if __name__ == "__main__":
    test_values(); test_rejections(); test_registration_no_allow()
    test_safety_and_source(); test_speed()
    print("SPECIALIST BATCH TESTS PASS")
