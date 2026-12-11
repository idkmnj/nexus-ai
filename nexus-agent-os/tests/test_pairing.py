"""Pairing Code lifecycle: waiting/paired/expired/revoked, per-device
disconnect, allowed-folders visibility, tenant isolation, no secrets
at rest or in audit logs."""
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "companion"))

from companion import Executor  # noqa: E402
from nexus_os.bridge import Bridge, build_tenant_registry  # noqa: E402
from nexus_os.dashboard import make_handler  # noqa: E402
from nexus_os.tenants import TenantStore  # noqa: E402


class PairingCodeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = TenantStore(self.root)
        self.bridge = Bridge(self.root)
        self.a = self.store.register("owner-a", "password-a1")
        self.b = self.store.register("owner-b", "password-b1")

    def tearDown(self):
        self.tmp.cleanup()

    def test_lifecycle_waiting_paired_and_folders_visible(self):
        out = self.bridge.create_pairing_code(self.a)
        self.assertEqual(out["state"], "waiting")
        st = self.bridge.device_status(self.a)
        self.assertEqual(st["pairing"]["state"], "waiting")
        self.assertGreater(st["pairing"]["expires_in"], 0)
        # Other tenant sees nothing of A's pairing.
        self.assertIsNone(self.bridge.device_status(self.b)["pairing"])

        paired = self.bridge.pair_device(
            out["code"], "laptop", ["/home/owner/projects", "/tmp/x"])
        self.assertEqual(paired["state"], "paired")
        st = self.bridge.device_status(self.a)
        self.assertEqual(st["pairing"]["state"], "paired")
        self.assertEqual(st["pairing"]["device_name"], "laptop")
        dev = st["devices"][0]
        self.assertEqual(dev["state"], "paired")
        self.assertTrue(dev["online"])  # heartbeat at pair time
        self.assertEqual(dev["allowed_folders"],
                         ["/home/owner/projects", "/tmp/x"])
        self.assertIn("Allow/Deny", st["approval_policy"])
        with self.assertRaises(ValueError):  # single-use
            self.bridge.pair_device(out["code"], "again")

    def test_new_code_revokes_old_and_cancel_revokes(self):
        first = self.bridge.create_pairing_code(self.a)["code"]
        second = self.bridge.create_pairing_code(self.a)["code"]
        with self.assertRaises(ValueError):
            self.bridge.pair_device(first, "stale")
        self.assertEqual(self.bridge.cancel_pairing(self.a)["cancelled"], 1)
        self.assertEqual(self.bridge.device_status(self.a)["pairing"]["state"],
                         "revoked")
        with self.assertRaises(ValueError):
            self.bridge.pair_device(second, "cancelled")

    def test_expired_code_state_and_refusal(self):
        code = self.bridge.create_pairing_code(self.a)["code"]
        data = json.loads(self.bridge._file.read_text())
        for rec in data["pairing"].values():
            rec["expires"] = time.time() - 1
        self.bridge._save(data)
        self.assertEqual(self.bridge.device_status(self.a)["pairing"]["state"],
                         "expired")
        with self.assertRaises(ValueError):
            self.bridge.pair_device(code, "late")

    def test_revoke_one_device_isolated_and_token_dead(self):
        code_a = self.bridge.create_pairing_code(self.a)["code"]
        pa = self.bridge.pair_device(code_a, "a-laptop", ["/tmp/a"])
        code_b = self.bridge.create_pairing_code(self.b)["code"]
        pb = self.bridge.pair_device(code_b, "b-laptop", ["/tmp/b"])
        self.a.set_mode("device")
        # B cannot disconnect A's device by guessing its id.
        self.assertEqual(
            self.bridge.revoke_device(self.b, pa["device_id"])["revoked"], 0)
        self.assertEqual(self.bridge.authenticate_device(pa["device_token"]),
                         self.a.user_id)
        # A disconnects own device: token dies, mode falls back to web,
        # B's device untouched.
        out = self.bridge.revoke_device(self.a, pa["device_id"])
        self.assertEqual(out["revoked"], 1)
        self.assertIsNone(self.bridge.authenticate_device(pa["device_token"]))
        self.assertEqual(self.a.mode, "web")
        self.assertEqual(out["device"]["devices"][0]["state"], "revoked")
        self.assertEqual(self.bridge.authenticate_device(pb["device_token"]),
                         self.b.user_id)

    def test_revoke_all_cancels_waiting_code(self):
        code = self.bridge.create_pairing_code(self.a)["code"]
        paired = self.bridge.pair_device(
            self.bridge.create_pairing_code(self.a)["code"], "lap")
        waiting = self.bridge.create_pairing_code(self.a)["code"]
        self.assertEqual(self.bridge.revoke_devices(self.a), 1)
        self.assertIsNone(
            self.bridge.authenticate_device(paired["device_token"]))
        self.assertEqual(self.bridge.device_status(self.a)["pairing"]["state"],
                         "revoked")
        with self.assertRaises(ValueError):
            self.bridge.pair_device(waiting, "x")
        self.assertNotEqual(code, waiting)

    def test_no_plaintext_secrets_at_rest_or_audit(self):
        code = self.bridge.create_pairing_code(self.a)["code"]
        paired = self.bridge.pair_device(code, "lap", ["/tmp/a"])
        bridge_file = self.bridge._file.read_text()
        audit = (self.a.dir / "audit.jsonl").read_text()
        for secret in (code, paired["device_token"]):
            self.assertNotIn(secret, bridge_file)
            self.assertNotIn(secret, audit)
        status = json.dumps(self.bridge.device_status(self.a))
        self.assertNotIn(paired["device_token"], status)
        self.assertNotIn(code, status)

    def test_http_e2e_pair_execute_deny_revoke(self):
        server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            make_handler(None, None, None, tenants=self.store,
                         bridge=self.bridge))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_address[1]}"

        def call(path, data=None, token=None):
            req = urllib.request.Request(
                base + path,
                data=json.dumps(data).encode() if data is not None else None,
                headers={"Content-Type": "application/json",
                         **({"Authorization": f"Bearer {token}"}
                            if token else {})},
                method="POST" if data is not None else "GET")
            try:
                with urllib.request.urlopen(req, timeout=10) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                return e.code, json.loads(e.read())

        try:
            session = self.store.login("owner-a", "password-a1")
            _, made = call("/api/pair", {}, token=session)
            self.assertEqual(made["state"], "waiting")
            _, state = call("/api/state", token=session)
            self.assertEqual(state["device"]["pairing"]["state"], "waiting")

            device_dir = self.root / "device-home"
            _, paired = call("/api/companion/pair",
                             {"code": made["code"], "device_name": "phone-pc",
                              "allowed_folders": [str(device_dir)]})
            token = paired["device_token"]
            _, state = call("/api/state", token=session)
            self.assertEqual(state["device"]["pairing"]["state"], "paired")
            self.assertEqual(state["device"]["devices"][0]["allowed_folders"],
                             [str(device_dir)])

            # Real companion executor behind HTTP poll/result; first
            # command Allow, second Deny (local approval gate).
            decisions = iter([True, False])
            executor = Executor([str(device_dir)],
                                approve=lambda desc: next(decisions))
            stop = threading.Event()

            def companion_loop():
                while not stop.is_set():
                    _, poll = call("/api/companion/poll?wait=2", token=token)
                    cmd = poll.get("command")
                    if cmd:
                        try:
                            out, ok = executor.run(cmd), True
                        except Exception as e:  # noqa: BLE001
                            out, ok = str(e), False
                        call("/api/companion/result",
                             {"id": cmd["id"], "ok": ok, "output": out},
                             token=token)

            thread = threading.Thread(target=companion_loop, daemon=True)
            thread.start()
            try:
                self.a.set_mode("device")
                reg = build_tenant_registry(self.a, self.bridge)
                self.assertIn("Wrote", reg.call(
                    "file_write", {"path": "ok.txt", "content": "allowed"}))
                self.assertEqual((device_dir / "ok.txt").read_text(),
                                 "allowed")
                denied = reg.call(
                    "file_write", {"path": "no.txt", "content": "denied"})
                self.assertIn("DENIED", denied)
                self.assertFalse((device_dir / "no.txt").exists())
            finally:
                stop.set()
                thread.join(timeout=5)

            # Disconnect from dashboard: device token immediately dead.
            _, out = call("/api/devices/revoke",
                          {"device_id": paired["device_id"]}, token=session)
            self.assertEqual(out["revoked"], 1)
            self.assertEqual(call("/api/companion/poll?wait=0",
                                  token=token)[0], 401)
            _, state = call("/api/state", token=session)
            self.assertEqual(state["device"]["devices"][0]["state"],
                             "revoked")
            self.assertFalse(state["device"]["online"])
        finally:
            server.shutdown()


if __name__ == "__main__":
    unittest.main()
