"""subjects2 batch (2026-12-14): licensed GitHub science/math/education/
Arabic tools, approval-gated, workspace-confined, no keys/network."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from modules import db, security, skills, subjects2  # noqa: E402
from modules.curated import BY_NAME  # noqa: E402

_d = Path(tempfile.mkdtemp(prefix="subjects2-"))
security.init_secret(_d)
db.init(_d)
USER = "subjects2-test"
WS = _d / "ws"
WS.mkdir()


def test_status_and_catalog():
    st = subjects2.status()
    assert {t["tool"] for t in st["tools"]} == {
        "networkx", "periodictable", "uncertainties", "fluids",
        "geographiclib", "genanki", "typst", "arabic-reshaper",
        "langdetect", "anyascii"}
    assert all(t["requires_approval"] and not t["network"]
               and not t["keys_required"] for t in st["tools"])
    for name in ("subjects2-science-math", "subjects2-education",
                 "subjects2-arabic-language"):
        assert name in BY_NAME and BY_NAME[name]["enabled"] is False
    data = skills.list_skills(USER)
    mine = {s["name"]: s for s in data["skills"]
            if s["name"].startswith("subjects2-")}
    assert len(mine) == 3 and not any(s["enabled"] for s in mine.values())
    print("status", [(t["tool"], t["installed"]) for t in st["tools"]])


def test_approval_and_unknown():
    for body, exc in [({"tool": "networkx"}, PermissionError),
                      ({"tool": "rm", "approved": True}, ValueError),
                      ({"tool": "genanki", "approved": True, "title": "x",
                        "cards": [["a", "b"]],
                        "out_path": "../escape.apkg"}, Exception),
                      ({"tool": "typst", "approved": True,
                        "source_path": "../outside.typ"}, Exception)]:
        try:
            subjects2.run(USER, WS, body)
        except exc:
            pass
        else:
            raise AssertionError(f"expected {exc} for {body}")
    print("approval + confinement ok")


def test_real_runs():
    r = subjects2.run(USER, WS, {
        "tool": "networkx", "approved": True,
        "edges": [["A", "B", 1], ["B", "C", 2], ["A", "C", 10]],
        "source": "A", "target": "C"})
    assert r["result"]["path"] == ["A", "B", "C"]
    assert r["result"]["length"] == 3.0
    r = subjects2.run(USER, WS, {"tool": "periodictable", "approved": True,
                                 "formula": "Ca(OH)2"})
    assert abs(r["result"]["molar_mass_g_mol"] - 74.092) < 0.01
    r = subjects2.run(USER, WS, {"tool": "uncertainties", "approved": True,
                                 "a": 10, "a_err": 0.1, "b": 2,
                                 "b_err": 0.05, "op": "div"})
    assert r["result"]["nominal"] == 5.0
    assert 0.13 < r["result"]["std_dev"] < 0.14
    r = subjects2.run(USER, WS, {"tool": "fluids", "approved": True,
                                 "op": "reynolds", "velocity": 2,
                                 "diameter": 0.1, "density": 1000,
                                 "viscosity": 0.001})
    assert abs(r["result"]["reynolds"] - 200000) < 1
    assert r["result"]["regime"] == "turbulent"
    r = subjects2.run(USER, WS, {"tool": "geographiclib", "approved": True,
                                 "lat1": 33.3152, "lon1": 44.3661,
                                 "lat2": 36.19, "lon2": 44.01})
    assert 320 < r["result"]["distance_km"] < 321
    r = subjects2.run(USER, WS, {"tool": "langdetect", "approved": True,
                                 "text": "هذا نص عربي طويل للتعليم والعلوم"})
    assert r["result"]["languages"][0]["lang"] == "ar"
    r = subjects2.run(USER, WS, {"tool": "arabic-reshaper", "approved": True,
                                 "text": "السلام"})
    assert r["result"]["reshaped"] != "السلام"
    r = subjects2.run(USER, WS, {"tool": "anyascii", "approved": True,
                                 "text": "café"})
    assert r["result"]["ascii"] == "cafe"
    print("science/arabic runs ok")


def test_file_outputs_confined():
    r = subjects2.run(USER, WS, {
        "tool": "genanki", "approved": True, "title": "Sable علوم",
        "cards": [["رمز الحديد؟", "Fe"]],
        "out_path": "subjects2/deck.apkg"})
    assert (WS / r["result"]["file"]).is_file()
    assert r["result"]["bytes"] > 1000
    (WS / "lesson.typ").write_text(
        '#set text(font: "Noto Sans Arabic", lang: "ar", dir: rtl)\n'
        "= درس\n$A = pi r^2$\n", encoding="utf-8")
    r = subjects2.run(USER, WS, {
        "tool": "typst", "approved": True, "source_path": "lesson.typ",
        "out_path": "subjects2/lesson.pdf"})
    pdf = WS / r["result"]["file"]
    assert pdf.is_file() and pdf.read_bytes()[:5] == b"%PDF-"
    print("genanki + typst confined outputs ok")


if __name__ == "__main__":
    for fn in [test_status_and_catalog, test_approval_and_unknown,
               test_real_runs, test_file_outputs_confined]:
        fn()
        print("PASS", fn.__name__)
    print("ALL PASS")
