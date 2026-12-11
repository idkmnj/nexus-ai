"""Keep-alive watchdog: crash/hang auto-restart, state preserved,
clean stop, plus the 137-audit security fixes."""
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from nexus_os.watchdog import Supervisor, read_status  # noqa: E402
from nexus_os.security import redact, ssrf_block_reason  # noqa: E402


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_health(port, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/healthz", timeout=2) as r:
                if r.status == 200:
                    return True
        except Exception:
            time.sleep(0.25)
    return False


class WatchdogUnitTest(unittest.TestCase):
    def test_hung_child_is_restarted(self):
        # Child stays alive but never answers /healthz -> terminated
        # and restarted by the supervisor.
        port = free_port()
        sup = Supervisor(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            health_url=f"http://127.0.0.1:{port}/healthz",
            health_grace=0.5, health_interval=0.3,
            unhealthy_threshold=2, backoff_initial=0.2,
            log=lambda *a, **k: None)
        t = threading.Thread(target=sup.run, daemon=True)
        t.start()
        try:
            deadline = time.time() + 15
            while time.time() < deadline and not (
                    sup.restarts >= 1 and sup.child is not None
                    and sup.child.poll() is None):
                time.sleep(0.2)
            self.assertGreaterEqual(sup.restarts, 1)
            self.assertIsNotNone(sup.child)
            self.assertIsNone(sup.child.poll())  # new child running
        finally:
            sup.stop()
            t.join(timeout=10)
        self.assertFalse(t.is_alive())

    def test_crashing_child_restarts_with_backoff(self):
        sup = Supervisor(
            [sys.executable, "-c", "raise SystemExit(3)"],
            backoff_initial=0.2, backoff_max=0.4,
            log=lambda *a, **k: None)
        t = threading.Thread(target=sup.run, daemon=True)
        t.start()
        try:
            deadline = time.time() + 15
            while time.time() < deadline and sup.restarts < 2:
                time.sleep(0.2)
            self.assertGreaterEqual(sup.restarts, 2)
            self.assertEqual(sup.last_exit_code, 3)
        finally:
            sup.stop()
            t.join(timeout=10)


class WatchdogServerE2ETest(unittest.TestCase):
    """Real run.py --web in an isolated copy: kill the server child,
    watchdog brings it back, on-disk state/settings survive."""

    def test_kill_child_restarts_and_preserves_state(self):
        tmp = Path(tempfile.mkdtemp(prefix="nexus-wd-"))
        proc = None
        try:
            app = tmp / "app"
            shutil.copytree(
                ROOT, app,
                ignore=shutil.ignore_patterns(
                    "__pycache__", "users", "profiles", ".env"))
            marker = "WATCHDOG-STATE-MARKER-137"
            memdir = app / "profiles" / "default"
            memdir.mkdir(parents=True)
            (memdir / "MEMORY.md").write_text(marker, encoding="utf-8")
            port = free_port()
            env = {**os.environ, "PYTHONUNBUFFERED": "1"}
            env.pop("NEXUS_WATCHDOG_CHILD", None)
            env.pop("NEXUS_NO_WATCHDOG", None)
            proc = subprocess.Popen(
                [sys.executable, "run.py", "--web", "--single",
                 "--port", str(port)],
                cwd=app, env=env,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True)
            self.assertTrue(wait_health(port), "server never came up")
            status_path = memdir / "watchdog.json"
            status = read_status(status_path)
            child1 = status["child_pid"]
            self.assertTrue(child1)
            self.assertEqual(status["supervisor_pid"], proc.pid)

            # Hard-kill the server child: watchdog must revive it fast.
            os.kill(child1, signal.SIGKILL)
            deadline = time.time() + 20
            child2 = None
            while time.time() < deadline:
                st = read_status(status_path)
                if st.get("child_pid") and st["child_pid"] != child1 \
                        and wait_health(port, timeout=2):
                    child2 = st["child_pid"]
                    break
                time.sleep(0.3)
            self.assertIsNotNone(child2, "watchdog did not restart child")
            self.assertGreaterEqual(read_status(status_path)["restarts"], 1)

            # State preserved across the restart (served from disk).
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/state", timeout=5) as r:
                state = json.loads(r.read().decode())
            self.assertIn(marker, state["memory"])
            self.assertGreaterEqual(state["watchdog"]["restarts"], 1)
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/watchdog/status",
                    timeout=5) as r:
                wd = json.loads(r.read().decode())
            self.assertTrue(wd["supervisor_alive"])

            # Clean stop: SIGTERM to supervisor kills child too.
            proc.send_signal(signal.SIGTERM)
            proc.wait(timeout=15)
            proc.stdout.close()
            self.assertFalse(wait_health(port, timeout=3))
            proc = None
        finally:
            if proc is not None:
                proc.kill()
                proc.wait(timeout=10)
            shutil.rmtree(tmp, ignore_errors=True)


