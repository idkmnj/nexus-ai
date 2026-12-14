# Field batch — 2026-12-14

Original, deterministic, stdlib-only. No downloads, no keys, no network/exec/
filesystem inside tools, no server.py or frontend changes.

## Tools (21) — `backend/modules/field_tools.py`
Registered in `powertools.TOOLS` (59 total), which `catalog.py` iterates into
the searchable tool catalog on its next rebuild (6h TTL cache; the powertools
catalog itself is immediate). Strict bounds, bool/NaN rejection, and an
identity `verified` check where one exists.

- Math: `fraction_simplify`, `quadratic_roots`, `combinatorics`,
  `sequence_series`, `triangle_solve`, `number_base_convert`
- Science: `kinematics_calc`, `wave_calc`, `dilution_calc`, `half_life_calc`
- Finance: `break_even_calc`, `savings_goal_calc`, `progressive_tax_calc`
  (user-supplied brackets, not tax advice), `roi_cagr_calc`,
  `split_money_exact` (exact to the cent), `electricity_cost_calc`,
  `fuel_economy_calc`
- Language: `arabic_normalize`, `edit_distance`, `palindrome_anagram`
- Health info: `bmr_tdee_info` (adults, Mifflin-St Jeor, information only)

## Skills (13) — appended to `backend/modules/domain_skills.py`
Original instructions, auto-linked via curated catalog (68 total), selectable
by find-skills in Arabic/English, cap 3/task, per-user disable as before:
`mathematics-mastery`, `statistics-probability`, `linguistics-phonetics`,
`accounting-bookkeeping`, `materials-science`, `public-health-information`,
`nutrition-information`, `veterinary-information`, `oceanography-marine`,
`aviation-basics`, `automotive-mechanics`, `construction-estimating`,
`journalism-media-literacy`. Medical/nutrition/veterinary/aviation entries
carry explicit information-only / not-instruction limits.

## Tests
`backend/tests/test_field_batch.py`: exact known values for all 21 tools,
30 rejection cases, disjoint-registry + curated/find-skills wiring (13 Arabic
requests), speed. Neighbours re-run: domain tools/skills, find-skills,
deep tools, catalog — all pass.
