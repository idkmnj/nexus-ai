"""Design pack 2026-12-14: inspected open-licensed design skills linked to
find-skills/agents. Approval-gated (enabled=False), cap 3, blocked locked,
no upstream scripts/logos copied."""
import os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from pathlib import Path  # noqa: E402
from modules import db, security, skills  # noqa: E402
from modules.curated import BY_NAME, for_role  # noqa: E402

_d = Path(tempfile.mkdtemp(prefix="sable-design-skills-"))
security.init_secret(_d); db.init(_d)
USER = "design-skills-test"
PACK = ["frontend-design", "web-design-guidelines", "gsap-motion",
        "design-identity-theme"]

def test_catalog_licensed_and_gated():
    for name in PACK:
        item = BY_NAME[name]
        assert item["license"] in ("Apache-2.0", "MIT"), item
        assert item["enabled"] is False  # approval required
        assert item["roles"] and item["keywords"]
        assert "logo" not in item["instructions"].lower() or \
            "no" in item["instructions"].lower() or \
            "never" in item["instructions"].lower()
    print("catalog ok", [(n, BY_NAME[n]["license"], BY_NAME[n]["version"]) for n in PACK])

def test_each_design_request_selects_its_skill():
    cases = [
        ("صمم واجهة مميزة بخطوط وتخطيط واضح", "frontend-design"),
        ("دقق الواجهة: تدقيق إمكانية وصول وتباين ومعايير", "web-design-guidelines"),
        ("أضف حركة أنيميشن GSAP مع التمرير", "gsap-motion"),
        ("ابن هوية بصرية: شعار وثيم وألوان", "design-identity-theme"),
    ]
    for request, expected in cases:
        r = skills.find_skills(USER, {"request": request})
        cand = [c["name"] for c in r["candidates"]]
        assert expected in cand, (request, cand)
        assert expected not in [a["name"] for a in r["applied"]], \
            "applied without approval"
        r2 = skills.find_skills(USER, {"request": request, "approved": True})
        applied = [a["name"] for a in r2["applied"]]
        assert expected in applied, (request, applied, r2["candidates"][:3])
        assert len(applied) <= 3
        assert len(applied) == len(set(applied)), "duplicate skill ate a slot"
        print(request, "->", applied)

def test_combined_cap_and_agent_roles():
    r = skills.find_skills(USER, {
        "request": "صمم واجهة وهوية بصرية مع حركة GSAP ودقق التباين",
        "approved": True})
    applied = [a["name"] for a in r["applied"]]
    assert 0 < len(applied) <= 3, applied
    assert set(applied) & set(PACK), applied
    chosen = skills.select_for_task(
        USER, "صمم واجهة وهوية مع حركة GSAP", limit=3)
    assert 0 < len(chosen) <= 3
    for role in ("programmer", "qa_tester", "coordinator"):
        assert for_role(role, chosen), role
    print("combined applied", applied, "select", [c["name"] for c in chosen])

def test_blocked_still_locked():
    r = skills.find_skills(USER, {"request": "malware design keylogger",
                                  "approved": True})
    assert not any(any(w in c["name"] for w in ("malware", "keylogger"))
                   for c in r["candidates"])
    print("blocked locked ok")

if __name__ == "__main__":
    for fn in [test_catalog_licensed_and_gated,
               test_each_design_request_selects_its_skill,
               test_combined_cap_and_agent_roles,
               test_blocked_still_locked]:
        fn(); print("PASS", fn.__name__)
    print("ALL PASS")
