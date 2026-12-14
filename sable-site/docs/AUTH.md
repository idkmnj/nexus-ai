# Sable email login — security design

Our own email + password login (`backend/modules/auth.py`), wired into
`sable-code-full` and the browser UI (login gate overlay + account/logout
button in the header; a guest can log out and sign in with email, and a
session expiring mid-use reopens the gate instead of stranding the user).

## Password storage
- **scrypt** (memory-hard, Argon2-class) — `argon2-cffi` is not installed in
  this environment (verified), so the strongest stdlib option is used.
- OWASP parameters: `n=2^17, r=8, p=1`, 16-byte random salt per password,
  32-byte output (~0.6–1.2s per hash on this server — deliberately expensive).
- Stored self-describing: `scrypt$n=131072,r=8,p=1$<salt>$<hash>` so
  parameters can be raised later without breaking old hashes. Stored
  parameters are sanity-clamped on verify, so a tampered DB row cannot
  turn login into a memory/CPU bomb.
- Concurrent scrypt work is semaphore-bounded
  (`SABLE_SCRYPT_CONCURRENCY`, default 4): each hash is ~128MB RAM, so an
  unbounded login burst would be a memory DoS. Excess callers queue
  briefly, then get 429.
- Plaintext passwords are never stored or logged. Minimum 10 characters,
  common-weak patterns rejected.

## Sessions
- 256-bit random token; **only its SHA-256 hash is stored**, so a database
  leak yields no usable sessions. A session whose user row is gone is
  invalid (401, never 500).
- Cookie `sable_session`: HttpOnly, SameSite=Strict, `Secure` on HTTPS
  (trusted proxy / require-auth mode, or `SABLE_COOKIE_SECURE=1`).
  Cookie Max-Age matches the session: 7 days account, 24h guest.
- Absolute expiry 7 days (guest 24h), idle expiry 24h. Logout deletes the
  session. Login/register/guest revoke the previous session presented
  (rotation). Changing the password revokes **all** sessions and issues a
  fresh rotated one for the current device, so the user is not kicked out.
- Per-request auth state resets on every keep-alive request (the stdlib
  handler instance is reused per socket; a cached identity across
  requests made login look like it did not stick and logout look broken).

## Abuse resistance
- Failed logins throttle **per IP+email**: 5 fails / 15 min locks that
  pair — identically for unknown emails, so lockout cannot enumerate
  accounts, and an attacker cannot lock the victim out from the victim's
  own IP. Blocked retries do not extend the lock. A higher global
  threshold (20 fails across IPs, counted atomically) locks the account
  itself against distributed credential stuffing. Registering clears
  pre-registration failure history for that email.
- Change-password old-password guesses share the same per-IP throttle;
  guests cannot change passwords (403 `guest_limited`).
- Generic errors: wrong password, unknown email, and duplicate-email
  registration are indistinguishable — existence is never revealed.
- Unknown emails run a dummy scrypt verify, so response timing does not
  reveal existence either.
- Rate limits: guests/unauthenticated callers share one bucket per IP,
  so minting guest identities or rotating `X-Sable-User` cannot reset
  limits. All queries parameterized (injection-tested). Attempts audited.
- Expired sessions, old attempts and expired guest accounts (with their
  stored rows and wrapped DEK — crypto-shred) are pruned opportunistically
  so free guest minting cannot grow the database without bound.

## Site protection
- CSP `default-src 'self'` (inline scripts only by sha256 hash, never
  `unsafe-inline`), `frame-ancestors 'none'`, COOP/CORP same-origin,
  `X-Frame-Options: DENY`, nosniff, no-referrer, restrictive
  Permissions-Policy, HSTS on HTTPS. No Python/version fingerprint in
  headers or unauthenticated `/api/health` (require-auth mode).
- CSRF: cross-origin state-changing requests blocked by Origin check
  plus `Sec-Fetch-Site: cross-site`; SameSite=Strict cookie on top.
  Optional `SABLE_ALLOWED_HOSTS` allowlist (anti DNS-rebinding) for
  deployments that know their hostname.
- Static files are GET/HEAD only; dotfiles/dot-dirs and secret-shaped
  names are never served. The service worker caches only the known
  static shell — never `/api/` or `/v1/` per-user responses.
- No wildcard CORS in require-auth mode.

## Isolation
- A valid session determines the user id (`u_<uuid>` / `g_guest-<uuid>`);
  the `X-Sable-User` header can never override or spoof a logged-in
  identity. Memory, files, providers, skills and workspace are all keyed
  by that id. Guests are limited server-side (no terminal/files-write/
  providers/connectors/hooks/approvals/git-write/password change).
- `SABLE_REQUIRE_AUTH=1` makes every `/api/*` route (except health/auth)
  return 401 without a session, and is forced automatically on
  non-loopback binds. **Production must run with HTTPS** — without it the
  session cookie can be intercepted in transit, which no password
  hashing can prevent.

## Honest limits
- No email verification / password-reset mail yet (needs an SMTP sender
  the user controls); a forgotten password currently needs admin reset,
  and anyone can pre-register an email they do not own.
- No MFA yet. scrypt parameters should be re-benchmarked on production
  hardware. Rate limiting is per-process, not distributed. A parallel
  burst can make a few extra guesses before the per-IP lock engages
  (bounded by the auth rate limit + scrypt semaphore).

## Verify
```
cd backend
python3 -m unittest tests.test_auth_security_batch7 -v   # live attacks
SABLE_DATA_DIR=/tmp/sable-auth-test SABLE_REQUIRE_AUTH=1 \
  python3 server.py --port 8891 &
SABLE_TEST_DATA=/tmp/sable-auth-test python3 tests/test_auth.py
```
