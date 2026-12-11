"""Public deployment readiness: health probe, closed registration,
production guards, deploy artifacts present."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from nexus_os import Agent, Config, CronScheduler, Profile, build_registry  # noqa: E402
from nexus_os import provider_settings as ps  # noqa: E402
from nexus_os.bridge import Bridge  # noqa: E402
from nexus_os.dashboard import make_handler  # noqa: E402
from nexus_os.tenants import TenantStore  # noqa: E402


class DeployTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.config = Config(root)
        self.profile = Profile(root, "default")
        self.agent = Agent(ps.provider_for_slot(self.config, "main"),
                           build_registry(self.profile.workspace),
                           memory=self.profile.memory,
                           skills=self.profile.skills)
        self.tenants, self.bridge = TenantStore(root), Bridge(root)
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(
            self.agent, self.profile,
            CronScheduler(self.profile.dir / "cron.json"),
            config=self.config, tenants=self.tenants, bridge=self.bridge))
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown()
        self.tmp.cleanup()

    def _post(self, path, data):
        req = urllib.request.Request(
            self.base + path, data=json.dumps(data).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def test_healthz_public_and_leaks_nothing(self):
        with urllib.request.urlopen(self.base + "/healthz", timeout=10) as r:
            body = json.loads(r.read())
        self.assertEqual(body, {"status": "ok", "service": "nexus-agent-os"})

    def test_registration_can_be_closed_by_operator(self):
        with mock.patch.dict(os.environ, {"NEXUS_ALLOW_REGISTRATION": "0"}):
            code, body = self._post("/api/auth/register",
                                    {"username": "newuser",
                                     "password": "new-pass-123"})
        self.assertEqual(code, 403)
        self.assertIn("closed", body["error"])
        # Login path is not blocked by the registration gate.
        self.tenants.register("olduser", "old-pass-123")
        with mock.patch.dict(os.environ, {"NEXUS_ALLOW_REGISTRATION": "0"}):
            code, _ = self._post("/api/auth/login",
                                 {"username": "olduser",
                                  "password": "old-pass-123"})
        self.assertEqual(code, 200)

    def test_production_refuses_single_and_missing_master_key(self):
        env = {**os.environ, "NEXUS_ENV": "production"}
        env.pop("NEXUS_MASTER_KEY", None)
        env.pop("NEXUS_MASTER_KEY_FILE", None)
        r = subprocess.run([sys.executable, "run.py", "--web", "--single"],
                           cwd=ROOT, env=env, capture_output=True, text=True,
                           timeout=60)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("refuses --single", r.stderr + r.stdout)
        r = subprocess.run([sys.executable, "run.py", "--web"],
                           cwd=ROOT, env=env, capture_output=True, text=True,
                           timeout=60)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("NEXUS_MASTER_KEY", r.stderr + r.stdout)

    def test_deploy_artifacts_present(self):
        for rel in ("DEPLOY.md", "Dockerfile", "docker-compose.yml",
                    ".env.production.example", "deploy/Caddyfile",
                    "deploy/nginx.conf.example",
                    "deploy/nexus-agent.service", "scripts/backup.sh"):
            self.assertTrue((ROOT / rel).exists(), rel)
        # Secrets/user data excluded from image + repo.
        self.assertIn("users/", (ROOT / ".dockerignore").read_text())
        self.assertIn(".env", (ROOT / ".gitignore").read_text())


if __name__ == "__main__":
    unittest.main()