class Audit137SecurityTest(unittest.TestCase):
    def test_ssrf_localhost_name_obeys_private_policy(self):
        old = os.environ.get("NEXUS_BLOCK_PRIVATE_URLS")
        os.environ["NEXUS_BLOCK_PRIVATE_URLS"] = "1"
        try:
            self.assertIsNotNone(ssrf_block_reason("http://localhost:8765/"))
            self.assertIsNotNone(
                ssrf_block_reason("http://foo.localhost/"))
            self.assertIsNotNone(ssrf_block_reason("http://10.0.0.5/"))
            self.assertIsNotNone(
                ssrf_block_reason("http://169.254.169.254/latest/"))
        finally:
            if old is None:
                os.environ.pop("NEXUS_BLOCK_PRIVATE_URLS", None)
            else:
                os.environ["NEXUS_BLOCK_PRIVATE_URLS"] = old
        # Without the policy, local models on loopback stay allowed.
        self.assertIsNone(ssrf_block_reason("http://127.0.0.1:11434/v1"))

    def test_redact_discord_and_whatsapp_tokens(self):
        discord = "a" * 24 + "." + "b" * 6 + "." + "c" * 28
        self.assertNotIn(discord, redact(f"token {discord}"))
        wa = "EAA" + "x" * 30
        self.assertNotIn(wa, redact(f"wa {wa}"))

    def test_tenant_registry_concurrent_sessions(self):
        # Concurrent register/login/logout must not corrupt the
        # registry or resurrect revoked sessions (registry lock).
        from nexus_os.tenants import TenantStore
        tmp = Path(tempfile.mkdtemp(prefix="nexus-tenants-"))
        try:
            store = TenantStore(tmp)
            errors = []

            def work(i):
                try:
                    store.register(f"user{i}", "password-123")
                    tok = store.login(f"user{i}", "password-123",
                                      ip=f"10.0.0.{i}")
                    assert store.authenticate(tok) is not None
                    store.logout(tok)
                    assert store.authenticate(tok) is None
                except Exception as e:  # noqa: BLE001
                    errors.append(e)

            threads = [threading.Thread(target=work, args=(i,))
                       for i in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=60)
            self.assertEqual(errors, [])
            data = json.loads(
                (tmp / "users" / "_registry.json").read_text())
            self.assertEqual(len(data["users"]), 8)
            self.assertEqual(data["sessions"], {})
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_login_limiter_is_per_ip(self):
        # Failures from one IP must not lock the user out everywhere.
        from nexus_os.tenants import TenantStore
        tmp = Path(tempfile.mkdtemp(prefix="nexus-login-"))
        try:
            store = TenantStore(tmp)
            store.register("alice", "password-123")
            for _ in range(10):
                with self.assertRaises(ValueError):
                    store.login("alice", "wrong-password", ip="1.2.3.4")
            with self.assertRaises(ValueError):
                store.login("alice", "password-123", ip="1.2.3.4")
            tok = store.login("alice", "password-123", ip="5.6.7.8")
            self.assertTrue(tok)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
