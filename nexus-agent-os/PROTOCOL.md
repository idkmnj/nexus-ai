# NEXUS Companion Bridge Protocol

Original protocol between the web dashboard (server) and the Desktop
Companion on the user's own device. Transport today: REST long-poll
over HTTP(S). The same JSON messages map 1:1 onto WebSocket frames
(`pair`, `command`, `result`, `ping`) for a future WS transport —
semantics, auth and expiry do not change.

## Modes
- **Web Mode (default):** terminal/file/python tools run in the user's
  server sandbox (`users/<user_id>/workspace/`). Zero access to the
  user's device.
- **Device Mode:** those tools are routed to the paired companion and
  run on the user's device, inside whitelisted folders only, with
  local Allow/Deny for sensitive commands. If the device is offline
  the tool returns an honest error — there is **no silent fallback**
  to the server.

## Pairing Code (no separate app — one light companion script)
Lifecycle, visible live in the dashboard to the owning session only:
`waiting ⏳ -> paired ✅ | expired ⌛ | revoked 🚫`.
1. Logged-in user clicks «توليد كود اقتران»: `POST /api/pair` →
   `{code, state:"waiting", expires_in:600}`. Single-use, 10-minute
   expiry, stored only as SHA-256 hash, never logged. Generating a new
   code revokes the previous waiting one; `POST /api/pair/cancel`
   revokes it manually.
2. On the device: `companion.py pair --code XXXX-XXXX-XXXX --allow DIR`
   → `POST /api/companion/pair {code, device_name, allowed_folders}` →
   `{device_token, device_id, state:"paired", expires_in:2592000}`
   (30 days). Token stored hashed server-side; companion keeps it in
   `~/.nexus-companion.json` (chmod 600). Allowed folders are reported
   once at pairing and shown in the owner's dashboard; enforcement is
   always local on the device.
3. Disconnect anytime from the dashboard: `POST /api/devices/revoke
   {device_id}` (one device) or `{}` (all devices + waiting code).
   Revocation is immediate — the device token gets 401 on its next
   poll, queued commands fail honestly, and if no device remains the
   mode falls back to Web. `companion.py disconnect` forgets the token
   locally.

## Command flow
```
Web UI ──mode=device──▶ Agent tool call (terminal/files/…)
Server ──enqueue {id, tool, args, sensitive, ts}──▶ queue[user_id]
Companion ──GET /api/companion/poll (Bearer device_token, long-poll 25s)
Companion ──whitelist check + Allow/Deny if sensitive──▶ execute locally
Companion ──POST /api/companion/result {id, ok, output}
Server ──redact secrets──▶ tool result back into the agent loop
```
- Poll doubles as heartbeat: device is "online" if seen < 45s ago;
  dashboard shows 🟢/🔴 + mode switch (`POST /api/mode {web|device}`).
- Results are accepted only from the device that owns the command
  (user_id match); unknown/foreign ids are rejected.
- Command wait timeout: 120s → honest timeout error to the agent.

## Security
- Passwords PBKDF2-HMAC-SHA256 (200k rounds, per-user salt);
  session + pairing + device tokens random, stored hashed, expiring.
- Session cookie `HttpOnly; SameSite=Lax` (+`Secure` behind HTTPS).
- Per-tenant isolation: `users/<user_id>/` holds SOUL/MEMORY/USER,
  SQLite+FTS5, skills/, workspace, cron, audit.jsonl and the user's
  own `.env` API keys. Paths derive from the session, never client input.
- Companion whitelist: file paths must resolve inside allowed folders;
  terminal/python cwd is the first allowed folder; sensitive commands
  (dangerous shell, file write/delete) require local Allow/Deny.
- Secrets redacted from tool output, audit log and dashboard responses.
- **TLS:** run behind HTTPS in production (reverse proxy); the bridge
  is TLS-ready — tokens only ever travel in `Authorization` headers.

## Try it
```bash
cd ~/workspace/nexus-agent-os
python3 run.py --web            # http://127.0.0.1:8765
# register → login → 🔗 توليد رمز إقران جهاز
python3 companion/companion.py pair --server http://127.0.0.1:8765 \
    --code XXXX-XXXX-XXXX --allow ~/nexus-workspace
python3 companion/companion.py run
# in dashboard: switch to 💻 وضع التحكم بالجهاز, ask the agent to
# create a file — it appears in ~/nexus-workspace after your Allow.
```
