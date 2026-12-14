# GitHub batch 3 + CLI-Anything + Arabic-only call — 2026-12-14 (until 19:00)

## What was already there (verified, not duplicated)
- Batch 1: 9 tools (uv, just, hyperfine, duckdb, miller, yq, zizmor, age,
  gitleaks). Batch 2: 16 tools (ruff, ripgrep, jq, typst, pastel, oxipng,
  resvg, zola, xh, vale, minisign, restic, syft, d2, piper, godot) —
  binaries present in `~/workspace/sable-deploy/tools/github-batch2`
  (816MB) but **not** in the source tree; `tools/install_github_tools.py`
  reinstalls them pinned. Source registry therefore shows 17/33 present
  (batch1 9 + batch3 8); deploy shows all.
- prompt-chat: 1,873 filtered CC0 templates (see PROMPT-CHAT doc). Its
  curated entry had been lost from `curated.py` (test failed with
  KeyError); restored this batch and guarded by `test_prompt_chat.py`.
- Design skills: frontend-design, web-design-guidelines, gsap-motion,
  design-identity-theme (see DESIGN-SKILLS doc), all `enabled=False`.

## Batch 3: 8 new tools, 8 domains, no duplicates (33 total)
Downloaded from GitHub releases only; SHA-256 pinned in
`tools/github-batch3/manifest.json`; licenses in
`tools/github-batch3/licenses/<tool>/`. Assets total 35,474,951 B,
binaries 88,942,534 B. No upstream checksum files were published for
these assets, so hashes are local pins (`upstream_checksum_verified:
false`), same honesty rule as batch 1.

| Tool | Domain | Tag | License | Asset B | Benefit (does it work?) |
|---|---|---|---|---|---|
| delta | git-design | 0.23.0 | MIT | 5,848,811 | Readable coloured git diffs; real diff formatted in tests |
| fd | files | v10.5.2 | MIT OR Apache-2.0 | 1,747,445 | Fast file find over supplied files only; traversal names refused |
| lychee | web-qa | lychee-v0.24.2 | MIT OR Apache-2.0 | 7,626,970 | Broken local Markdown links, **--offline always** (external excluded, never fetched) |
| pdfcpu | documents | v0.16.4 | Apache-2.0 | 6,365,108 | PDF validate/info locally; real 1-page PDF validated |
| scc | code-metrics | v4.1.0 | MIT | 7,016,834 | Code/comment/blank counts per language |
| gron | data | v0.7.1 | MIT | 4,052,281 | Flatten JSON to greppable lines |
| sd | text | v1.1.0* | MIT | 988,815 | Fixed-string replace (no regex); *binary reports 1.0.0 |
| htmlq | web | v0.4.0 | MIT | 1,828,687 | CSS-selector text extraction from supplied HTML |

Wiring: `backend/modules/github_batch3.py`, routes
`GET /api/github-batch3` + `POST /api/github-batch3/run`, merged into the
unified registry (`github_tools`, 33 tools, Arabic/English intents) so the
9-agent brain/catalog see them automatically. **Auto-link ≠ auto-allow:**
every run needs `approved=true` per call, guests and cloud multi-user
exec refused, fixed argv, no shell, scrubbed env (no keys), capped
inputs/outputs/timeouts, temp dirs deleted. Measured medians (5 runs):
delta 12.9ms, fd 7.7ms, lychee 41.7ms, scc 18.1ms, gron 3.6ms, sd 3.3ms,
htmlq 3.1ms.

## CLI-Anything (inspected, skill-linked, NOT run)
HKUDS/CLI-Anything (Apache-2.0 LICENSE verified from raw repo; latest
release v0.4.0, no binary assets): a 7-phase generator that wraps real
software in an agent-native JSON CLI + SKILL.md, plus CLI-Hub which
installs ready-made harnesses. Benefit: agents drive software through
structured commands instead of screenshots. **Not downloaded/run:**
generator needs a frontier model and writes/publishes code; hub installs
arbitrary third-party harnesses. Linked instead as curated skill
`cli-anything` (`enabled=False`, approval to apply, cap 3/task, roles
planner/researcher/executor/programmer/code_reviewer/qa_tester/
coordinator) with an original contract: owned/authorized software only,
never auto-install, never publish, never bypass approval gates.

## Rejected, with measured reasons
- typst (55MB binary) / typos v1.53.0 (33MB) / ast-grep 0.51.4 (58MB):
  over the light budget this batch (typst already in batch 2).
- zola "MIT": raw LICENSE is **EUPL-1.2** (copyleft) — batch-2 metadata
  corrected to EUPL-1.2; d2 is MPL-2.0. Neither is permissive; both stay
  approval-gated local binaries, flagged honestly here.
- esbuild: no GitHub release binaries (npm only). pandoc GPL, offensive
  scanners, leaked-prompt packs: refused. GitHub API was rate-limited
  (403, no key used); inspection used release pages + raw licenses.

## Arabic/Iraqi-only voice call (foreign languages cancelled, call only)
User order: «الغي دعم اللغه الاجنبية حاليا», corrected: call only, UI
stays as-is. Implemented: frontend call pinned to `ar-IQ` (recognition
`rec.lang='ar-IQ'`, TTS `u.lang='ar-IQ'` + Arabic voice pick, spoken
approval/confirmation lines Arabic only, `detectLang()`/`setLang()`
always resolve ar-IQ, fetch body `language/reply_language='ar-IQ'`,
`dialect='iraqi'`, pill «العربية العراقية · المكالمة عربي فقط»); backend
forces voice locale ar-IQ and the reply-language instruction, on top of
the existing "ALWAYS reply ONLY in Iraqi Arabic" call prompt. UI i18n
(ar/en toggle, composer mic) untouched. Piper's English voice remains a
separate approval-gated tool, **not** used by the call.
Benefit: no mid-call language flipping, recognition/TTS tuned to Iraqi
Arabic, approval lines always understood. Works: static tests pin every
call path; real device mic/TTS still depends on the phone browser's
Arabic voice (not tested on the user's device this batch).

## Evidence
- `tests/test_github_batch3.py` 14/14 (gates, hashes, real runs of all 8,
  registry 33/no duplicates, cli-anything select-after-approval ≤3,
  Arabic-only call + UI untouched).
- Regression: `test_prompt_chat.py`, `test_design_skills.py`,
  `test_find_skills.py` ALL PASS; `test_github_batch1.py` 15/15.
- Live server + deploy sync: see batch report (parent agent).
