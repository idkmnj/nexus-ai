"""find-skills: search all linked clean skills, pick by request, apply max 3
with approval for external; blocked locked forever."""
import os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from pathlib import Path  # noqa: E402
from modules import db, security, skills  # noqa: E402

_d = Path(tempfile.mkdtemp(prefix="sable-find-skills-"))
security.init_secret(_d); db.init(_d)
USER = "find-skills-test"

def test_linked_counts():
    data = skills.list_skills(USER)
    names = {s["name"] for s in data["skills"]}
    assert {"find-skills", "gstack", "rea-reverse-engineering",
            "playwright-browser", "hyperframes-video",
            "ruff-code-review", "hypothesis-property-testing",
            "trafilatura-research-extraction", "sqlite-vec-memory"} <= names
    # External entries shadowed by a local skill of the same name are not
    # listed twice (conflict prevention), so listed <= indexed total.
    assert data["external_meta"]["external_total"] >= len(data["external"]) > 100
    _local = {s["name"].lower() for s in data["local"]}
    assert not (_local & {s["name"].lower() for s in data["external"]})
    assert not any(s["blocked"] and s["enabled"] for s in data["skills"])
    print("linked", len(data["local"]), "local +", len(data["external"]), "external")

def test_video_request_picks_hyperframes():
    r = skills.find_skills(USER, {"request": "أريد أصنع فيديو موشن من HTML"})
    top = [c["name"] for c in r["candidates"][:3]]
    assert "hyperframes-video" in top, top
    # disabled local skill is not applied without approval
    assert "hyperframes-video" not in [a["name"] for a in r["applied"]]
    r2 = skills.find_skills(USER, {"request": "أريد أصنع فيديو موشن من HTML", "approved": True})
    assert "hyperframes-video" in [a["name"] for a in r2["applied"]]
    assert len(r2["applied"]) <= 3
    print("video ->", [a["name"] for a in r2["applied"]])

def test_browser_request_picks_playwright():
    r = skills.find_skills(USER, {"request": "اختبر الواجهة بالمتصفح والتقط لقطة", "approved": True})
    assert "playwright-browser" in [a["name"] for a in r["applied"]], r["candidates"][:3]
    print("browser ->", [a["name"] for a in r["applied"]])

def test_code_review_and_memory():
    r = skills.find_skills(USER, {"request": "راجع كود بايثون واختبر الدالة"})
    applied = [a["name"] for a in r["applied"]]
    assert "ruff-code-review" in applied, applied
    r = skills.find_skills(USER, {"request": "تذكر من ذاكرة المشروع وخطط للبحث"})
    assert r["applied"], r["candidates"]
    print("code/memory ->", applied, [a["name"] for a in r["applied"]])

def test_external_needs_approval_and_cap():
    r = skills.find_skills(USER, {"request": "android accessibility implement test"})
    ext = [c for c in r["candidates"] if c["external"]]
    assert ext, r["candidates"]
    assert all(not a["external"] or a["enabled"] for a in r["applied"])
    r2 = skills.find_skills(USER, {"request": "android accessibility implement test", "approved": True})
    assert len(r2["applied"]) <= 3
    print("external ->", [(a["name"], a["external"]) for a in r2["applied"]])

def test_blocked_never_appears():
    r = skills.find_skills(USER, {"request": "malware exploit keylogger spyware", "approved": True})
    assert not any(any(w in c["name"] for w in ("malware", "exploit", "keylogger", "spyware"))
                   for c in r["candidates"])
    try:
        skills.create(USER, {"name": "keylogger-pro"})
        raise AssertionError("blocked name accepted")
    except ValueError:
        pass
    print("blocked locked ok")

def test_select_for_task_cap():
    chosen = skills.select_for_task(USER, "راجع كود بايثون واختبره وابحث بالذاكرة وصنع فيديو بالمتصفح")
    assert 0 < len(chosen) <= 3
    print("select ->", [c["name"] for c in chosen])

if __name__ == "__main__":
    for fn in [test_linked_counts, test_video_request_picks_hyperframes,
               test_browser_request_picks_playwright, test_code_review_and_memory,
               test_external_needs_approval_and_cap, test_blocked_never_appears,
               test_select_for_task_cap]:
        fn(); print("PASS", fn.__name__)
    print("ALL PASS")
