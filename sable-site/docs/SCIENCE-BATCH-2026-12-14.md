# Science / health / environment batch — 2026-12-14

14 new deterministic stdlib tools (`backend/modules/science_tools.py`,
registered in `powertools.TOOLS` with a name-collision assert) + 7 narrow
original skills (`backend/modules/domain_skills.py`). No network, exec,
filesystem or keys; enabling power tools stays approval-gated
(`approved=true`), nothing is auto-allowed by this batch.

| Field | Tools | Skill |
|---|---|---|
| Physics | `energy_work_calc` (KE/PE/work), `lens_mirror_calc` (1/f=1/do+1/di) | `physics-energy-optics` |
| Chemistry | `stoichiometry_calc` (generic mole ratio), `solution_concentration_calc` (g/L, %w/v, mg/L, %w/w, molarity) | `chemistry-solutions-stoichiometry` |
| Biology | `punnett_square`, `dna_sequence_stats` (GC%, complement, mRNA) | `genetics-molecular-biology` |
| Medical informatics | `lab_unit_convert_info`, `epi_rate_calc` (per-100k, RR/OR + 95% CI) | `medical-informatics-information` |
| Environment | `carbon_footprint_calc` (user-supplied factors), `solar_yield_calc` | `climate-energy-accounting` |
| Astronomy | `kepler_orbit_calc`, `magnitude_distance_calc` | `astronomy-orbital-observing` |
| Agriculture | `irrigation_water_calc` (dunum supported), `fertilizer_npk_calc` | `irrigation-crop-planning` |

Hard limits: health output is general information only — no diagnosis,
prescription, dose, or personal genetic prediction; chemistry is generic
arithmetic, never preparation instructions for hazardous/illicit
substances; fertilizer targets/grades and emission factors are
user-supplied, never recommended or invented here. Strict bounds,
bool/NaN/inf rejection, list/sequence caps, `verified` identity checks.

Evidence: `backend/tests/test_science_batch.py` — exact known values for
all 14, 33 rejections, disjointness vs domain/deep/field/learning/pro
batches, real `powertools.run` + approval-gated `enable`, catalog
presence, find-skills Arabic picks 7/7 (cap 3), no-dangerous-surface
source scan, ~0.005 ms/call. Existing domain/field/pro/deep/learning
tests still pass. Registry/catalog totals move as parallel batches land.
