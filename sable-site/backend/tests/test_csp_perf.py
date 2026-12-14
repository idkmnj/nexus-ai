"""CSP inline-script hashes + cache headers + memory batch perf paths.

Regression: script-src 'self' silently blocked every inline <script> of
the single-file hermes-classic UI (dead page), and _send emitted two
Cache-Control headers ("no-store" + "no-cache") so ETag/304 never applied.
Run: python3 -m unittest tests.test_csp_perf -v  (from backend/)
"""
import base64, hashlib, json, os, subprocess, sys, tempfile, time
import unittest, urllib.request, urllib.error
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
import server  # noqa: E402
from modules import db, memory, security  # noqa: E402


def sha(body: bytes) -> str:
    return "'sha256-" + base64.b64encode(hashlib.sha256(body).digest()).decode() + "'"


class CspHashTest(unittest.TestCase):
    def test_inline_scripts_hashed_no_unsafe_inline(self):
        html = b"<script>var a=1;</script><p>x</p><script>var b=2;</script>"
        csp = server._csp_for_html(html)
        self.assertIn(sha(b"var a=1;"), csp)
        self.assertIn(sha(b"var b=2;"), csp)
        script_src = csp.split(";")[1]
        self.assertNotIn("unsafe-inline", script_src)
        self.assertNotIn("unsafe-eval", csp)

    def test_external_and_empty_scripts_not_hashed(self):
        html = b'<script src="app.js"></script><script>  </script>'
        csp = server._csp_for_html(html)
        self.assertNotIn("sha256-", csp)

    def test_hash_tracks_content_change(self):
        self.assertNotEqual(server._csp_for_html(b"<script>a()</script>"),
                            server._csp_for_html(b"<script>b()</script>"))


class MemoryBatchTest(unittest.TestCase):
    def setUp(self):
        tmp = Path(tempfile.mkdtemp(prefix="sable-csp-test-"))
        security.init_secret(tmp)  # memory is sealed per user at rest
        db.init(tmp)

    def test_consolidate_counts_and_promotes(self):
        db.execute_many(
            "INSERT INTO memory_items(user_id,title,content,tags,layer,"
            "importance,created_at,updated_at) VALUES('u','t','c','','working',1,'','')",
            [()] * 30)
        self.assertEqual(memory.consolidate("u"),
                         {"promoted_working_to_episodic": 30})
        self.assertEqual(memory.consolidate("u"),
                         {"promoted_working_to_episodic": 0})
        self.assertEqual(memory.layer_counts("u")["episodic"], 30)

    def test_import_batch_clamps_and_skips_blank(self):
        items = [{"title": "t" * 300, "content": " c ", "layer": "bogus",
                  "importance": 99},
                 {"content": "   "}, "junk",
                 {"title": "ok", "content": "fact", "layer": "working"}]
        self.assertEqual(memory.import_memory(
            "u", {"approved": True, "items": items}), {"imported": 2})
        rows = memory.list_memory("u")
        self.assertEqual(len(rows), 2)
        big = [r for r in rows if r["content"] == "c"][0]
        self.assertEqual(len(big["title"]), 120)
        self.assertEqual(big["layer"], "semantic")
        self.assertEqual(big["importance"], 5)


class HttpHeadersTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="sable-csp-http-")
        import socket
        s = socket.socket(); s.bind(("127.0.0.1", 0))
        cls.port = s.getsockname()[1]; s.close()
        front = Path(cls.tmp, "frontend"); front.mkdir()
        (front / "index.html").write_text(
            "<html><head><title>t</title></head><body>"
            "<script>window.__x=1;</script></body></html>")
        env = {**os.environ, "SABLE_DATA_DIR": f"{cls.tmp}/data",
               "SABLE_WORKSPACE": f"{cls.tmp}/ws",
               "SABLE_FRONTEND_DIR": str(front),
               "OLLAMA_HOST": "http://127.0.0.1:9"}
        cls.proc = subprocess.Popen(
            [sys.executable, str(BACKEND / "server.py"),
             "--port", str(cls.port)], env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        for _ in range(50):
            try:
                cls.get("/api/health"); break
            except Exception:
                time.sleep(0.2)
        else:
            raise RuntimeError("server did not start")

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate(); cls.proc.wait(timeout=5)

    @classmethod
    def get(cls, path, headers=None):
        r = urllib.request.Request(f"http://127.0.0.1:{cls.port}{path}",
                                   headers=headers or {})
        try:
            with urllib.request.urlopen(r, timeout=10) as resp:
                return resp.status, resp.read(), resp.headers
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.headers

    def test_html_csp_hash_and_single_cache_control(self):
        status, _, h = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn(sha(b"window.__x=1;"), h["Content-Security-Policy"])
        self.assertEqual(h.get_all("Cache-Control"), ["no-cache"])
        status, body, h2 = self.get("/", {"If-None-Match": h["ETag"]})
        self.assertEqual(status, 304)
        self.assertEqual(body, b"")
        self.assertEqual(h2.get_all("Cache-Control"), ["no-cache"])

    def test_api_keeps_no_store_and_plain_csp(self):
        status, _, h = self.get("/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(h.get_all("Cache-Control"), ["no-store"])
        self.assertNotIn("sha256-", h["Content-Security-Policy"])


if __name__ == "__main__":
    unittest.main()
