"""sable-next tools (ast-grep/Repomix/OpenSpec/Schemathesis) as agent skills:
approval-gated, <=3 per role/task, workspace-confined, fixed argv only."""
import json, os, sys, tempfile, threading
from http.server import BaseHTTPRequestHandler, HTTPServer
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from pathlib import Path  # noqa: E402
from modules import db, security, skills, sable_next  # noqa: E402
from modules.pipeline import ROLES  # noqa: E402

_d = Path(tempfile.mkdtemp(prefix="sable-next-"))
security.init_secret(_d); db.init(_d)
USER = "sable-next-test"
WS = _d / "ws"; WS.mkdir()
(WS / "demo.py").write_text("print('hi')\nprint('yo')\n", encoding="utf-8")
(WS / "openapi.json").write_text(json.dumps({
    "openapi": "3.0.0", "info": {"title": "t", "version": "1"},
    "paths": {"/ping": {"get": {"responses": {"200": {
        "description": "ok", "content": {"application/json": {
            "schema": {"type": "object"}}}}}}}}}), encoding="utf-8")


def test_status_and_role_cap():
    st = sable_next.status()
    assert {t["tool"] for t in st["tools"]} == {
        "ast-grep", "repomix", "openspec", "schemathesis"}
    assert all(t["requires_approval"] for t in st["tools"])
    assert {r for r, _ in ROLES} <= set(st["role_tools"])  # all 9 agents covered
    assert all(len(v) <= 3 for v in st["role_tools"].values())
    print("tools", [(t["tool"], t["installed"]) for t in st["tools"]])


def test_skills_seeded_disabled_then_approval():
    data = skills.list_skills(USER)
    mine = {s["name"]: s for s in data["skills"]
            if s["name"] in {t["skill"] for t in sable_next.TOOLS.values()}}
    assert len(mine) == 4, mine.keys()
    assert not any(s["enabled"] for s in mine.values())  # approval first
    r = skills.find_skills(USER, {"request": "ast-grep structural search code pattern"})
    assert "ast-grep-structural" not in [a["name"] for a in r["applied"]]
    r2 = skills.find_skills(USER, {"request": "ast-grep structural search code pattern",
                                   "approved": True})
    assert "ast-grep-structural" in [a["name"] for a in r2["applied"]]
    assert len(r2["applied"]) <= 3
    print("skills seeded disabled; approval applies <=3")


def test_run_requires_approval_and_role():
    for body, exc in [
            ({"tool": "ast-grep", "pattern": "print($A)"}, PermissionError),
            ({"tool": "ast-grep", "pattern": "print($A)", "approved": True,
              "role": "planner"}, PermissionError),
            ({"tool": "rm", "approved": True}, ValueError),
            ({"tool": "ast-grep", "pattern": "print($A)", "approved": True,
              "path": "../outside"}, Exception),
            ({"tool": "schemathesis", "path": "openapi.json", "approved": True,
              "base_url": "https://example.com"}, ValueError),
            ({"tool": "openspec", "operation": "init", "approved": True}, ValueError)]:
        try:
            sable_next.run(USER, WS, body)
            raise AssertionError(f"accepted {body}")
        except exc:
            pass
    print("approval/role/allowlist/confinement enforced")


def test_real_runs():
    st = {t["tool"]: t["installed"] for t in sable_next.status()["tools"]}
    if not all(st.values()):
        print("SKIP real runs, not installed:", st); return
    r = sable_next.run(USER, WS, {"tool": "ast-grep", "role": "code_reviewer",
                                  "approved": True, "pattern": "print($ARG)",
                                  "lang": "py", "path": "demo.py"})
    assert r["exit_code"] == 0 and r["output"].count("print") >= 2, r
    r = sable_next.run(USER, WS, {"tool": "repomix", "role": "researcher",
                                  "approved": True, "path": "."})
    assert r["exit_code"] == 0 and "demo.py" in r["output"], r["output"][:300]
    r = sable_next.run(USER, WS, {"tool": "openspec", "role": "planner",
                                  "approved": True, "operation": "list", "path": "."})
    assert r["exit_code"] in (0, 1), r  # no openspec project here: honest result
    print("ast-grep+repomix real ok; openspec exit", r["exit_code"])


def test_schemathesis_loopback():
    if not {t["tool"]: t["installed"] for t in sable_next.status()["tools"]}["schemathesis"]:
        print("SKIP schemathesis not installed"); return

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            body = b"{}"
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body))); self.end_headers()
            self.wfile.write(body)
        do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = do_TRACE = do_CONNECT = do_QUERY = do_GET
        def log_message(self, *a): pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        r = sable_next.run(USER, WS, {
            "tool": "schemathesis", "role": "qa_tester", "approved": True,
            "path": "openapi.json", "max_examples": 5,
            "base_url": f"http://127.0.0.1:{srv.server_address[1]}"})
        assert r["exit_code"] == 0, r["output"][-500:] + r["stderr"]
        print("schemathesis loopback ok")
    finally:
        srv.shutdown()


if __name__ == "__main__":
    for fn in [test_status_and_role_cap, test_skills_seeded_disabled_then_approval,
               test_run_requires_approval_and_role, test_real_runs,
               test_schemathesis_loopback]:
        fn(); print("PASS", fn.__name__)
    print("ALL PASS")
