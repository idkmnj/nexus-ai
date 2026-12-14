# Sable performance — tools wired into the engine, no lag

Measured 2026-12-14 on the local server (1.5 CPU, 7.8GB RAM), load
average up to 5.5 from parallel agent test runs, so model times below are
worst-case; warm idle times were far lower (greeting/question ~1.1s).

## What was wired / fixed
- All 17 power tools are now wired straight into the chat engine:
  deterministic intents (hash, base64, uuid, unit conversion, arithmetic)
  run locally in tens of ms with zero model/API spend; `/tools` lists them.
  Fixed the enabled-state bug (`power:` prefix) so enabled tools show true.
- One resident local model (qwen2.5:1.5b, keep_alive 30m, warmed at server
  start in a background thread). Model swapping measured 7-17s load lag;
  coder:3b now only for explicitly heavy work. Local generation capped
  (256 light / 384 coder tokens), context 2048, prompt context trimmed
  (memory recall 3x160 chars, skill instructions 240 chars).
- Instant greeting fast-path; exact greetings answer in ~4ms.
- gzip for sizable responses + ETag/304 revalidation for the UI +
  X-Sable-Ms timing header; daemon threads, larger listen queue.
- Engine status no longer probe-storms (Ollama 5s cache, Colab 15s cache).
- Catalog search: client-side cache + 120ms debounce; repeat searches are
  instant. Chat waiting indicator shows live elapsed seconds.

## Numbers (before -> after)
| Path | Before | After |
|---|---|---|
| UI download | 60-74KB raw, no-store | 23.6KB gzip, ETag 304 on repeat |
| Skills list download | 187KB raw | 18.4KB gzip |
| Catalog page/search (server) | 1.0-1.6ms median | 1.3-2.8ms median under load 5.5; repeat search client-cached |
| Engine status | 6.0ms median (forced probe) | 3.3ms median (cached) |
| Greeting chat | 8.8s (cold model) | 4ms |
| Arithmetic/hash/unit in chat | model round-trip (seconds) | 31-130ms local tool |
| Code question local | 41.7s, then 55s under load (swap+long gen) | 24.9s under load 5.5, no swap |
| Tools list / agents / providers | 1.8ms median | 2.6-6.3ms median under load |

## Honest limits
- Local CPU generation is ~4-8 tok/s under parallel load; a long local
  answer still takes tens of seconds. API (user key) or Colab 14B is the
  fast brain; local is the instant fallback that never stops.
- `/api/chat/stream` is post-hoc SSE, not true token streaming yet.
- Other Sable servers (8765/8878/8879/8891) need restart to pick this up;
  8880 (hermes-classic) already runs the new code.

## CSP + cache fix (2026-12-14, hermes-classic)
- Bug: `script-src 'self'` blocked all 8 inline scripts of the single-file
  hermes-classic UI (8 CSP violations in headless Chrome, JS dead). Server
  now hashes inline scripts of served HTML into script-src
  (`'sha256-...'`, cached with the static file, auto-updates on change).
  No `unsafe-inline`/`unsafe-eval` for scripts; injected inline script
  stays blocked. Violations after: 0; DOM grows 157,629 -> 168,520 bytes
  (JS-rendered nodes present). style-src keeps 'unsafe-inline' (52 style
  attributes in the page).
- Bug: `_send` emitted two Cache-Control headers (no-store + no-cache);
  no-store won, so ETag/304 revalidation never applied. Caller headers now
  replace defaults; HTML is single `no-cache` + ETag (repeat = 304, 0
  bytes instead of 51,264 gzip), API stays `no-store`. Vary merged.
- Memory: consolidate uses UPDATE rowcount (5,000 working: ~23.4ms ->
  ~18.1ms median); import is one transaction (500 items: ~88.1ms ->
  ~45.3ms median, same clamps/redaction, one audit row).
- Tests: tests/test_csp_perf.py (7) + test_backend + test_global_perf =
  38 OK. Screenshot: sable-ui-options/screenshots/hermes-classic-csp-fixed.png
- Note: running servers need restart to pick this up.
