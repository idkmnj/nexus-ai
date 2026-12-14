# Learning batch — 2026-12-14

Original, deterministic, stdlib-only tools for learning math and for
building websites/apps/UIs/games, plus human planning. No downloads, no
keys, no network/exec/eval/filesystem/randomness/clock inside the tools
(dates and times are caller-supplied), no leaked or copied code.

**Status: built and tested, not wired yet.** Per this batch's scope,
`server.py`, the catalog, and every other file were left untouched, so
agents cannot call these through the live registry until a later wiring
step imports `LEARNING_TOOLS` into `powertools.TOOLS` (same
`name -> (description, fn)` shape as `FIELD_TOOLS`/`DEEP_TOOLS`) and
registers the skill guides in the skill catalog. Names were verified
disjoint from the current 59 live tools, so wiring is a pure addition.

## Tools (22) — `backend/modules/learning_tools.py`

Every tool takes one dict, rejects unknown/missing keys, bools,
NaN/infinity and out-of-bound values with a clear `ValueError`, returns
exact fractions/strings where float rounding would hide the true value,
and carries an independent `verified` identity check. Fraction text
(`"3/4"`) is accepted wherever a rational input makes sense.

- **Math learning:** `linear_system_2x2` (exact Cramer + steps +
  no/infinite classification), `prime_factorization` (n ≤ 10¹², divisor
  count/sum, totient), `gcd_lcm_list` (2–20 ints, LCM capped at 10³⁶),
  `polynomial_tools` (exact value, derivative/integral coefficients),
  `coordinate_geometry` (distance/midpoint/slope/coprime line form),
  `circle_geometry` (any one of r/d/C/A + sector), `unit_circle_angle`
  (quadrant, reference angle, exact π and special-angle sin/cos)
- **Websites / apps / UI:** `css_color_palette` (hex→RGB/HSL/alpha,
  tints/shades), `fluid_clamp_css` (responsive `clamp()` between two
  viewports, endpoint-verified), `aspect_ratio_fit` (simplify +
  contain/cover into a box), `grid_layout_calc` (column width/rows/
  height), `slug_case_convert` (slug/snake/camel/Pascal/CONSTANT/title,
  accent-folding, camel splitting), `json_shape_infer` (type shape for
  parsers/UIs; ≤50k chars, ≤10k values, depth ≤100), `semver_tools`
  (parse/compare/bump, full prerelease precedence)
- **Games:** `dice_distribution` (exact NdS counts/probabilities,
  mean/variance), `grid_shortest_path` (BFS tile map, moves string,
  unreachable reported not raised), `xp_level_curve`
  (`round(base·L^exponent)`, cumulative + level-from-total),
  `aabb_collision` (overlap, gap, minimum separating move; touching
  edges = not colliding)
- **Human planning:** `spaced_repetition_sm2` (SM-2 schedule from
  grades 0–5, interval capped at 100 years), `time_block_plan` (clock
  timeline with breaks, midnight rollover, fit/slack),
  `decision_matrix` (weighted scores, ranking, margin, tie flag),
  `goal_pace_plan` (required daily/weekly pace, projection, on-track;
  works for decreasing goals too)

Also exported: `list_learning_tools()` and `run_learning_tool(name, args)`
(unknown names / non-dict args rejected).

## Skill guides (6) — `LEARNING_SKILL_GUIDES` in the same module

Original instruction text, data only until catalog wiring:
`math-learning-coach`, `website-builder`, `app-and-api-builder`,
`ui-design-basics`, `game-design-basics`, `human-planning-coach`.
Each guide names only tools that exist in `LEARNING_TOOLS` (tested) and
states its own limits (e.g. computed odds ≠ fun; geometry/color values
≠ readability judgement; SM-2 is an estimate, not a guarantee).

## Tests — `backend/tests/test_learning_tools.py`

Exact known values for all 22 tools (incl. the official semver
precedence chain, 2d6 distribution counts, SM-2 intervals 1/6/16,
clamp endpoints), 64 rejection cases (unknown/missing keys, bool,
NaN/inf, bounds, degenerate inputs, oversized JSON/grid/distribution),
registry disjointness vs `powertools.TOOLS`, guide/tool consistency,
source scan for network/exec/filesystem/random/clock, and speed
(~0.13 ms/call typical; worst-case prime near 10¹² ≈ 0.06 s).
Run: `python3 backend/tests/test_learning_tools.py` →
`LEARNING TOOLS TESTS PASS`.

## Limits

- Not live for agents until the wiring step above; nothing here changes
  current app behaviour.
- Floats are returned alongside exact fractions where a decimal is
  handy; the fraction/string is the exact value.
- `json_shape_infer` describes the sample given (first element's shape
  for arrays, with element type counts) — it is not a schema contract.
- Planning outputs are arithmetic on caller-supplied dates/grades, not
  medical, psychological, or productivity guarantees.
