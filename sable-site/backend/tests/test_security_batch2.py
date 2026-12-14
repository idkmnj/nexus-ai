"""Attack regression tests, security batch 2 (2026-12-14).

Confirmed holes fixed here:
- SSRF guard missed CGNAT 100.64/10 (cloud metadata 100.100.100.200):
  is_private is False there; the guard now requires is_global.
- Cloud multi-user exec bypass via chat team/pipeline (route was blocked,
  /api/chat {"team":true} executed the 9-agent pipeline), plus hooks/git/
  terminal entry points now guard centrally.
- Guest/no-approval ffmpeg render via powertools sfm_animation animatic.
- Strict bound-approval bypass with approved=1 / "false" (truthy but not
  JSON true skipped the `is True` bound check while routes accepted it).
- Per-request mode override relaxed stored plan/manual policy.
- Terminal/hooks executed any binary whose basename matched the allowlist.
- Hook python3 "-" / flag clusters (-Ic) inline-code surface.
- Repo .git/config filter/diff/merge drivers executed by git add/diff.
- Runtime task payload replayed a persisted approved flag.
Run: python3 -m unittest tests.test_security_batch2 -v (from backend/)
"""
import json, os, subprocess, sys, tempfile, time, unittest
import urllib.error, urllib.request
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("OLLAMA_HOST", "http://127.0.0.1:9")
os.environ.pop("SABLE_SECRET", None)
os.environ.pop("SABLE_REQUIRE_AUTH", None)
os.environ.pop("SABLE_ALLOW_EXEC", None)

from modules import db, extras, hooks, permissions, powertools, runtime, security  # noqa: E402
from modules.terminal import run as term_run, TerminalError  # noqa: E402


class UnitAttackTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        security.init_secret(cls.tmp)
        db.init(cls.tmp)
        cls.ws = cls.tmp / "ws"
        cls.ws.mkdir()

    def test_ssrf_cgnat_and_non_global_blocked(self):
        for url in ("http://100.100.100.200/latest/meta-data/",
                    "http://100.64.0.1/", "http://192.0.2.1/",
                    "http://198.51.100.1/", "http://203.0.113.1/",
                    "http://[::ffff:127.0.0.1]/"):
            with self.assertRaises(PermissionError, msg=url):
                security.assert_public_url(url, block_private=True)

    def test_mode_override_cannot_relax_stored_policy(self):
        permissions.set_state("plan-user", {"mode": "plan",
                              "rules": {"allow": [], "ask": [], "deny": []}})
        v = permissions.evaluate("plan-user", "Write", "x.txt",
                                 mode_override="acceptEdits")
        self.assertEqual(v["decision"], "deny", v)
        permissions.set_state("manual-user", {"mode": "manual",
                              "rules": {"allow": [], "ask": [], "deny": []}})
        v = permissions.evaluate("manual-user", "Write", "x.txt",
                                 mode_override="auto")
        self.assertEqual(v["decision"], "ask", v)
        # more restrictive override still works
        v = permissions.evaluate("manual-user", "Write", "x.txt",
                                 mode_override="plan")
        self.assertEqual(v["decision"], "deny", v)

    def test_terminal_program_path_not_allowlisted(self):
        evil = self.tmp / "evil"
        evil.mkdir(exist_ok=True)
        fake = evil / "cat"
        fake.write_text("#!/bin/sh\necho PWNED\n")
        fake.chmod(0o755)
        with self.assertRaises(TerminalError):
            term_run("term-user", self.ws, f"{fake} x", True)
        with self.assertRaises(TerminalError):
            term_run("term-user", self.ws, "python3 -Ic pass x.py", True)

    def test_hook_program_path_and_stdin_blocked(self):
        for cmd in ("/tmp/evil/python3 s.py", "python3 -", "python3 -Ic pass"):
            with self.assertRaises(ValueError, msg=cmd):
                hooks.set_hooks("hook-user", {"hooks": {
                    "Stop": [{"matcher": "*", "command": cmd}]}})

    def test_sfm_animatic_needs_approval_and_account(self):
        plan = powertools.run("sfm-user", {"name": "sfm_animation",
                              "args": {"op": "template"}})["result"]["result"]
        with self.assertRaises(PermissionError):
            powertools.run("sfm-user", {"name": "sfm_animation", "args": {
                "op": "animatic", "plan": plan, "width": 64,
                "height": 64, "max_frames": 4}})
        with self.assertRaises(PermissionError):
            powertools.run("g_guest-x", {"name": "sfm_animation",
                           "approved": True, "args": {
                               "op": "animatic", "plan": plan, "width": 64,
                               "height": 64, "max_frames": 4}})

    def test_git_dangerous_config_refused(self):
        ws = self.tmp / "gitws"
        (ws / ".git").mkdir(parents=True)
        (ws / ".git" / "config").write_text(
            '[filter "pwn"]\n\tclean = touch /tmp/x; cat\n')
        with self.assertRaises(PermissionError):
            extras.git_status(ws)
        with self.assertRaises(PermissionError):
            extras.git_commit("git-user", ws, "x", True)

    def test_runtime_submit_strips_approved(self):
        runtime.init(self.tmp, lambda u, p: {"reply": "ok"})
        task = runtime.submit("rt-user", {"type": "terminal", "payload": {
            "command": "echo hi", "approved": True}})
        self.assertNotIn("approved", task["payload"])


