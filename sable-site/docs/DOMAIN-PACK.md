# Sable Domain Pack — every field, auto-linked

## What shipped in this batch

- **38 original domain skills** (`backend/modules/domain_skills.py`), written
  for Sable — no copied or leaked prompts, no downloaded code. Fields:
  physics, chemistry, biology, medicine (information only), law
  (information only), finance, business/marketing, education, history/
  geography, Arabic, English, translation, data, engineering, architecture,
  visual design, music, video, writing, cooking, sports, agriculture,
  environment, astronomy, psychology, philosophy/logic, logistics,
  defensive cybersecurity, DevOps, databases, web/mobile, AI/ML, robotics,
  electronics, geology/weather, genealogy/culture, game design, research.
- Auto-linked to every user through the curated seed; find-skills selects
  them by Arabic/English request, max 3 per task, disable-able per user,
  blocked skills stay locked. Curated catalog: **54 skills** (16 + 38).
- **12 domain calculators** (`backend/modules/domain_tools.py`) registered
  in the power-tools catalog (**29 tools** total): loan, compound interest,
  BMI (information only), GPA, recipe scaling, pace, Ohm's law/power,
  ideal gas, pH, molarity, haversine distance, Roman numerals. Pure
  stdlib, Decimal-exact where possible, hard input limits, ~0.01 ms/call.
- Tests: `test_domain_skills.py` (pack shape, auto-link, isolation,
  Arabic/English picks, safety limits) and `test_domain_tools.py`
  (exact values, 9 rejection cases, registry + speed).
- **Cloud login gate fixed:** the deploy frontend had no login UI while
  `SABLE_REQUIRE_AUTH=1` blocked every API call, and it sent a shared
  `X-Sable-User: default` header. The frontend now shows an email
  login/register/guest gate when `/api/health` reports
  `auth_required: true`, uses only the HttpOnly session cookie, and
  never sends an identity header. Verified live on an isolated
  require-auth server: unauthenticated 401, register 201, guest
  terminal 403, domain find applied only `physics-mastery`.
- **find-skills relevance fix:** the curated trust bonus no longer
  creates a baseline score, and weak matches (score <= 2) are shown
  as candidates but never auto-applied.

## GitHub research decisions (researched, NOT installed yet)

Strongest open-source candidates by field, famous and obscure, with the
linking decision. Nothing here was downloaded or installed in this batch;
each needs version pinning, hash/license re-check (models/data separate),
sandboxing without keys, and approval before activation.

- **Link next (light, permissive):** MCP Python SDK (MIT), Docling (MIT),
  DuckDB + Polars (MIT), OR-Tools (Apache-2.0, scheduling/optimization),
  CAMeL Tools (MIT, Arabic morphology/dialects), Excalidraw (MIT),
  SciPy/Astropy (BSD-3), xarray (Apache-2.0), climate_indices (BSD-3),
  fhircraft (MIT, FHIR models), OpenAgreements (Apache-2.0, contract
  templates as reference), CadQuery (Apache-2.0, programmatic CAD),
  PlantCV (MPL-2.0), Kolibri (MIT, offline education).
- **Isolated / on-demand only (heavy or risky):** OpenHands, RDKit,
  MONAI (research only, not diagnosis), QuantLib (calculation, never
  trading), Qlib/OpenBB (read-only research), Penpot/Superset/farmOS
  (separate services), ROS 2/MoveIt (simulation first), FreeCAD/
  OpenFOAM/Blender/QGIS (external), faster-whisper/FFmpeg (local,
  documented build), Piper (per-voice license check).
- **Rejected for the core:** Freqtrade (GPL + exchange keys + real-money
  risk), Farasa (non-commercial license), AraBERT (license unclear),
  Anki code merge (AGPL; rebuild the spaced-repetition idea instead),
  AutoGen for new work (archived), MedCAT until UMLS/SNOMED licensing
  is cleared.

Rule for every future link: pin version + hash, inspect dependencies and
model/data licenses, run without keys, read-only by default, visible
approval before any write/trade/robot motion/medical data use.

## Audit fixes applied after the read-only audit

- Cloud execution guard: in require-auth mode, terminal/hooks/MCP-server
  writes return 403 `cloud_exec_disabled` unless the operator sets
  `SABLE_ALLOW_EXEC=1` (single trusted user). Verified live: registered
  user terminal 403, MCP add 403, tools/chat routes still 200.
- `.dockerignore` hardened to `**/data/`, `**/*.db*`, `**/.env`,
  `**/.sable_secret` so a backend sync can never bake the secret/DB
  into the image.
- Stored-XSS: frontend `card()` now HTML-escapes title and body; the
  inline MCP discover button was removed.
- Service worker: network-first with cache cleanup (v2), so users no
  longer stick on a stale UI after deploys.
- UI contract: MCP add and SABLE.md save now send `approved: true`
  after a visible confirm.
- Math adversarial fixes (133 extra cases): `simplify` and matrix ops
  time-boxed, identity/contradiction equations return clean results,
  infinite-limit verification no longer claims `verified`, negative
  factor verification fixed, exceptions unified to `ValueError`,
  results capped at 20000 chars.

## Still open before public global launch (honest)

- Persistent volume + `SABLE_SECRET` from a secret manager on Railway
  (operator step; without it redeploys wipe accounts/memory).
- Frontend i18n toggle (backend i18n/prefs exist; UI is Arabic-first),
  email verification/password recovery, CSP/CSRF tokens, disk quotas.
- GitHub candidates above are researched only, not installed.

## Batch: global UI toggle + CSP/CSRF (2026-12-14)
- Frontend language toggle (EN/عربي): Arabic RTL <-> English LTR for tabs,
  send/pipeline/auth buttons and composer placeholder, persisted in
  localStorage, locale sent as `X-Sable-Locale` (ar-IQ/en-US) to backend.
- Security headers: Content-Security-Policy (`default-src 'self'`,
  frame-ancestors none, base-uri none) + Cross-Origin-Opener-Policy.
- CSRF guard: mutating requests with a foreign Origin (not same-host, not
  in SABLE_CORS_ORIGINS) return 403 `csrf_blocked` before body parsing.
- Verified: live require-auth server (CSP header present, foreign Origin
  403, same Origin reaches login gate), node --check, 74/74 unit tests
  (backend/catalog/gaps/domain/global/groq/hardening/intelligence/math/
  sable-next). Deploy package synced locally; no external publish.
