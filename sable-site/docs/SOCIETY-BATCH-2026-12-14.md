# Society batch — 2026-12-14

Finance / business / marketing / law-information / education / Arabic /
English / translation / history / geography. Original, pure stdlib,
deterministic; no network, no exec, no filesystem, no keys.

## What was added

- `backend/modules/society_tools.py` — 23 tools (`SOCIETY_TOOLS`) + 10
  narrow skills (`SOCIETY_CATALOG`), complementing (not duplicating) the
  existing general skills (`finance-mastery`, `business-marketing`,
  `law-information`, `education-tutor`, `arabic-language`,
  `english-language`, `translation-mastery`, `history-geography`) and tools
  (`loan_calc`, `compound_interest`, `gpa_calc`, `break_even_calc`, …).
- Registered in `powertools.TOOLS` (callable via the existing
  `POST /api/tools/run` route) and in the curated skill catalog.
- `backend/tests/test_society_batch.py` — known values, 26 strict
  rejections, registration-not-activation, safety strings, clean-source
  scan, speed.

## Tools by field

| Field | Tools |
|---|---|
| Finance | `amortization_schedule`, `inflation_adjust`, `debt_payoff_compare` |
| Business | `pricing_margin_markup`, `unit_economics`, `inventory_eoq_rop` |
| Marketing | `funnel_metrics`, `ab_test_sample_size` |
| Law (info) | `contract_clause_checklist`, `legal_glossary_lookup` |
| Education | `grade_needed_calc`, `rubric_score_calc`, `study_time_allocation` |
| Arabic | `arabic_number_words`, `arabic_letter_stats` |
| English | `english_verb_forms`, `english_sentence_check` |
| Translation | `translation_qa_check`, `glossary_consistency_check` |
| History | `timeline_builder`, `era_calendar_convert` |
| Geography | `coordinate_format_convert`, `map_scale_calc` |

## Skills (10, all seeded disabled)

`personal-finance-planning-info`, `unit-economics-operations`,
`marketing-experimentation`, `contract-information-review`,
`assessment-design`, `arabic-writing-tools`, `english-grammar-drills`,
`translation-qa`, `historical-timeline-method`, `geography-map-skills`.
Each names only tools from this batch and carries Arabic + English keywords.

## Hard limits / safety

- Registration is not activation: power tools still require the existing
  `approved=true` enable step; the 10 skills seed `enabled=False` and
  find-skills without approval does not apply them (tested).
- Finance = arithmetic on user-supplied figures with assumptions shown;
  no product/loan/investment recommendation, no guaranteed returns.
- Law = clause-topic presence scan + glossary; never a validity judgment,
  never legal advice; jurisdiction + licensed-local-lawyer warning included.
- Hijri conversion is the tabular (arithmetic) calendar and can differ
  1–2 days from official dates — stated in the output.
- Strict bounds everywhere: unknown arguments rejected, booleans rejected
  as numbers, text/list/month caps (e.g. schedule ≤600 months, full monthly
  rows only ≤120, yearly summary beyond).

## Evidence

`python3 tests/test_society_batch.py` →
`SOCIETY BATCH TESTS PASS` (23 tool values, 26 rejections, registration,
safety, speed 200 runs ≈1.2s worst-case mix). Neighboring suites
(`test_domain_tools`, `test_domain_skills`, `test_field_batch`,
`test_learning_tools`, `test_pro_tools`) also pass.
