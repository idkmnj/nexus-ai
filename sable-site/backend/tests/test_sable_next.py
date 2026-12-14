"""sable-next tools (ast-grep/Repomix/OpenSpec/Schemathesis/Gitleaks/OSV/MotionCanvas/Kokoro):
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
        "ast-grep", "repomix", "openspec", "schemathesis",
        "gitleaks", "osv-scanner", "motion-canvas", "kokoro", "pint"}
    by_tool = {t["tool"]: t for t in st["tools"]}
    assert by_tool["osv-scanner"]["requires_network_approval"]
    assert by_tool["motion-canvas"]["mode"] == "local-light"
    assert not by_tool["motion-canvas"]["runtime_ready"]
    assert not by_tool["kokoro"]["runtime_ready"]
    assert all(t["requires_approval"] for t in st["tools"])
    assert {r for r, _ in ROLES} <= set(st["role_tools"])  # all 9 agents covered
    assert all(len(v) <= 3 for v in st["role_tools"].values())
    print("tools", [(t["tool"], t["installed"]) for t in st["tools"]])


def test_skills_seeded_disabled_then_approval():
    data = skills.list_skills(USER)
    mine = {s["name"]: s for s in data["skills"]
            if s["name"] in {t["skill"] for t in sable_next.TOOLS.values()}}
    assert len(mine) == 8  # 9 tools, gitleaks+osv share one skill, mine.keys()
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
            ({"tool": "openspec", "operation": "init", "approved": True}, ValueError),
            ({"tool": "gitleaks", "path": "."}, PermissionError),
            ({"tool": "gitleaks", "path": ".", "approved": True,
              "role": "planner"}, PermissionError),
            # OSV queries osv.dev: plain approval is not network approval
            ({"tool": "osv-scanner", "path": ".", "approved": True,
              "role": "security_auditor"}, PermissionError),
            ({"tool": "kokoro", "text": "مرحبا بالعالم", "approved": True,
              "role": "coordinator"}, ValueError),
            ({"tool": "motion-canvas", "title": "", "approved": True,
              "role": "executor"}, ValueError)]:
        try:
            sable_next.run(USER, WS, body)
            raise AssertionError(f"accepted {body}")
        except exc:
            pass
    print("approval/role/allowlist/confinement enforced")


def test_real_runs():
    st = {t["tool"]: t["installed"] for t in sable_next.status()["tools"]}
    if not all(st[t] for t in ("ast-grep", "repomix", "openspec")):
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



def test_gitleaks_clean_and_leak():
    st = {t["tool"]: t["installed"] for t in sable_next.status()["tools"]}
    if not st["gitleaks"]:
        print("SKIP gitleaks not installed"); return
    clean = WS / "cleanproj"; clean.mkdir(exist_ok=True)
    (clean / "app.py").write_text("print('hello')\n", encoding="utf-8")
    r = sable_next.run(USER, WS, {"tool": "gitleaks", "role": "security_auditor",
                                  "approved": True, "path": "cleanproj"})
    assert r["exit_code"] == 0 and r["summary"]["clean"], r
    leak = WS / "leakproj"; leak.mkdir(exist_ok=True)
    fake = "ghp_" + "A1b2C3d4" * 5  # synthetic token shape, not a real credential
    (leak / "config.py").write_text(f"token = '{fake}'\n", encoding="utf-8")
    r = sable_next.run(USER, WS, {"tool": "gitleaks", "role": "security_auditor",
                                  "approved": True, "path": "leakproj"})
    assert r["summary"]["finding_count"] >= 1, r
    assert fake not in r["output"] and fake not in r["stderr"], "secret leaked in output"
    print("gitleaks clean ok; leak found redacted:", r["summary"]["findings"][:2])


def test_osv_live_network_gated():
    # Live osv.dev query only when explicitly opted in (network send).
    if os.environ.get("SABLE_TEST_OSV_NETWORK") != "1":
        print("SKIP osv live (set SABLE_TEST_OSV_NETWORK=1)"); return
    proj = WS / "osvproj"; proj.mkdir(exist_ok=True)
    (proj / "package-lock.json").write_text(json.dumps({
        "name": "fixture", "lockfileVersion": 3,
        "packages": {"": {"name": "fixture", "version": "1.0.0"},
                     "node_modules/lodash": {"version": "4.17.20",
                                             "resolved": "https://registry.npmjs.org/lodash/-/lodash-4.17.20.tgz"}}}),
        encoding="utf-8")
    r = sable_next.run(USER, WS, {"tool": "osv-scanner", "role": "qa_tester",
                                  "approved": True, "network_approved": True,
                                  "path": "osvproj"})
    assert "vulnerability_count" in r["summary"], r
    # osv.dev may be unreachable from the host: then status must say so,
    # never claim clean with zero packages scanned.
    if r["summary"]["packages_scanned"] == 0:
        assert not r["summary"]["clean"], r
        assert r["summary"]["status"] in ("query_failed", "no_packages"), r
    print("osv live ok:", r["summary"])


def test_motion_canvas_scaffold_and_kokoro_plan():
    r = sable_next.run(USER, WS, {"tool": "motion-canvas", "role": "executor",
                                  "approved": True, "title": "Sable explainer",
                                  "duration_seconds": 5})
    assert r["exit_code"] == 0 and not r["summary"]["rendered"], r
    scene = WS / r["summary"]["scaffolded"] / "src" / "scenes" / "main.tsx"
    assert "Sable explainer" in scene.read_text(encoding="utf-8")
    r = sable_next.run(USER, WS, {"tool": "kokoro", "role": "coordinator",
                                  "approved": True,
                                  "text": "Hello from Sable. This is a local voice plan."})
    assert r["exit_code"] == 0 and not r["summary"]["synthesised"], r
    assert (WS / r["summary"]["plan"]).exists()
    print("motion-canvas scaffold + kokoro plan ok (no render/audio claimed)")

def test_pint_units_conversion_and_refusal():
    r = sable_next.run(USER, WS, {"tool": "pint", "role": "researcher",
                                  "approved": True, "value": 3,
                                  "from_unit": "meter/second",
                                  "to_unit": "kilometer/hour"})
    assert r["exit_code"] == 0 and "10.79" in r["output"], r
    r = sable_next.run(USER, WS, {"tool": "pint", "role": "planner",
                                  "approved": True, "value": 1,
                                  "from_unit": "meter", "to_unit": "second"})
    assert r["exit_code"] != 0 and "DimensionalityError" in r["output"], r
    print("pint conversion + dimensional refusal ok")


if __name__ == "__main__":
    for fn in [test_status_and_role_cap, test_skills_seeded_disabled_then_approval,
               test_run_requires_approval_and_role, test_real_runs,
               test_schemathesis_loopback, test_gitleaks_clean_and_leak,
               test_osv_live_network_gated,
               test_motion_canvas_scaffold_and_kokoro_plan,
               test_pint_units_conversion_and_refusal]:
        fn(); print("PASS", fn.__name__)
    print("ALL PASS")
