# Creative batch — 2026-12-14

Original, deterministic, stdlib-only tools and skills for design, video,
writing, games, sport, cooking, music and architecture. No downloads, no
keys, no network/shell/filesystem/randomness/clock inside the tools, no
copied prompts or code. Sport/health and architecture output is general
information only, never a medical prescription or a code/safety sign-off.

**Status: built, registered and tested.** `CREATIVE_TOOLS` is wired into
`powertools.TOOLS` (with a name-collision assert, so a duplicate name
fails loudly at import instead of silently overwriting), and
`CREATIVE_CATALOG` is wired into `curated.CATALOG` like the domain pack,
so the 8 skills auto-link per user, are selectable by find-skills in
Arabic and English, stay capped at 3 per task, and can be disabled per
user. Enabling power tools still requires explicit approval
(`approved=true`); this batch granted no approval and used no keys.

These are new, non-duplicate additions: the eight fields already had
generic domain skills (`visual-design`, `video-craft`, `writing-story`,
`game-design`, `sports-fitness`, `cooking-mastery`, `music-mastery`,
`architecture-interior`) and nearby tools (`css_color_palette`,
`contrast_wcag`, `subtitle_shift_srt`, `timecode_convert`,
`dice_distribution`, `recipe_scale`, `pace_calc`, `grid_layout_calc`, …).
The new skills are deeper, tool-bound specializations and the new tools
compute things none of the existing ones did.

## Tools (24) — `backend/modules/creative_tools.py`

Every tool takes one dict, rejects unknown/missing keys, bools,
NaN/infinity and out-of-bound values with a clear `ValueError`, uses
exact `Fraction` arithmetic where rounding would hide the true value,
and returns an independent `verified` identity check. Call them with
`POST /api/tools/run {"name": "...", "args": {...}}`.

- **Design:** `type_scale_calc` (modular scale px/rem + CSS variables),
  `color_harmony_calc` (complementary/analogous/triadic/split/tetradic/
  square by hue rotation), `print_resolution_calc` (px ↔ print size at a
  DPI, bleed pixels, quality band)
- **Video:** `shot_timing_plan` (cumulative shot timing with transition
  overlaps), `subtitle_reading_speed` (chars-per-second per cue +
  minimum duration), `slow_motion_calc` (source/timeline fps, speed %,
  smooth slow-motion limit)
- **Writing:** `dialogue_balance_calc` (dialogue vs narration share for
  «…»/"…"/“…” spans), `story_structure_beats` (generic three-act beat
  positions), `rhyme_scheme_detect` (ABAB… from line-ending vowel tails,
  Arabic and Latin; heuristic, slant rhymes may be missed)
- **Games:** `loot_table_expected_value` (exact EV/variance/SD of a
  weighted loot table), `elo_rating_calc` (expected score + rating
  update), `damage_falloff_calc` (linear falloff by distance)
- **Sport (information only):** `one_rep_max_estimate` (Epley + Brzycki
  + percentage table), `heart_rate_zones_info` (5 zones, %max or
  Karvonen), `training_load_calc` (session-RPE load + acute:chronic
  ratio)
- **Cooking:** `bakers_percentage_calc` (baker's % + rescale to target
  flour/total, hydration), `cooking_temperature_convert` (C/F, nearest
  gas mark, fan offset), `ingredient_substitution_ratio` (fixed table of
  10 common substitutions with side-effect notes)
- **Music:** `note_frequency_calc` (note/MIDI → Hz, cents deviation),
  `chord_builder_calc` (9 qualities, inversions, interval names),
  `tempo_delay_calc` (BPM → beat/bar/delay subdivisions in ms)
- **Architecture (planning only):** `room_area_layout_calc` (room
  areas/shares, non-room/circulation share), `stair_calc`
  (risers/treads/run/angle, 2R+G comfort sum), `daylight_window_ratio_calc`
  (window-to-floor ratio + area needed for a target)

Also exported: `list_creative_tools()` and `run_creative_tool(name, args)`
(unknown names / non-dict args rejected).

## Skills (8) — `CREATIVE_CATALOG` in the same module

Original instruction text, each bound to exactly its 3 tools (tested:
every creative tool is claimed by exactly one skill, and every skill
names only tools that exist):

`design-systems-craft`, `video-postproduction`,
`narrative-structure-craft`, `game-balance-systems`,
`strength-conditioning-info`, `baking-science-craft`,
`music-composition-lab`, `architectural-planning-craft`.

Limits are inside the skills: original assets/worlds only, honest odds,
no gambling mechanics aimed at minors, sport = information only with
urgent-care red flags, food-safety/allergy label checks, and
architecture = planning aid requiring licensed code sign-off.

## Tests — `backend/tests/test_creative_batch.py`

Known exact values for all 24 tools (e.g. triadic of `#FF0000` →
`#FF0000/#00FF00/#0000FF`; loot EV 19, variance 729; Elo 1600 vs 1600
win → 1616/1584; rhyme `ABABCC` including Arabic lines; stair 3.0 m →
17 risers, 4.48 m run), 31 strict rejections plus dispatch rejections,
disjointness from the domain/deep/field/learning/pro registries,
registry + catalog wiring, enable-without-approval still refused,
per-user auto-link, find-skills candidates in Arabic and English for all
8 skills with the cap of 3, a source scan for
network/shell/filesystem/keys, and a speed check (600 calls well under
2 s). Run: `cd backend && python3 tests/test_creative_batch.py`.
Neighbouring batches (`test_field_batch`, `test_learning_tools`,
`test_domain_skills`, `test_domain_tools`) still pass after wiring.
