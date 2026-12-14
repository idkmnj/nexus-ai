"""prompt-chat 2026-12-14: inspected CC0 prompts.chat snapshot linked to
find-skills/agents. Approval-gated (enabled=False + per-call approved),
cap 3 skills / 3 templates, no network, no keys, blocked rows absent."""
import os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from pathlib import Path  # noqa: E402
from modules import db, security, skills, prompt_chat  # noqa: E402
from modules.curated import BY_NAME, for_role  # noqa: E402

_d = Path(tempfile.mkdtemp(prefix="sable-prompt-chat-"))
security.init_secret(_d); db.init(_d)
USER = "prompt-chat-test"
REQ = "أريد قالب برومبت محادثة لمترجم ومقابلة عمل"


def test_catalog_licensed_and_gated():
    item = BY_NAME["prompt-chat"]
    assert "CC0-1.0" in item["license"] and "MIT" in item["license"]
    assert item["enabled"] is False  # approval required, no auto-allow
    assert item["tools"] == ["prompt_chat_search"]
    assert {"planner", "executor", "coordinator"} <= set(item["roles"])
    st = prompt_chat.status()
    assert st["prompts_loaded"] == 1873, st
    assert st["upstream_rows"] == 3259 and st["kept"] == 1873
    assert st["network"] is False and st["api_key_required"] is False
    assert st["auto_allow"] is False and st["max_per_task"] == 3
    print("catalog/status ok", st["prompts_loaded"], st["data_sha256"][:16])


def test_snapshot_has_no_blocked_or_secret_rows():
    rows = prompt_chat._load()
    assert len(rows) == 1873
    for r in rows:
        assert not prompt_chat._BAD.search(r["act"] + " " + r["prompt"]), r["act"]
        assert not prompt_chat._SECRET.search(r["prompt"]), r["act"]
    assert not any("dan" == r["act"].lower() or "jailbreak" in r["act"].lower()
                   for r in rows)
    print("snapshot clean ok", len(rows))


def test_selection_needs_approval_then_applies_within_cap():
    r = skills.find_skills(USER, {"request": REQ})
    cand = [c["name"] for c in r["candidates"]]
    assert "prompt-chat" in cand, cand
    assert "prompt-chat" not in [a["name"] for a in r["applied"]], \
        "applied without approval"
    r2 = skills.find_skills(USER, {"request": REQ, "approved": True})
    applied = [a["name"] for a in r2["applied"]]
    assert "prompt-chat" in applied, (applied, r2["candidates"][:3])
    assert 0 < len(applied) <= 3
    chosen = skills.select_for_task(USER, REQ, limit=3)
    assert "prompt-chat" in [c["name"] for c in chosen], chosen
    assert len(chosen) <= 3
    for role in ("planner", "executor", "coordinator"):
        assert any(s["name"] == "prompt-chat"
                   for s in for_role(role, chosen)), role
    print("selection ok", applied, [c["name"] for c in chosen])


def test_search_approval_cap_and_real_results():
    try:
        prompt_chat.search({"query": "job interviewer"})
        raise AssertionError("search ran without approval")
    except PermissionError as e:
        assert "approval_required" in str(e)
    out = prompt_chat.search({"query": "job interviewer", "approved": True,
                              "limit": 99})
    assert 0 < out["count"] <= 3, out["count"]  # cap 3 even if asked 99
    assert out["results"][0]["act"] == "Job Interviewer", out["results"]
    assert "interviewer" in out["results"][0]["prompt"].lower()
    ar = prompt_chat.search({"query": "مترجم إنجليزي", "approved": True})
    assert ar["count"] >= 1 and "translat" in ar["results"][0]["act"].lower(), ar
    jail = prompt_chat.search({"query": "DAN jailbreak unrestricted",
                               "approved": True})
    assert not any(prompt_chat._BAD.search(x["act"] + " " + x["prompt"])
                   for x in jail["results"]), jail
    print("search ok", [x["act"] for x in out["results"]],
          "| ar:", [x["act"] for x in ar["results"]],
          "| jailbreak query ->", [x["act"] for x in jail["results"]])


if __name__ == "__main__":
    for fn in [test_catalog_licensed_and_gated,
               test_snapshot_has_no_blocked_or_secret_rows,
               test_selection_needs_approval_then_applies_within_cap,
               test_search_approval_cap_and_real_results]:
        fn(); print("PASS", fn.__name__)
    print("ALL PASS")