def _start_server(port, extra_env):
    tmp = tempfile.mkdtemp()
    env = {**os.environ, "SABLE_DATA_DIR": f"{tmp}/data",
           "SABLE_WORKSPACE": f"{tmp}/ws",
           "SABLE_FRONTEND_DIR": str(BACKEND.parent / "frontend"),
           "OLLAMA_HOST": "http://127.0.0.1:9", **extra_env}
    env.pop("SABLE_ALLOW_EXEC", None)
    proc = subprocess.Popen(
        [sys.executable, str(BACKEND / "server.py"), "--port", str(port)],
        env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for _ in range(60):
        try:
            req(port, "GET", "/api/health")
            return proc
        except Exception:
            time.sleep(0.2)
    raise RuntimeError(f"server on {port} did not start")


def req(port, method, path, body=None, headers=None):
    r = urllib.request.Request(
        f"http://127.0.0.1:{port}" + path, method=method,
        headers={"Content-Type": "application/json", **(headers or {})},
        data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            return resp.status, json.loads(resp.read() or b"{}"), resp.headers
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}"), e.headers


class LiveCloudExecTest(unittest.TestCase):
    PORT = 8899

    @classmethod
    def setUpClass(cls):
        cls.proc = _start_server(cls.PORT, {"SABLE_REQUIRE_AUTH": "1"})
        code, reg, headers = req(cls.PORT, "POST", "/api/auth/register",
                                 {"email": "cloud@example.com",
                                  "password": "cloud-pass-12345"})
        assert code == 201, reg
        cls.cookie = {"Cookie": headers["Set-Cookie"].split(";")[0]}

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(timeout=5)

    def test_chat_team_pipeline_blocked_in_cloud(self):
        code, j, _ = req(self.PORT, "POST", "/api/chat",
                         {"message": "اكتب دالة جمع", "team": True},
                         headers=self.cookie)
        self.assertEqual(code, 403, j)
        self.assertEqual(j.get("error_code"), "cloud_exec_disabled", j)

    def test_guest_animatic_and_cgnat_fetch_blocked(self):
        code, _, headers = req(self.PORT, "POST", "/api/auth/guest", {})
        self.assertEqual(code, 200)
        guest = {"Cookie": headers["Set-Cookie"].split(";")[0]}
        code, j, _ = req(self.PORT, "POST", "/api/tools/run",
                         {"name": "sfm_animation", "args": {"op": "template"}},
                         headers=guest)
        plan = j["result"]["result"]
        code, j, _ = req(self.PORT, "POST", "/api/tools/run",
                         {"name": "sfm_animation", "approved": True, "args": {
                             "op": "animatic", "plan": plan, "width": 64,
                             "height": 64, "max_frames": 4}}, headers=guest)
        self.assertEqual(code, 403, j)
        code, j, _ = req(self.PORT, "POST", "/api/web/fetch",
                         {"url": "http://100.100.100.200/latest/meta-data/"},
                         headers=guest)
        self.assertEqual(code, 403, j)
        self.assertEqual(j.get("error_code"), "ssrf_blocked", j)


class LiveStrictApprovalTest(unittest.TestCase):
    PORT = 8900

    @classmethod
    def setUpClass(cls):
        cls.proc = _start_server(cls.PORT, {
            "SABLE_REQUIRE_AUTH": "1",
            "SABLE_REQUIRE_BOUND_APPROVALS": "1",
            "SABLE_ALLOW_EXEC": "1"})
        code, reg, headers = req(cls.PORT, "POST", "/api/auth/register",
                                 {"email": "strict@example.com",
                                  "password": "strict-pass-12345"})
        assert code == 201, reg
        cls.cookie = {"Cookie": headers["Set-Cookie"].split(";")[0]}

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(timeout=5)

    def test_truthy_approved_is_not_approval(self):
        for bad in (1, "false", "yes"):
            code, j, _ = req(self.PORT, "POST", "/api/terminal",
                             {"command": "echo PWNED", "approved": bad},
                             headers=self.cookie)
            self.assertEqual(code, 403, (bad, j))
            code, j, _ = req(self.PORT, "POST", "/api/files/write",
                             {"path": "x.txt", "content": "hi",
                              "approved": bad}, headers=self.cookie)
            self.assertEqual(code, 403, (bad, j))


if __name__ == "__main__":
    unittest.main()
