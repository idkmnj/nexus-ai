"""Power tools + per-user prefs + strict email + guest limits."""
import os, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from modules import db, security, auth, powertools, prefs

def setup():
    d = Path(tempfile.mkdtemp())
    security.init_secret(d); db.init(d)

def test_strict_email():
    for good in ("you@example.com", "a.b+tag@sub.domain.co", "x@y.io"):
        assert auth.valid_email(good), good
    for bad in ("plain", "a@b", "a..b@c.com", ".a@c.com", "a@c..com",
                "a@-c.com", "a@c.c", "a b@c.com", "a@@c.com", "", None):
        assert not auth.valid_email(bad), bad

def test_guest_isolated():
    g = auth.guest("127.0.0.1")
    assert g["guest"] and g["user_id"].startswith("g_")
    assert auth.authenticate(g["token"]) == g["user_id"]
    assert auth.me(g["user_id"])["guest"] is True
    try:
        prefs.save(g["user_id"], {"approved": True, "prefs": {"api_mode": "unlimited"}})
        assert False, "guest must not customize"
    except PermissionError as e:
        assert "guest_limited" in str(e)

def test_powertools_all_run():
    cases = {
        "text_stats": {"text": "hello sable hello"}, "diff": {"old": "a\nb", "new": "a\nc"},
        "json": {"text": '{"x":1}'}, "regex_test": {"pattern": r"\d+", "text": "a12b3"},
        "hash": {"text": "sable"}, "uuid": {"count": 3},
        "date_calc": {"date": "2026-12-14T00:00:00", "add_days": 1},
        "unit_convert": {"value": 1, "from": "km", "to": "m"},
        "csv_stats": {"text": "n\n1\n2\n3"}, "url_parse": {"url": "https://x.com/a?b=1"},
        "color": {"value": "#ff8800"}, "base64": {"text": "sable"},
        "cron_explain": {"expression": "0 9 * * 1"}, "semver_compare": {"a": "1.2.0", "b": "1.1.9"},
        "similarity": {"a": "sable", "b": "sable"}, "token_estimate": {"text": "hello world"},
        "markdown_table": {"rows": [["a", "b"], [1, 2]]},
    }
    assert set(cases) == set(powertools.TOOLS), "every tool tested"
    for name, args in cases.items():
        out = powertools.run("u_test", {"name": name, "args": args})
        assert out["tool"] == name and out["result"], name
    assert powertools.run("u_test", {"name": "unit_convert",
        "args": {"value": 100, "from": "C", "to": "F"}})["result"]["result"] == 212
    try:
        powertools.run("u_test", {"name": "hash", "args": {"text": "x" * 200001}})
        assert False
    except ValueError: pass
    try:
        powertools.enable("u_test", {"names": ["hash"]})  # no approval
        assert False
    except PermissionError: pass
    assert powertools.enable("u_test", {"approved": True})["count"] == len(powertools.TOOLS)

def test_prefs_isolated_and_capped():
    a, b = "u_alice", "u_bob"
    prefs.save(a, {"approved": True, "prefs": {"api_mode": "unlimited", "routing": "local_only"}})
    assert prefs.get(a)["api_mode"] == "unlimited"
    assert prefs.get(b)["api_mode"] == "limited"  # isolation
    assert prefs.api_budget(a)["remaining"] is None
    try:
        prefs.save(a, {"approved": True, "prefs": {"approvals": "off"}})
        assert False, "approvals can never be off"
    except ValueError: pass
    try:
        prefs.save(a, {"prefs": {"max_tokens": 512}})  # no approval
        assert False
    except PermissionError: pass

if __name__ == "__main__":
    setup()
    test_strict_email(); test_guest_isolated(); test_powertools_all_run()
    test_prefs_isolated_and_capped()
    print("POWER/PREFS/GUEST TESTS: 4/4 PASS")
