# Sable Deep Batch — six-hours continuation (2026-12-14)

## Shipped in this batch
- **9 deep deterministic tools** (`backend/modules/deep_tools.py`), pure
  stdlib, no network/exec/files, hard limits, registered in the power-tools
  catalog (**38 tools** total = 17 + 12 domain + 9 deep), guest-safe,
  enable-for-agents still approval-gated:
  stats_regression (least-squares + Pearson, residual-verified),
  molar_mass (formula parser Ca(OH)2, no eval), npv_irr (bisection,
  NPV(IRR)≈0 verified), projectile (energy-verified), contrast_wcag
  (AA/AAA), timezone_convert (IANA zoneinfo), geo_bearing (great-circle),
  password_entropy (estimate only, value never stored/returned/logged),
  readability (Arabic/English).
- **3 original skills** in `~/workspace/custom-skills/`: statistics-data,
  arabic-nlp, geo-maps (method + vetted next-link candidates + limits).
- Tests: `test_deep_tools.py` **11/11** (exact values, 11 rejection cases,
  registry, <1 ms/call). Full unit suite **92 tests**: all pass except
  `test_auth` import (it is a live-server script, not a unit test); run
  properly against an isolated require-auth server: **21/21**.
- Live isolated server (require-auth, throwaway data): health OK,
  guest 200, tools catalog 38 in 4.0 ms, deep tool calls 2.2–2.5 ms,
  guest terminal 403. Server RSS ~37 MB.
- Measured per-call: molar_mass 0.005 ms, stats_regression (n=100)
  0.123 ms, npv_irr 0.886 ms, readability (200 sentences) 0.876 ms.

## GitHub research decisions (researched, NOT installed)
- **Link next (light, permissive):** DuckDB (MIT, ~24 MB wheel, zero deps,
  SQL on CSV/Parquet in-process), Shapely+geojson (BSD-3, geometry),
  Vale (MIT, prose lint with Sable Arabic/English rules), mdBook
  (MPL-2.0, ~5 MB binary, searchable docs).
- **Isolated/on-demand only:** CAMeL Tools Light (code MIT, data ~19 MB
  under separate terms to re-check; Full 1.8 GB rejected), sherpa-onnx
  (Apache-2.0 core, per-model licenses), Opengrep (LGPL-2.1 engine,
  Sable-owned rules only — Semgrep official rules are not open),
  statsmodels (BSD-3 but heavy scientific stack), GeoPandas (GDAL weight),
  faster-whisper (only as replacement for local-whisper, never both).
- **Rejected:** Farasa (academic-only license, commercial risk),
  Trivy locally (~176 MB + ~1.6–1.9 GB vuln DB; CI-only at most).

Rule unchanged: pin version+hash, inspect deps and model/data licenses,
sandbox without keys, read-only default, visible approval before writes.
Nothing was downloaded or installed in this batch; no allow was requested
from the user; no keys planted; blocked skills stay locked.

## Deploy package
`sable-deploy` synced locally with the new module/tests/docs (clean of
data/keys). GitHub push of this batch is left to the coordinator to avoid
duplicate/approval-gated pushes while parallel batches run.

## Audit fixes applied (read-only audit, same batch)
- Cloud exec gate widened: pipeline/team/sable-next/intelligence/runtime/
  subagents/mcp now return 403 `cloud_exec_disabled` in require-auth mode
  without SABLE_ALLOW_EXEC (verified live, registered user); chat terminal
  execution blocked in the same mode.
- Terminal/hooks: `python3 -mpip` style flags blocked (`-c`/`-m` prefixes),
  and any path argument containing `/` is resolved through safe_path
  (symlink escape closed).
- Memory compress deletes only rows actually folded (<=1000); overflow
  items are kept, not silently wiped.
- Frontend settings reads `sable_md` (was `content`, always empty and
  saving wiped SABLE.md).
- Still open from audit (next batches): hermes-classic inline scripts vs
  CSP, true SSE streaming.

## Audit fixes batch 2 (same day, backend only)
- **Webhook signatures + auth separation**: per-connector `webhook_secret`
  (encrypted, never returned); Telegram secret-token header, Slack v0
  HMAC + 5-min window, WhatsApp `X-Hub-Signature-256`, generic
  `X-Sable-Signature` HMAC fallback (Discord native Ed25519 not claimed,
  needs non-stdlib verifier). Configured secret must verify in every
  mode; cloud (require-auth) mode requires a secret and the route works
  without a login session via `?user=` + signature. Local mode without a
  secret keeps legacy allowed_ids. Android pending/result likewise work
  with the device token alone in cloud mode; session and device tokens
  are not interchangeable (tested live).
- **Server-bound approvals**: `POST /api/approvals` issues a single-use
  HMAC token bound to user+action+detail-hash (5-min TTL);
  `SABLE_REQUIRE_BOUND_APPROVALS=1` enforces it for `approved=true`
  requests (action `<METHOD> <path>`, detail = sha256 of canonical body
  without approval fields). Default stays compatible because the current
  frontend sends `approved=true` directly (frontend untouched). Guests
  can no longer record approvals; schedule payloads never persist
  `approved` flags (no recurring approval replay).
- **Body-before-auth**: rate-limit + auth check run before the body is
  read; route caps auth/approvals 16KB, webhook 256KB, device result
  64KB; oversized-body drain is time-boxed; static routes never read a
  body.
- **https-only provider URLs**: public http provider/MCP endpoints are
  refused (`https_required`); http survives only for local/LAN endpoints
  in local mode or the server-configured Ollama
  (`SABLE_ALLOW_HTTP_PROVIDER=1` operator opt-in). https->http redirect
  downgrade refused.
- **MCP discover**: stdio servers spawn with cwd = user workspace (temp
  dir for direct callers), rlimits, tools capped at 500, discover
  recorded in approvals/audit; `approved=true` enforced in strict
  bound-approval mode (frontend button sends `{}` and was not touched).
- **Checkpoint byte cap**: 64MB total per workspace
  (`SABLE_CHECKPOINT_MAX_BYTES`) + 200 count + 10MB single; oldest pruned,
  newest kept; oversized checkpoint files refused on restore.
- **Guest DB quotas**: memory (non-working) 200, user skills 50, custom
  agents 20 per guest; working chat memory exempt (already pruned to
  500); agent field sizes capped for everyone. Guest identity minting
  (Sybil) and audit-log growth remain bounded only by rate limits.
- **Skills pagination**: `GET /api/skills?limit=&offset=&q=` paginated,
  default limit 200 external (`limit=all` legacy full), pagination meta
  with total/has_more/next_offset; local skills always full; internal
  callers use `limit=0` when only local skills are needed.
- Tests: new `tests/test_audit_fixes.py` **15/15** (module + live cloud
  and strict-mode servers). Full unit suite **113 passed** (discover
  reports 114 with the known `test_auth` live-script import error);
  `test_auth.py` run properly against an isolated require-auth server:
  **21/21**. No allow requested, no keys planted, nothing published,
  frontend and domain tools untouched.
