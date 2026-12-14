"""GitHub batch 2 + unified registry: real binaries, real runs, gates.
Run: python3 -m unittest tests.test_github_batch2 -v  (from backend/)"""
import base64
import struct
import sys
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from modules import github_batch2 as gb
from modules import github_tools as gt

USER = "u_test"


def run(tool, **args):
    return gb.run(USER, {"approved": True, "tool": tool, "args": args})["result"]


def make_png(w=64, h=64, rgb=(79, 131, 255)):
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))

    def chunk(t, d):
        return (struct.pack(">I", len(d)) + t + d
                + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF))

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"tEXt", b"Comment\x00" + b"x" * 500)
            + chunk(b"IDAT", zlib.compress(raw, 0)) + chunk(b"IEND", b""))


class TestGates(unittest.TestCase):
    def test_no_approval_no_run_no_auto_allow(self):
        with self.assertRaises(PermissionError):
            gb.run(USER, {"tool": "ruff", "args": {"op": "version"}})
        with self.assertRaises(PermissionError):
            gt.run(USER, {"approved": "yes", "tool": "ruff", "args": {}})

    def test_guest_and_unknown_refused(self):
        with self.assertRaises(PermissionError):
            gb.run("g_guest", {"approved": True, "tool": "ruff", "args": {}})
        with self.assertRaises(ValueError):
            run("nuclei", op="version")
        with self.assertRaises(ValueError):
            run("ruff", op="run_anything")


class TestStatusRegistry(unittest.TestCase):
    def test_sixteen_present_licensed_hashes(self):
        st = gb.status()
        self.assertEqual(len(st["tools"]), 16)
        self.assertFalse(st["rules"]["auto_allow"])
        self.assertFalse(st["rules"]["keys_required"])
        for t in st["tools"]:
            self.assertTrue(t["present"], t["name"])
            self.assertTrue(t["license"], t["name"])
            self.assertEqual(len(t["asset_sha256"]), 64, t["name"])
        for name, checks in gb.verify_hashes().items():
            self.assertTrue(all(checks.values()), (name, checks))

    def test_unified_registry_all_domains(self):
        st = gt.status()
        self.assertEqual(st["total"], 62)  # batches 1-7 + 5 adapters
        self.assertEqual(st["present"], st["total"])  # after installer/deploy sync
        for dom in ("programming", "data", "security", "design", "media",
                    "web", "writing", "protection", "diagrams", "speech",
                    "games", "documents", "search"):
            self.assertIn(dom, st["domains"])
        self.assertFalse(st["rules"]["auto_allow"])
        self.assertTrue(st["rules"]["auto_linked"])

    def test_intent_suggests_never_runs(self):
        hit = gt.intent_for("شغّل ruff على كودي")
        self.assertEqual(hit["tool"], "ruff")
        self.assertTrue(hit["approval_required"])
        self.assertIsNone(gt.intent_for("مرحبا كيفك اليوم"))


class TestOps(unittest.TestCase):
    def test_versions(self):
        for name in gb.TOOLS:
            r = run(name, op="version")
            self.assertEqual(r["exit_code"], 0, name)
            self.assertTrue(r["version"], name)

    def test_ruff_and_ripgrep_and_jq(self):
        r = run("ruff", op="lint_python", code="import os\nx = 1\n")
        self.assertIn("F401", {f["code"] for f in r["findings"]})
        r = run("ripgrep", op="search_text", pattern="sable",
                text="hello\nsable agent\nbye\n")
        self.assertEqual(r["match_count"], 1)
        self.assertEqual(r["matches"][0]["line"], 2)
        r = run("jq", op="query", expr=".agents | max", json='{"agents":[1,9,5]}')
        self.assertEqual(r["value"], 9)
        with self.assertRaises(ValueError):
            run("jq", op="query", expr="env.HOME", json="{}")

    def test_typst_pastel_d2(self):
        r = run("typst", op="compile_svg", source="= Sable\nHello $x^2$.")
        self.assertEqual(r["exit_code"], 0)
        self.assertIn("<svg", r["svg"])
        with self.assertRaises(ValueError):
            run("typst", op="compile_svg", source='#import "x.typ": *')
        r = run("pastel", op="color", value="#4f83ff")
        self.assertEqual(r["hex"], "#4f83ff")
        self.assertEqual(r["rgb"], "rgb(79, 131, 255)")
        r = run("d2", op="diagram_svg", source="user -> sable: ask\n")
        self.assertIn("<svg", r["svg"])

    def test_media(self):
        png = make_png()
        r = run("oxipng", op="optimize_png",
                png_base64=base64.b64encode(png).decode())
        self.assertLess(r["output_bytes"], r["input_bytes"])
        r = run("resvg", op="svg_to_png", width=200,
                svg='<svg xmlns="http://www.w3.org/2000/svg" width="100" '
                    'height="50"><rect width="100" height="50" fill="#4f83ff"/></svg>')
        self.assertEqual((r["width"], r["height"]), (200, 100))
        with self.assertRaises(ValueError):
            run("resvg", op="svg_to_png",
                svg='<svg xmlns="http://www.w3.org/2000/svg">'
                    '<image href="https://example.com/x.png"/></svg>')

    def test_web_and_writing(self):
        r = run("zola", op="build_site", title="Sable",
                markdown="# Hello\nIraq engineering.")
        self.assertIn("Iraq engineering", r["index_html"])
        r = run("xh", op="offline_request", method="POST",
                url="https://api.example.com/v1/chat",
                json_fields={"model": "sable"})
        self.assertEqual(r["exit_code"], 0)
        self.assertIn("POST /v1/chat", r["request_preview"])
        self.assertFalse(r["network_used"])
        r = run("vale", op="lint_text", text="This is very basically a TODO.\n")
        self.assertGreaterEqual(r["alert_count"], 2)

    def test_protection(self):
        r = run("minisign", op="sign_verify", text="sable release")
        self.assertTrue(r["verified"])
        self.assertIn("minisign", r["signature_file"])
        r = run("restic", op="backup_text", text="note",
                password="test-password-123")
        self.assertTrue(r["snapshot_id"])
        self.assertTrue(r["ephemeral"])
        r = run("syft", op="sbom_files",
                files={"requirements.txt": "requests==2.32.0\n"})
        self.assertEqual(r["packages"][0]["name"], "requests")

    def test_piper_female_and_godot(self):
        r = run("piper", op="speak_female", text="Hello, I am Sable.")
        self.assertEqual(r["exit_code"], 0)
        self.assertGreater(r["wav_bytes"], 10000)
        self.assertGreater(r["duration_seconds"], 0.5)
        with self.assertRaises(ValueError):
            run("piper", op="speak_female", text="مرحبا أنا سيبل")
        r = run("godot", op="check_script",
                code='extends Node\n\nfunc _ready() -> void:\n\tprint("sable")\n')
        self.assertTrue(r["ok"], r["output"])
        r = run("godot", op="check_script", code="extends Node\nfunc broken(:\n")
        self.assertFalse(r["ok"])


if __name__ == "__main__":
    unittest.main()
