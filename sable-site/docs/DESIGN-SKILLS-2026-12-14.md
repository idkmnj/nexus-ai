# Design skills pack — 2026-12-14

Downloaded to quarantine (`/tmp/design-skills-quarantine`, not shipped),
inspected for license / size / scripts, then linked into
`backend/modules/curated.py` as **original compact Sable contracts**.
Upstream bodies, scripts and assets (logos/PDF) were **not** copied or run.
All four are `enabled=False`: first use needs explicit approval
(`approved=true` in find-skills), selection stays capped at **3 per task**,
blocked skills stay locked, and a curated local skill now shadows an
external index entry of the same name so it cannot eat two slots.

## Linked (clean, light, text-only upstream)

| Skill | Source (pinned) | License | Upstream size | Benefit |
|---|---|---|---|---|
| `frontend-design` | anthropics/skills `c82f95b`, skills/frontend-design | Apache-2.0 (LICENSE.txt in folder) | SKILL.md 9,390 B, no scripts | Distinctive UI direction, typography, layout; anti-template |
| `web-design-guidelines` | vercel-labs/agent-skills `18e8440`, skills/web-design-guidelines | MIT (repo README) | SKILL.md 2,077 B + references 8,055 B, no scripts | UI audit: a11y, focus, contrast, forms → file:line findings |
| `gsap-motion` | greensock/gsap-skills `aed9cfd`, gsap-core/scrolltrigger/performance | MIT (LICENSE + frontmatter) | 14,792 + 18,390 + 4,139 B, text only | Tweens/timelines/ScrollTrigger, easing, reduced-motion, perf |
| `design-identity-theme` | anthropics/skills `c82f95b`, theme-factory pattern | Apache-2.0 | SKILL.md 3,124 B (PDF/themes not copied) | Original identity system: palette roles, type pairing, tokens |

Security notes: `web-design-guidelines` upstream contains an *update*
section telling the agent to download rules over the network — stripped;
the Sable contract forbids network fetches for reviews. GSAP repo ships
logo SVGs — not copied. No `allow`/permission widening was added anywhere.

## Rejected after inspection

- `anthropics/skills brand-guidelines` — applies Anthropic's own brand
  identity/colors/type: protected brand, rejected per "no protected logos".
- `pbakaus/impeccable` `f62fb69` — 123 MB checkout with crates/scripts/cli:
  too heavy and executable surface, rejected.
- `Leonxlnx/taste-skill` `952435f` — checkout failed (empty tree), nothing
  verifiable to link, rejected rather than guessed.

## Wiring

- `backend/modules/curated.py`: 4 entries with roles
  (planner/executor/programmer/qa_tester/coordinator/code_reviewer),
  Arabic+English keywords, source/license/version.
- `backend/modules/skills.py`: Arabic↔English synonyms for
  هوية/شعار/ألوان/ثيم/حركة/أنيميشن/موشن/خطوط/تدقيق/تباين and
  identity/brand/motion/animation/theme/gsap; local-shadows-external dedupe
  in `find_skills` and `select_for_task` (chat + 9-agent pipeline).
- Existing contracts in `~/workspace/tools/sable-core/skills-active`
  (ui-ux-design, elite-frontend-design, …) were not backend-selectable;
  this pack is, via the curated seed for every user.

## Evidence

`backend/tests/test_design_skills.py` — ALL PASS (4/4):
each Arabic design request selects its skill only after approval, combined
request applies exactly ≤3, agent roles receive them, blocked never appears,
no duplicate slot-eating. Regression: `test_find_skills.py` ALL PASS,
`test_domain_skills.py` PASS (catalog 111 local).

Sample selections (approved): واجهة→frontend-design,
تدقيق/تباين→web-design-guidelines, حركة GSAP→gsap-motion,
هوية/شعار→design-identity-theme; combined select =
[design-identity-theme, frontend-design, gsap-motion].
