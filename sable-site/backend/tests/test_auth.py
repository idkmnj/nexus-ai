"""Auth attack tests — run against a live server with SABLE_REQUIRE_AUTH=1.
Usage: SABLE_TEST_BASE=http://127.0.0.1:8891 python3 tests/test_auth.py
Uses throwaway accounts only; no real credentials."""
import json, os, sqlite3, time, urllib.request, urllib.error, uuid

BASE = os.environ.get("SABLE_TEST_BASE", "http://127.0.0.1:8891")
DATA = os.environ.get("SABLE_TEST_DATA", "")
PW = "correct-horse-battery-9"
results = []

def call(method, path, body=None, cookie=None, headers=None):
    req = urllib.request.Request(BASE + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json", **(headers or {}),
                 **({"Cookie": cookie} if cookie else {})})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"{}"), r.headers.get("Set-Cookie", "")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}"), e.headers.get("Set-Cookie", "")

def check(name, cond, detail=""):
    results.append((name, bool(cond), detail)); print(("PASS " if cond else "FAIL ") + name, detail)

tag = uuid.uuid4().hex[:8]
a, b = f"alice-{tag}@example.com", f"bob-{tag}@example.com"

# unauthenticated access blocked (require-auth mode)
s, j, _ = call("GET", "/api/memory"); check("no-login blocked", s == 401, str(s))
# register + cookie flags
s, j, ck = call("POST", "/api/auth/register", {"email": a, "password": PW})
check("register", s == 201 and j.get("email") == a, str(s))
check("cookie HttpOnly+SameSite", "HttpOnly" in ck and "SameSite=Strict" in ck, ck.split(";")[1] if ";" in ck else "")
cookie_a = ck.split(";")[0]
s, j, _ = call("GET", "/api/auth/me", cookie=cookie_a); check("me with session", s == 200 and j["email"] == a)
# duplicate email: generic, no existence leak
s, j, _ = call("POST", "/api/auth/register", {"email": a, "password": "another-password-1"})
check("duplicate email generic-blocked", s == 400 and "already" not in json.dumps(j).lower()
      and "exist" not in json.dumps(j).lower(), j.get("error", ""))
# weak / short password
s, j, _ = call("POST", "/api/auth/register", {"email": f"weak-{tag}@example.com", "password": "short"})
check("short password rejected", s == 400)
# wrong password vs unknown email: identical error
s1, j1, _ = call("POST", "/api/auth/login", {"email": a, "password": "wrong-password-1"})
s2, j2, _ = call("POST", "/api/auth/login", {"email": f"ghost-{tag}@example.com", "password": "wrong-password-1"})
check("wrong-pw == unknown-email error", s1 == s2 == 401 and j1.get("error") == j2.get("error"), j1.get("error", ""))
# SQL injection attempts
for payload in [f"{a}' OR '1'='1", "' OR 1=1 --", f"{a}\"; DROP TABLE auth_users;--"]:
    s, j, _ = call("POST", "/api/auth/login", {"email": payload, "password": PW})
    check(f"injection blocked: {payload[:24]}", s in (400, 401, 429), str(s))
s, j, _ = call("POST", "/api/auth/login", {"email": a, "password": "' OR '1'='1"})
check("injection in password blocked", s in (401, 429), str(s))
# lockout after 5 fails (fresh account)
call("POST", "/api/auth/register", {"email": b, "password": PW})
codes = [call("POST", "/api/auth/login", {"email": b, "password": "bad-password-x"})[0] for _ in range(5)]
s, j, _ = call("POST", "/api/auth/login", {"email": b, "password": PW})
check("lockout after 5 fails (even correct pw)", s == 429, f"codes={codes} then {s}")
# isolation: A writes memory, B (new acct) cannot see it; header spoof ignored
call("POST", "/api/memory", {"title": "alice-secret", "content": "alice-only-data"}, cookie=cookie_a)
c = f"carol-{tag}@example.com"
s, j, ckc = call("POST", "/api/auth/register", {"email": c, "password": PW})
cookie_c = ckc.split(";")[0]
s, j, _ = call("GET", "/api/memory?q=alice-secret", cookie=cookie_c)
check("other user cannot see memory", "alice-only-data" not in json.dumps(j))
s, j, _ = call("GET", "/api/memory?q=alice-secret", cookie=cookie_c,
               headers={"X-Sable-User": "default"})
check("header spoof ignored with session", "alice-only-data" not in json.dumps(j))
s, j, _ = call("GET", "/api/memory?q=alice-secret", headers={"X-Sable-User": "u_whatever"})
check("no session + header blocked (require-auth)", s == 401, str(s))
# forged / expired session
s, j, _ = call("GET", "/api/auth/me", cookie="sable_session=forged-token-value")
check("forged session rejected", s == 401)
if DATA:
    db = sqlite3.connect(os.path.join(DATA, "sable.db"))
    db.execute("UPDATE auth_sessions SET expires_at=? WHERE user_id=(SELECT id FROM auth_users WHERE email=?)",
               (time.time() - 10, c)); db.commit()
    s, j, _ = call("GET", "/api/auth/me", cookie=cookie_c)
    check("expired session rejected", s == 401, str(s))
    row = db.execute("SELECT pw_hash FROM auth_users WHERE email=?", (a,)).fetchone()[0]
    check("password stored as scrypt hash only", row.startswith("scrypt$n=131072") and PW not in row, row[:28])
    toks = [r[0] for r in db.execute("SELECT token_hash FROM auth_sessions")]
    check("session tokens stored hashed", all(len(t) == 64 for t in toks) and cookie_a.split("=")[1] not in toks)
# logout kills session
s, j, _ = call("POST", "/api/auth/logout", {}, cookie=cookie_a)
s2, j2, _ = call("GET", "/api/auth/me", cookie=cookie_a)
check("logout revokes session", s == 200 and s2 == 401)
# correct login still works for A
s, j, ck = call("POST", "/api/auth/login", {"email": a, "password": PW})
check("correct login works", s == 200 and "sable_session=" in ck)

passed = sum(1 for _, ok, _ in results if ok)
print(f"\n{passed}/{len(results)} auth attack tests passed")
raise SystemExit(0 if passed == len(results) else 1)
