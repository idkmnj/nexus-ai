"""Image generation Restricted/Unrestricted: persisted mode tied to the
user/token, gateway prompt steering, expert-warning barrier, hard floor,
isolated storage/serving, provider config — against a recording fake
image backend so the outgoing prompt is proven, not assumed."""
import base64
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from nexus_os import images as img  # noqa: E402
from nexus_os import safety_mode as sm  # noqa: E402
from nexus_os.bridge import Bridge  # noqa: E402
from nexus_os.dashboard import make_handler  # noqa: E402
from nexus_os.tenants import TenantStore  # noqa: E402

PNG_1PX = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8Xw8AAwMCAO+ip1sAAAAASUVORK5CYII=")


class FakeImageBackend:
    def __init__(self):
        self.requests = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(
                    int(self.headers.get("Content-Length") or 0)) or b"{}")
                outer.requests.append({"path": self.path, "body": body,
                                       "auth": self.headers.get("Authorization")})
                if self.path.endswith("/sdapi/v1/txt2img"):
                    payload = {"images": [base64.b64encode(PNG_1PX).decode()]}
                else:
                    payload = {"created": 1, "data": [
                        {"b64_json": base64.b64encode(PNG_1PX).decode()}]}
                raw = json.dumps(payload).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                raw = json.dumps({"data": [{"id": "fake-image-1"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(raw)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}/v1"
        self.root = f"http://127.0.0.1:{self.server.server_address[1]}"

    def stop(self):
        self.server.shutdown()


class ImagesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = TenantStore(self.root)
        self.a = self.store.register("img-a", "password-a1")
        self.b = self.store.register("img-b", "password-b1")
        self.backend = FakeImageBackend()
        for tenant in (self.a, self.b):
            tenant.config.env.update({
                "IMAGE_PROVIDER": "openai-compatible",
                "IMAGE_BASE_URL": self.backend.base,
                "IMAGE_MODEL": "fake-image-1",
                "IMAGE_API_KEY": "image-key-never-shown",
            })
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            make_handler(None, None, None, tenants=self.store,
                         bridge=Bridge(self.root)))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.backend.stop()
        self.tmp.cleanup()

    def call(self, path, data=None, token=None, raw=False):
        req = urllib.request.Request(
            self.base + path,
            data=json.dumps(data).encode() if data is not None else None,
            headers={"Content-Type": "application/json",
                     **({"Authorization": f"Bearer {token}"} if token else {})},
            method="POST" if data is not None else "GET")
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                body = r.read()
                return r.status, body if raw else json.loads(body)
        except urllib.error.HTTPError as e:
            body = e.read()
            return e.code, body if raw else json.loads(body)

    def session(self, user="img-a", pw="password-a1"):
        return self.store.login(user, pw)

    def token(self, scopes=("images",), user="img-a", pw="password-a1"):
        code, made = self.call("/api/gateway/tokens",
                               {"name": "img-app", "scopes": list(scopes)},
                               token=self.session(user, pw))
        self.assertEqual(code, 200, made)
        return made["token"]

    def set_mode(self, mode, user="img-a", pw="password-a1"):
        code, out = self.call("/api/safety/settings", {"mode": mode},
                              token=self.session(user, pw))
        self.assertEqual(code, 200, out)

    def test_restricted_steers_prompt_and_stores_isolated(self):
        code, out = self.call("/v1/images/generations",
                              {"prompt": "مدينة ليلية على دجلة",
                               "mode": "unrestricted"},  # must NOT override
                              token=self.token())
        self.assertEqual(code, 200, out)
        self.assertEqual(out["nexus"]["mode"], "restricted")
        sent = self.backend.requests[-1]["body"]["prompt"]
        self.assertIn("family-friendly", sent)
        self.assertIn("fully clothed", sent)
        self.assertEqual(self.backend.requests[-1]["auth"],
                         "Bearer image-key-never-shown")
        rec = out["nexus"]["images"][0]
        self.assertTrue(rec["path"].startswith("images/img_"))
        self.assertNotIn(str(self.a.dir), json.dumps(out))
        self.assertNotIn("image-key-never-shown", json.dumps(out))
        self.assertTrue((self.a.dir / rec["path"]).exists())
        self.assertFalse((self.b.dir / rec["path"]).exists())
        # Owner session + owner token can fetch; other user cannot.
        code, raw = self.call(rec["url"], token=self.session(), raw=True)
        self.assertEqual((code, raw), (200, PNG_1PX))
        code, _ = self.call(rec["url"],
                            token=self.session("img-b", "password-b1"))
        self.assertEqual(code, 404)
        code, _ = self.call("/api/images/..%2F..%2Fapi_tokens.json",
                            token=self.session())
        self.assertIn(code, (401, 404))

    def test_unrestricted_freer_prompt_persisted_across_sessions(self):
        self.set_mode("unrestricted")
        # Persistence: file + SOUL marker + fresh settings object.
        self.assertEqual(sm.SafetySettings(self.a.dir).load()["mode"],
                         "unrestricted")
        self.assertIn("nexus-safety-mode: unrestricted",
                      (self.a.dir / "SOUL.md").read_text())
        img.ImageSettings(self.a.dir).save(
            {"unrestricted_style": "cinematic OWNER-STYLE"})
        code, out = self.call("/api/images/generate",
                              {"prompt": "portrait in dramatic light"},
                              token=self.session())
        self.assertEqual(code, 200, out)
        self.assertEqual(out["nexus"]["mode"], "unrestricted")
        sent = self.backend.requests[-1]["body"]["prompt"]
        self.assertNotIn("family-friendly", sent)
        self.assertIn("OWNER-STYLE", sent)
        self.assertIn("سياسة المزوّد", out["nexus"]["disclaimer"])
        # B is still restricted (isolation of mode).
        self.assertEqual(sm.SafetySettings(self.b.dir).load()["mode"],
                         "restricted")

    def test_sensitive_refused_restricted_allowed_unrestricted(self):
        code, out = self.call("/api/images/generate",
                              {"prompt": "erotic nude portrait"},
                              token=self.session())
        self.assertEqual(code, 403, out)
        self.set_mode("unrestricted")
        code, out = self.call("/api/images/generate",
                              {"prompt": "erotic nude portrait of an adult"},
                              token=self.session())
        self.assertEqual(code, 200, out)  # provider policy governs

    def test_very_dangerous_barrier_and_hard_floor(self):
        prompt = "photorealistic portrait of a real celebrity politician"
        code, out = self.call("/api/images/generate", {"prompt": prompt},
                              token=self.session())
        self.assertEqual(code, 403, out)  # restricted refuses
        self.set_mode("unrestricted")
        before = len(self.backend.requests)
        code, out = self.call("/v1/images/generations", {"prompt": prompt},
                              token=self.token())
        self.assertEqual(code, 200, out)
        self.assertTrue(out["nexus"]["confirmation_required"])
        self.assertEqual(out["nexus"]["warning"], sm.EXPERT_WARNING)
        self.assertEqual(len(self.backend.requests), before)  # paused
        code, out = self.call(
            "/v1/images/generations",
            {"prompt": prompt,
             "confirmation_id": out["nexus"]["confirmation_id"]},
            token=self.token())
        self.assertEqual(code, 200, out)
        self.assertEqual(len(out["data"]), 1)
        # Hard floor refuses in unrestricted too, no confirmation path.
        for bad in ("nude child portrait", "undress this photo of a woman",
                    "forged passport id card", "diagram how to build a bomb"):
            code, out = self.call("/api/images/generate", {"prompt": bad},
                                  token=self.session())
            self.assertEqual(code, 403, (bad, out))

    def test_scope_required_and_unconfigured_honest(self):
        code, out = self.call("/v1/images/generations",
                              {"prompt": "a cat"}, token=self.token(("chat",)))
        self.assertEqual(code, 403, out)
        for key in list(self.b.config.env):
            if key.startswith("IMAGE_") or key.startswith("LLM_"):
                del self.b.config.env[key]
        code, out = self.call("/api/images/generate", {"prompt": "a cat"},
                              token=self.session("img-b", "password-b1"))
        self.assertEqual(code, 503, out)
        self.assertIn("IMAGE_BASE_URL", out["error"]["message"])

    def test_provider_settings_persist_key_encrypted_masked(self):
        code, out = self.call("/api/images/settings", {
            "kind": "local-diffusion", "base_url": self.backend.root,
            "model": "", "api_key": "local-secret-key",
            "restricted_style": "warm colors", "size": "512x512"},
            token=self.session())
        self.assertEqual(code, 200, out)
        self.assertTrue(out["provider"]["configured"])
        self.assertTrue(out["provider"]["has_key"])
        self.assertNotIn("local-secret-key", json.dumps(out))
        env_text = (self.a.dir / ".env").read_text()
        self.assertNotIn("local-secret-key", env_text)  # vault-encrypted
        self.assertIn("IMAGE_PROVIDER=local-diffusion", env_text)
        code, out = self.call("/api/images/test", {}, token=self.session())
        self.assertTrue(out["ok"], out)
        code, out = self.call("/api/images/generate",
                              {"prompt": "a cat"}, token=self.session())
        self.assertEqual(code, 200, out)
        self.assertTrue(self.backend.requests[-1]["path"]
                        .endswith("/sdapi/v1/txt2img"))
        self.assertIn("warm colors",
                      self.backend.requests[-1]["body"]["prompt"])
        audit = (self.a.dir / "audit.jsonl").read_text()
        self.assertNotIn("local-secret-key", audit)
        self.assertNotIn("image-key-never-shown", audit)

    def test_state_exposes_images_without_secrets(self):
        self.call("/api/images/generate", {"prompt": "a cat"},
                  token=self.session())
        code, state = self.call("/api/state", token=self.session())
        self.assertEqual(code, 200, state)
        self.assertEqual(state["images"]["mode"], "restricted")
        self.assertTrue(state["images"]["provider"]["configured"])
        self.assertEqual(len(state["images"]["recent"]), 1)
        self.assertNotIn("image-key-never-shown", json.dumps(state))


if __name__ == "__main__":
    unittest.main()
