"""GitHub batches 4-7 (24 tools) + registry (2026-12-14 until 21:00).
Run: python3 -m unittest tests.test_github_batches4567 -v (from backend/)"""
import base64
import json
import sqlite3
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from modules import github_batches4567 as gb
from modules import github_tools as gt

USER = "u_test"


def run(tool, **args):
    return gb.run(USER, {"approved": True, "tool": tool,
                         "args": args})["result"]


def png_bytes():
    def chunk(t, d):
        return (struct.pack(">I", len(d)) + t + d
                + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF))
    raw = b"".join(b"\x00" + b"\xff\x00\x00" * 8 for _ in range(8))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


class TestGatesRegistry(unittest.TestCase):
    def test_no_approval_guest_unknown(self):
        with self.assertRaises(PermissionError):
            gb.run(USER, {"tool": "bat", "args": {"op": "version"}})
        with self.assertRaises(PermissionError):
            gb.run("g_x", {"approved": True, "tool": "bat", "args": {}})
        with self.assertRaises(ValueError):
            run("nuclei", op="version")
        with self.assertRaises(ValueError):
            run("bat", op="run_anything")

    def test_24_present_licensed_hashes_no_duplicates(self):
        st = gb.status()
        self.assertEqual(len(st["tools"]), 24)
        for b in (4, 5, 6, 7):
            self.assertEqual(len(gb.status(b)["tools"]), 6)
        for t in st["tools"]:
            self.assertTrue(t["present"], t["name"])
            self.assertEqual(len(t["asset_sha256"]), 64, t["name"])
        for name, checks in gb.verify_hashes().items():
            self.assertTrue(all(checks.values()), (name, checks))
        reg = gt.status()
        names = [t["name"] for t in reg["tools"]]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(reg["total"], 62)  # 57 binaries + 5 adapters
        self.assertEqual(reg["present"], 62)
        self.assertGreaterEqual(len(reg["domains"]), 30)
        self.assertFalse(reg["rules"]["auto_allow"])


class TestBatch4(unittest.TestCase):
    def test_bat_shfmt_taplo_cue_dasel(self):
        self.assertIn("print", run("bat", op="highlight",
                                   text="print(1)\n")["highlighted"])
        self.assertIn("x=1", run("shfmt", op="format_shell",
                                 text="x=1\n")["output"])
        self.assertIn("a = 1", run("taplo", op="format_toml",
                                   text="a=1\n")["output"])
        self.assertIn("x: 1", run("cue", op="format_cue",
                                  text="x: 1\n")["output"])
        self.assertTrue(run("cue", op="vet", schema="x: int",
                            data='{"x": 2}')["valid"])
        self.assertFalse(run("cue", op="vet", schema="x: int",
                             data='{"x": "no"}')["valid"])
        self.assertEqual(run("dasel", op="query", text='{"a":{"b":2}}',
                             selector=".a.b")["output"], "2")

    def test_actionlint(self):
        good = ("name: ci\non: [push]\njobs:\n  t:\n"
                "    runs-on: ubuntu-latest\n    steps:\n"
                "      - uses: actions/checkout@v4\n")
        self.assertTrue(run("actionlint", op="lint_workflow",
                            workflow=good)["ok"])


class TestBatch5(unittest.TestCase):
    def test_minify_glow_marp_caddy(self):
        r = run("minify", op="minify", type="html",
                text="<html> <body> <p> hi </p> </body> </html>")
        self.assertLess(r["after"], r["before"])
        self.assertIn("Title", run("glow", op="render_markdown",
                                   markdown="# Title\n\nhi\n")["output"])
        r = run("marp", op="slides_html", markdown="# Slide\n\nhello\n")
        self.assertEqual(r["title"], "Slide")
        self.assertGreater(r["html_bytes"], 1000)
        self.assertIn("respond", run(
            "caddy", op="format_caddyfile",
            text='example.com {\nrespond "hi"\n}\n')["output"])

    def test_ouch_eza(self):
        r = run("ouch", op="compress_text", text="hello sable")
        self.assertGreater(r["archive_bytes"], 50)
        lst = run("ouch", op="list_archive",
                  archive_base64=r["archive_base64"])
        self.assertIn("sable.txt", lst["listing"])
        self.assertFalse(lst["extracted"])
        tree = run("eza", op="tree",
                   files={"a.py": "x", "sub/b.md": "y"})["tree"]
        self.assertIn("a.py", tree)
        with self.assertRaises(ValueError):
            run("eza", op="tree", files={"../evil": "x"})


