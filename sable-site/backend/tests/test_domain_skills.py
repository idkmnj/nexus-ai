"""Domain skill pack: every field auto-linked, find-skills picks by request
in Arabic and English, cap 3, per-user isolation, safety limits present."""
import os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from pathlib import Path  # noqa: E402
from modules import db, security, skills  # noqa: E402
from modules.curated import CATALOG  # noqa: E402
from modules.domain_skills import DOMAIN_CATALOG  # noqa: E402

_d = Path(tempfile.mkdtemp(prefix="sable-domain-skills-"))
security.init_secret(_d); db.init(_d)
USER = "domain-test"

def test_pack_shape():
    assert len(DOMAIN_CATALOG) >= 36
    names = [c["name"] for c in CATALOG]
    assert len(names) == len(set(names)), "duplicate skill names"
    for item in DOMAIN_CATALOG:
        assert item["instructions"] and item["keywords"] and item["roles"]
        assert item["license"] == "Sable original"
    print("domain pack", len(DOMAIN_CATALOG), "catalog", len(CATALOG))

def test_auto_linked_and_isolated():
    data = skills.list_skills(USER)
    names = {s["name"] for s in data["local"]}
    assert {c["name"] for c in DOMAIN_CATALOG} <= names
    # Original pack auto-enabled; specialist pack (enabled=False in the
    # catalog) seeds disabled and needs explicit user approval to apply.
    expect = {c["name"]: bool(c["enabled"]) for c in DOMAIN_CATALOG}
    assert all(bool(s["enabled"]) == expect[s["name"]]
               for s in data["local"] if s["name"] in expect)
    other = skills.list_skills("domain-other")
    assert {s["name"] for s in other["local"]} == names
    print("auto-linked local", len(data["local"]))

def test_find_picks_domains_arabic_english():
    cases = [
        ("اشرح لي فيزياء الكم والنسبية", "physics-mastery"),
        ("عندي أعراض مرض وأريد معلومات طبية", "medicine-information"),
        ("help me with marketing and pricing for my startup", "business-marketing"),
        ("أريد وصفة طبخ وخبز", "cooking-mastery"),
        ("design a database schema with sql indexes", "databases-mastery"),
        ("علمني زراعة محصول وري التربة", "agriculture"),
    ]
    for request, expected in cases:
        r = skills.find_skills(USER, {"request": request})
        applied = [a["name"] for a in r["applied"]]
        assert expected in applied, (request, applied, r["candidates"][:3])
        assert len(applied) <= 3
    print("domain picks ok", len(cases))

def test_safety_limits_in_instructions():
    by = {c["name"]: c["instructions"].lower() for c in DOMAIN_CATALOG}
    assert "never a definitive diagnosis" in by["medicine-information"]
    assert "licensed local lawyer" in by["law-information"]
    assert "never promise profits" in by["finance-mastery"]
    assert "authorized" in by["cybersecurity-defensive"]
    assert "never invent references" in by["research-mastery"]
    print("safety limits ok")

if __name__ == "__main__":
    test_pack_shape(); test_auto_linked_and_isolated()
    test_find_picks_domains_arabic_english(); test_safety_limits_in_instructions()
    print("DOMAIN SKILLS TESTS PASS")
