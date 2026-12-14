# Sable Worldwide / Sable عالمياً

Backend-only guide. No API key is ever planted in code, config, or images:
each user enters their own key at runtime (encrypted at rest, mode 600, or
session-only). Colab tunnel URL+token are session-only and die with the
Colab session.

دليل الباك-إند فقط. لا مفتاح مزروع بالكود أو الإعدادات أبداً: كل مستخدم
يدخل مفتاحه بنفسه وقت الاستخدام (مشفر محلياً أو للجلسة فقط)، ورابط/توكن
Colab للجلسة فقط ويموتان بانقطاعها.

## Open standards / معايير مفتوحة

### OpenAI-compatible API
Point any OpenAI SDK/client at Sable:

```bash
curl http://127.0.0.1:8765/v1/models
curl http://127.0.0.1:8765/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"sable","messages":[{"role":"user","content":"مرحبا"}]}'
# stream=true -> SSE chat.completion.chunk, ends with data: [DONE]
# model "sable-team" -> 9-agent pipeline; a configured provider model id
# routes to that user's own provider. Errors: OpenAI error envelope.
```

```python
from openai import OpenAI
import os
client = OpenAI(base_url="http://127.0.0.1:8765/v1",
                api_key=os.environ.get("SABLE_SESSION", "local"))
client.chat.completions.create(model="sable",
    messages=[{"role": "user", "content": "Hello"}])
```

With `SABLE_REQUIRE_AUTH=1`, `/v1` requires the user's Sable session
(cookie or `Authorization: Bearer <session>`).

### MCP server (Model Context Protocol)
`POST /api/mcp/rpc` — JSON-RPC 2.0: `initialize` (2025-03-26 / 2024-11-05),
`ping`, `tools/list`, `tools/call`, `prompts/list`, `resources/list`,
`resources/read`. Tools: `sable_memory_search`, `sable_memory_save`
(approved=true), `sable_skills_find` (≤3, blocked locked),
`sable_power_tool`, `sable_time`, `sable_engine_status`.
Sable is also an MCP client (`/api/mcp/servers`, approval-gated calls).

خادم MCP بنفس البروتوكول المفتوح، والأدوات الحساسة بموافقة ظاهرة،
والمحظور مقفل نهائياً، والضيف محدود.

## Languages & timezones / اللغات والمناطق الزمنية

- Locales: `ar-IQ`, `ar`, `en`, `en-US`, `en-GB` first-class; any BCP-47
  tag is stored per user and used as the model reply-language instruction.
- Per user: `POST /api/prefs {approved:true, language:"en-GB", timezone:"Europe/London"}`.
- Per request: `Accept-Language`, `X-Sable-Locale`, `X-Sable-Timezone`,
  or `locale`/`timezone` in the chat/`/v1` body.
- `GET /api/i18n?locale=ar-IQ&timezone=Asia/Baghdad` → direction (rtl/ltr),
  localized strings, current local+UTC time.
- `GET /api/time?timezone=America/New_York`.
- Storage is always UTC ISO-8601; display converts via IANA zones
  (`zoneinfo`). Invalid zone → honest fallback, never a wrong offset.

التخزين UTC دائماً، والعرض حسب منطقة المستخدم. العربية (عراقي) والإنجليزية
درجة أولى، وأي لغة BCP-47 تُحفظ وتوجّه رد النموذج.

## Worldwide deployment prep / تجهيز النشر العالمي

Environment only — see `.env.example`. Nothing secret belongs in the repo.

| Variable | Default | Purpose |
|---|---|---|
| `SABLE_HOST` / `PORT` | `127.0.0.1` / `8765` | bind (put a TLS reverse proxy in front for the internet) |
| `SABLE_REQUIRE_AUTH` | unset | `1` = login required everywhere incl. `/v1` |
| `SABLE_CORS_ORIGINS` | `*` | comma allowlist for production, e.g. `https://app.example.com` |
| `SABLE_DEFAULT_LOCALE` | `ar-IQ` | default language |
| `SABLE_DEFAULT_TZ` | `Asia/Baghdad` | default IANA timezone |
| `SABLE_DATA_DIR` / `SABLE_WORKSPACE` | `./data` | persistent volume (db mode 600) |
| `SABLE_RATE_LIMIT` / `SABLE_RATE_SENSITIVE` | `300` / `60` | requests/min per user+IP |
| `SABLE_MAX_BODY_BYTES` | `16MB` | request body cap (413 beyond) |
| `SABLE_BREAKER_COOLDOWN` | `30` | dead-engine circuit-breaker seconds |
| `OLLAMA_HOST` | `http://127.0.0.1:11434` | local fallback engine |
| `SABLE_SECRET` | file | optional master-key override from your secret manager |

Checklist: TLS proxy + `SABLE_REQUIRE_AUTH=1` + CORS allowlist + persistent
volume + backups of `SABLE_DATA_DIR` + `/api/health` as the probe
(reports standards, locales, db health; no secrets). Engine order stays
API(user key) → Colab(session) → Ollama → local rules, so the service
answers worldwide even with no key configured.

قائمة النشر: بروكسي TLS، تفعيل تسجيل الدخول، قائمة CORS، قرص دائم،
نسخ احتياطي، و`/api/health` للفحص. بلا أي مفتاح مزروع.
