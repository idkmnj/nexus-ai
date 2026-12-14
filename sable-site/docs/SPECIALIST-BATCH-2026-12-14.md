# Specialist batch — 2026-12-14

Engineering / data / DevOps / databases / robotics / electronics /
logistics / psychometrics / formal logic / geology-weather.
Original, deterministic, stdlib-only. No downloads, no keys, no
network/exec/filesystem/eval inside tools, no server.py or frontend
changes. **No allow**: nothing was approved or enabled by this batch —
tools register in the catalog disabled for a fresh user (enabling still
needs the user's explicit approval), and the 10 new skills seed
disabled, appearing as find-skills candidates but never applied until
the user explicitly approves/enables them.

## Tools (22) — `backend/modules/specialist_tools.py`

Registered in `powertools.TOOLS` (182 total at test time; parallel
batches keep growing it), name-disjoint from every existing registry.
Strict bounds, bool/NaN rejection, identity `verified` check where one
exists.

- Engineering: `beam_bending_calc` (simply supported reactions/moment/
  deflection/stress, estimate only), `torque_power_calc`
- Data: `data_profile_calc` (nulls/quartiles/IQR outliers),
  `rank_correlation_calc` (Spearman + Kendall tau-b, ties handled)
- DevOps: `slo_error_budget_calc` (allowed downtime, burn rate),
  `retry_backoff_plan` (seeded deterministic jitter)
- Databases: `sql_parameterized_where` (identifiers whitelisted, values
  always `?` params, never interpolated), `btree_index_estimate`
- Robotics: `robot_arm_2link_ik` (both elbows, FK-verified),
  `pid_step_sim` (first-order plant, anti-windup, overshoot/settling)
- Electronics: `rc_filter_calc`, `voltage_divider_loaded_calc` (KCL
  verified), `adc_resolution_calc` (LSB/code/ideal SNR)
- Logistics: `eoq_reorder_calc` (EOQ/safety stock/reorder point),
  `route_tsp_2opt` (nearest-neighbour + O(1)-delta 2-opt, ≤50 points)
- Psychology info: `likert_scale_score` (reverse items, descriptive
  only, not a diagnosis), `cronbach_alpha_calc`
- Philosophy/logic: `truth_table_calc` (own recursive-descent parser,
  ≤6 vars, never eval), `bayes_update_calc`
- Geology/weather info: `dewpoint_heat_calc` (Magnus dew point, heat
  index, wind chill — estimates, not a forecast),
  `earthquake_energy_calc` (energy estimate, not a prediction),
  `manning_flow_calc` (rectangular channel, Froude regime)

## Skills (10) — appended to `backend/modules/domain_skills.py`

Original instructions, tool-linked, seeded **disabled**
(`enabled=False`, source `sable-original-specialist-pack`; domain pack
68, curated catalog 107 at test time):
`structural-mechanics-checks`, `data-profiling-quality`,
`slo-reliability-ops`, `sql-safety-indexing`,
`robotics-control-kinematics`, `analog-electronics-measurement`,
`inventory-route-optimization`, `psychometrics-surveys-info`,
`formal-logic-bayes`, `weather-earth-hazards-info`.
Each carries its domain limit (no structural certification, no
diagnosis from survey scores, no forecasts/predictions, destructive
SQL only with explicit approval + backup, hardware safety interlocks).

Note: `tests/test_domain_skills.py` was updated so the auto-linked
assertion expects the original pack enabled and this specialist pack
disabled, matching the no-allow rule.

## Tests

`backend/tests/test_specialist_batch.py`: exact known values for all
22 tools (e.g. beam M=1000 N·m, Spearman 0.8/tau-b 2/3, SLO 99.9%/30d
= 43.2 min, IK solutions (0°,90°)/(90°,-90°) FK-exact, Bayes posterior
1/6, dew point at RH 100% = temperature), 42 rejection cases
(including SQL-identifier injection, truth-table code injection,
unstable PID step), registry/catalog wiring, fresh-user tools+skills
disabled, enable-without-approval refused, find-skills candidates
shown but not applied for 10 Arabic/English requests, source scan
(no eval/exec/subprocess/socket/urllib/open/api_key), speed.
Neighbours re-run: domain skills, field batch, find-skills, catalog,
domain tools, deep tools — all pass. No `approved=true` anywhere.
