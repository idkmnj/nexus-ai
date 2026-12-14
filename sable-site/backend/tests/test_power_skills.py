"""Power skill pack: 96 original skills auto-linked to all users and the
9 pipeline roles, discoverable by find-skills in Arabic/English, applied
only after explicit approval, capped at 3 per task, blocked stays locked,
no tools/code/keys attached."""
import os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from pathlib import Path  # noqa: E402
from modules import db, security, skills  # noqa: E402
from modules.curated import CATALOG, BY_NAME, for_role  # noqa: E402
from modules.pipeline import ROLES  # noqa: E402
from modules.power_skills import POWER_CATALOG  # noqa: E402

_d = Path(tempfile.mkdtemp(prefix="sable-power-skills-"))
security.init_secret(_d); db.init(_d)
USER = "power-test"
NINE = [r for r, _ in ROLES]

def test_pack_shape_and_counts():
    assert len(POWER_CATALOG) == 96
    names = [c["name"] for c in CATALOG]
    assert len(names) == len(set(names)), "duplicate skill names in catalog"
    assert len(CATALOG) >= 215
    for item in POWER_CATALOG:
        assert BY_NAME[item["name"]] is item or BY_NAME[item["name"]]["name"] == item["name"]
        assert item["enabled"] is False  # approval before activation
        assert item["tools"] == []  # instruction-only: no code, no keys
        assert item["license"] == "Sable original"
        assert item["source"] == "sable-original-power-pack"
        assert len(item["instructions"]) >= 120 and item["description"]
        assert set(item["roles"]) <= set(NINE) and item["roles"]
        assert any(any("\u0600" <= ch <= "\u06ff" for ch in k)
                   for k in item["keywords"]), item["name"]
    # Every one of the nine agents gains a real slice of the pack.
    for role in NINE:
        linked = [i for i in POWER_CATALOG if role in i["roles"]]
        assert len(linked) >= 24, (role, len(linked))
    print("power pack 96; catalog", len(CATALOG),
          "; per-role new", {r: sum(r in i["roles"] for i in POWER_CATALOG)
                              for r in NINE})

def test_auto_linked_disabled_and_isolated():
    data = skills.list_skills(USER, limit=0)
    local = {s["name"]: s for s in data["local"]}
    assert {c["name"] for c in POWER_CATALOG} <= set(local)
    assert all(not local[c["name"]]["enabled"] for c in POWER_CATALOG)
    assert all(local[c["name"]]["scan_status"] == "curated_inspected"
               for c in POWER_CATALOG)
    assert data["rules"] == {"blocked_locked": True,
                             "activation_requires_approval": True,
                             "max_active_per_task": 3}
    print("auto-linked local", len(data["local"]), "power disabled 96/96")

def test_find_needs_approval_then_applies_cap3():
    cases = [
        ("خوارزميات وتعقيد زمني وهياكل بيانات", "algorithms-complexity"),
        ("أريد تفاوض negotiation وبديل batna", "negotiation-skills"),
        ("rag retrieval embeddings chunking إجابات موثقة", "rag-retrieval-design"),
        ("استعداد كوارث وحقيبة طوارئ وخطة إخلاء", "disaster-preparedness"),
    ]
    for request, expected in cases:
        r = skills.find_skills(USER, {"request": request})
        assert expected in [c["name"] for c in r["candidates"]], \
            (request, r["candidates"][:3])
        assert expected not in [a["name"] for a in r["applied"]], \
            "applied without approval"
        assert len(r["applied"]) <= 3 and r["max_per_task"] == 3
    # Explicit visible approval applies it (and only up to 3 total).
    r = skills.find_skills(USER, {"request": cases[0][0], "approved": True})
    applied = [a["name"] for a in r["applied"]]
    assert "algorithms-complexity" in applied and len(applied) <= 3, applied
    # Approval is per-user: another user still sees it disabled/unapplied.
    other = skills.find_skills("power-other", {"request": cases[0][0]})
    assert "algorithms-complexity" not in [a["name"] for a in other["applied"]]
    print("find approval gate ok; applied after approval", applied)

def test_role_linking_and_select_cap():
    # select_for_task only returns enabled skills and never exceeds 3.
    chosen = skills.select_for_task(
        USER, "خوارزميات algorithms complexity debugging refactoring api")
    assert 0 < len(chosen) <= 3
    # Pipeline hand-off: for_role gives each chosen skill to exactly the
    # agents named in its roles (the 9-agent linking mechanism).
    picked = [BY_NAME[n] for n in
              ("algorithms-complexity", "threat-modeling-defensive",
               "memory-systems-spaced")]
    for role in NINE:
        got = {i["name"] for i in for_role(role, picked)}
        want = {i["name"] for i in picked if role in i["roles"]}
        assert got == want, (role, got, want)
    print("role linking ok for all 9; select", [c["name"] for c in chosen])

def test_blocked_locked_and_reserved_names():
    r = skills.find_skills(USER, {"request": "malware exploit keylogger",
                                  "approved": True})
    assert not any(any(w in c["name"] for w in
                       ("malware", "exploit", "keylogger"))
                   for c in r["candidates"])
    for bad in ("keylogger-pro", "algorithms-complexity"):
        try:
            skills.create(USER, {"name": bad})
            raise AssertionError(f"accepted {bad}")
        except ValueError:
            pass
    print("blocked locked; power names reserved against hijack")

if __name__ == "__main__":
    for fn in [test_pack_shape_and_counts,
               test_auto_linked_disabled_and_isolated,
               test_find_needs_approval_then_applies_cap3,
               test_role_linking_and_select_cap,
               test_blocked_locked_and_reserved_names]:
        fn(); print("PASS", fn.__name__)
    print("POWER SKILLS TESTS PASS")