class TestBatch6(unittest.TestCase):
    def test_fend_typos_biome(self):
        self.assertEqual(run("fend", op="calc",
                             expression="2+3*4")["result"], "14")
        self.assertIn("km", run("fend", op="calc",
                                expression="1 mile to km")["result"])
        r = run("typos", op="check_text", text="teh recieve\n")
        self.assertFalse(r["clean"])
        self.assertIn("the", r["findings"])
        self.assertEqual(run("biome", op="format_code", code="const  x=1;\n",
                             filename="a.js")["output"].strip(),
                         "const x = 1;")

    def test_gltfpack_avifenc(self):
        verts = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
        gltf = {"asset": {"version": "2.0"}, "scene": 0,
                "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
                "meshes": [{"primitives": [{"attributes":
                                            {"POSITION": 0}}]}],
                "buffers": [{"uri": "tri.bin", "byteLength": 36}],
                "bufferViews": [{"buffer": 0, "byteOffset": 0,
                                 "byteLength": 36}],
                "accessors": [{"bufferView": 0, "componentType": 5126,
                               "count": 3, "type": "VEC3",
                               "min": [0, 0, 0], "max": [1, 1, 0]}]}
        r = run("gltfpack", op="pack_gltf", gltf=json.dumps(gltf),
                bin_base64=base64.b64encode(verts).decode())
        self.assertEqual(r["glb_magic"], "glTF")
        r = run("avifenc", op="encode_png",
                png_base64=base64.b64encode(png_bytes()).decode())
        self.assertGreater(r["avif_bytes"], 100)
        self.assertIn(b"ftyp", base64.b64decode(r["avif_base64"])[:16])

    def test_pmtiles_convert_show(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td, "t.mbtiles")
            con = sqlite3.connect(str(p))
            con.execute("CREATE TABLE metadata(name text,value text)")
            con.execute("CREATE TABLE tiles(zoom_level int,"
                        "tile_column int,tile_row int,tile_data blob)")
            con.executemany("INSERT INTO metadata VALUES(?,?)",
                            [("name", "demo"), ("format", "png"),
                             ("bounds", "-180,-85,180,85"),
                             ("minzoom", "0"), ("maxzoom", "0")])
            con.execute("INSERT INTO tiles VALUES(0,0,0,?)",
                        (png_bytes(),))
            con.commit()
            con.close()
            data = p.read_bytes()
        r = run("pmtiles", op="convert_mbtiles",
                mbtiles_base64=base64.b64encode(data).decode())
        self.assertGreater(r["pmtiles_bytes"], 100)
        self.assertIn("spec version: 3", r["show"])
        r2 = run("pmtiles", op="show",
                 pmtiles_base64=r["pmtiles_base64"])
        self.assertIn("tile type: png", r2["show"])


class TestBatch7(unittest.TestCase):
    def test_cyclonedx_tfsec_revive_tofu_kustomize(self):
        bom = json.dumps({"bomFormat": "CycloneDX", "specVersion": "1.5",
                          "version": 1, "components": [
                              {"type": "library", "name": "demo",
                               "version": "1.0"}]})
        self.assertTrue(run("cyclonedx", op="validate_sbom",
                            sbom=bom)["valid"])
        r = run("tfsec", op="scan_tf",
                files={"main.tf": 'resource "aws_s3_bucket" "b" {}\n'})
        self.assertGreaterEqual(r["finding_count"], 1)
        r = run("revive", op="lint_go",
                code="package main\nfunc main() {}\n")
        self.assertIn("package comment", r["output"])
        self.assertIn('resource "x" "y" {}',
                      run("tofu", op="format_hcl",
                          text='resource    "x" "y" {}\n')["output"])
        r = run("kustomize", op="build", files={
            "cm.yaml": "apiVersion: v1\nkind: ConfigMap\nmetadata:\n"
                       "  name: demo\ndata:\n  k: v\n",
            "kustomization.yaml": "resources:\n- cm.yaml\n"
                                  "namePrefix: sable-\n"})
        self.assertIn("name: sable-demo", r["manifests"])

    def test_litestream_backup_restore(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td, "app.db")
            con = sqlite3.connect(str(p))
            con.execute("CREATE TABLE t(x)")
            con.execute("INSERT INTO t VALUES('sable')")
            con.commit()
            con.close()
            data = p.read_bytes()
        r = run("litestream", op="backup_restore_sqlite",
                sqlite_base64=base64.b64encode(data).decode())
        self.assertTrue(r["verified"], r)
        self.assertEqual(r["tables"], ["t"])


if __name__ == "__main__":
    unittest.main()
