# SABLE AGENT V2 — Backend (browser-only)

Original Sable code. **Browser-only edition: no app, no APK.** Serves `../frontend`
statically on `/` and the JSON API on `/api`. Shizuku is out of browser scope and
would need a separate companion later; the approval-gated `/api/android/*` contract
is kept for that possibility and makes no web-control claim.

## Stack decision
Python 3.12 **stdlib only**. FastAPI is not available in this environment
(verified: `import fastapi` fails), so HTTP is `http.server.ThreadingHTTPServer`.
All logic lives in framework-free `modules/*`, so it can be mounted under FastAPI
later without changes.

## Run
```bash
python3 server.py --port 8765
# env: SABLE_DATA_DIR, SABLE_WORKSPACE, SABLE_FRONTEND_DIR, OLLAMA_HOST, SABLE_SECRET
python3 -m unittest tests.test_backend -v   # 16 tests, ephemeral port
```

## Engine routing (fixed order, recorded in `steps`/`routing`)
1. **API system with the user's own key** — the approved brain first
   (OpenAI/Anthropic/Gemini/OpenRouter/Groq/DeepSeek/Mistral/OpenAI-compatible).
2. **Colab 14B** — first in the provider list; user enters tunnel URL + token
   themselves in the UI. **Session-only: never written to disk, never logged,
   never requested in chat.** The tunnel is temporary and dies when the Colab
   session ends. Default model `qwen3:14b` (editable). Connection test is a real
   `GET /models` (then `/v1/models`, `/health`) with `Authorization: Bearer`.
3. **Ollama local** (`127.0.0.1:11434`) — instant fallback:
   `qwen2.5-coder:3b` for coding, `qwen2.5:1.5b` for light tasks.
4. Local rules/tools — service never stops because an engine died.

`GET /api/engine/status` returns live api/colab (not_configured|alive|dead)/
ollama (running + models) state, the active engine, and the routing order.

Keys: user-supplied only, sealed per user at rest (ChaCha20+HMAC-SHA256,
HKDF, random per-user DEK wrapped under a master-derived KEK; master secret
file mode 600, db mode 600) or session-only (sealed in RAM). Conversations/
memory, connector tokens, MCP env, task payloads and device commands are
sealed the same way. No keys/plaintext in code, config, logs, or settings.
See docs/SECURITY.md for the design and its honest limits.

## Hermes-style capabilities, Sable identity
- **Layered memory** (`working → episodic → semantic → procedural`, SQLite,
  per-user via `X-Sable-User`, consolidation endpoint).
- **Skills**: local create/import-JSON/enable + read-only link to previous
  indexes `~/workspace/tools/registry/skills-index.json` (18 skills, v1) and
  `~/workspace/sable-code/bridge/sable_skills_index/shard-*.json` (keyword index,
  134 names). Registry = `clean_indexed`, bridge = `indexed_only`, dangerous =
  `blocked` and **locked permanently**. External activation needs explicit user
  approval; **max 3 skills per task**. Bodies never auto-run.
- **Tools**: file read/write/upload/download (workspace-confined), memory,
  terminal (approval + allowlist + no shell), MCP stdio JSON-RPC client
  (discover + approval-gated call), runtime task queue + scheduler,
  connectors (Telegram/Discord/Slack/WhatsApp; honest `no_token` state, real
  sends only with a backend-only token), Android companion contract.
- **Self-correction**: chat reviews tool results and recovers from tool errors;
  pipeline QA failure triggers regeneration + retry (up to 3 attempts).
- **9-agent pipeline** `POST /api/pipeline {task}` (also `POST /api/chat` with
  `team:true`): planner → researcher → executor → programmer → code_reviewer →
  security_auditor → qa_tester → memory_skills → coordinator. Each agent reviews
  the previous output literally and fixes before handing on; `steps[]` carries
  agent/status/review summary/engine/routing reason. Works with no model (real
  files, AST review, security scan, tests actually executed); with API/Colab
  configured each role consults the routed model.
- **7 named agents** + custom agents + collaboration plans (`/api/agents`).

## Security
Path-traversal confinement for files/frontend/terminal, per-user isolation
(`X-Sable-User`), audit log + approvals table, secret redaction in logs/audit,
visible approval inside the app for sensitive actions (terminal, MCP call,
Android command, external skill activation). Blocked skills stay locked.

## Android companion contract (optional, separate companion)
`POST /api/android/register {device_id}` → pairing token shown once (stored
hashed). `GET /api/android/pending?device_id=` and `POST /api/android/result`
require `Authorization: Bearer <pairing_token>` + `X-Device-Id`.
`POST /api/android/command {command, reason, device_id, approved}` creates a
pending command (30-min expiry); results appear in `GET /api/android/status`.

## External dependencies (honest list)
- A user API key (entered by the user) for the first-choice API brain.
- A live Colab session + tunnel URL/token (entered by the user, session-only).
- Ollama running locally for the local fallback models.
- Bot tokens (backend-only) for connector sending; without them, `no_token`.
- An MCP server command to discover/call tools.
- A separate Android companion for on-device execution (Shizuku out of scope).

## Worldwide / عالمياً (see docs/GLOBAL.md)
- **OpenAI-compatible**: `GET /v1/models`, `POST /v1/chat/completions`
  (`stream=true` SSE, OpenAI error envelope). Model `sable` = routed agent,
  `sable-team` = 9-agent pipeline. Any OpenAI SDK can point at Sable.
- **MCP server**: `POST /api/mcp/rpc` JSON-RPC 2.0 (`initialize`,
  `tools/list`, `tools/call`, prompts/resources); sensitive tools need
  `approved=true`, blocked skills locked, guests limited. MCP client kept.
- **Languages/timezones**: ar-IQ/ar/en first-class, any BCP-47 stored per
  user (`language`+`timezone` prefs, `Accept-Language`/`X-Sable-Locale`/
  `X-Sable-Timezone` headers); `GET /api/i18n`, `GET /api/time`. Storage
  UTC ISO-8601, display via IANA zones.
- **Deployment**: env-only (`.env.example`), no planted keys ever;
  `SABLE_REQUIRE_AUTH=1` + `SABLE_CORS_ORIGINS` allowlist + TLS proxy.
- **Performance/protection**: thread-local SQLite + indexes + bounded
  listing, dead-engine circuit breaker, body cap 413, SSRF-guarded web
  fetch, bounded rate limiter/static cache, context compression,
  self-check before delivery, clearer audit (request ids on denials).

## Math engine + agent prompts (docs/MATH_AND_PROMPTS.md)
Exact verified math (SymPy 1.12 BSD, lazy-loaded; stdlib fractions/decimal
cross-checks): `GET /api/math`, `POST /api/math/run|/<op>` — solve,
derivative, integral, limit, factor, matrix, stats, number theory, each
with steps + independent verification. Wired into all 7 chat agents
(`math_calc` tool), the 9-agent pipeline (Executor computes, QA re-runs
independently), and chat arithmetic. Agent prompts are original Sable
wording applying publicly published techniques (decomposition, planning,
ReAct-style loops, self-consistency, reflection, self-verification) — no
leaked/proprietary prompt text. Catalog: `GET /api/agents/prompts`.
