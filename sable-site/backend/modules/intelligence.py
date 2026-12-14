"""Local curated intelligence tools, isolated from the stdlib backend process."""
import json
import os
import subprocess
from pathlib import Path

from . import db, memory
from .curated import CATALOG
from .security import safe_path, run_capped

VENV = Path(os.environ.get(
    "SABLE_INTELLIGENCE_VENV",
    Path.home() / "workspace/tools/sable-intelligence/.venv",
))
RUNNER = Path(__file__).with_name("intelligence_runner.py")


def _python():
    return VENV / "bin" / "python"


def status():
    python = _python()
    tools = []
    for item in CATALOG:
        if item["name"] == "ruff-code-review":
            available = (VENV / "bin" / "ruff").is_file()
        else:
            available = python.is_file()
        tools.append({**item, "available": available, "execution": "local-isolated-venv"})
    return {
        "available": python.is_file(),
        "venv": str(VENV),
        "tools": tools,
        "rules": {
            "max_active_per_task": 3,
            "external_fetch_requires_approval": True,
            "memory_is_per_user": True,
            "api_consumption": "none for these local tools",
        },
    }


def _run_runner(operation, payload, timeout=30):
    python = _python()
    if not python.is_file():
        raise FileNotFoundError(
            "curated intelligence venv is not installed; expected "
            f"{python} (set SABLE_INTELLIGENCE_VENV)"
        )
    # Scrubbed env: the runner may import workspace code (property_test),
    # so it must never inherit server secrets/API keys from os.environ.
    env = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL", "SYSTEMROOT")
           if k in os.environ}
    env.update(PYTHONDONTWRITEBYTECODE="1",
               HYPOTHESIS_STORAGE_DIRECTORY="/tmp/sable-hypothesis",
               HOME="/tmp")
    rc, out, _ = run_capped(
        [str(python), str(RUNNER)], timeout=timeout, cap=4 * 1024 * 1024,
        env=env, cpu_seconds=max(30, timeout), merge_stderr=False, mem_mb=2048,
        input_text=json.dumps({"operation": operation, **payload}, ensure_ascii=False))
    try:
        result = json.loads(out or "{}")
    except json.JSONDecodeError:
        result = {"error": out[:500]}
    if rc != 0:
        raise ValueError(result.get("error") or "curated tool failed")
    return result


def ruff_check(user, workspace, relative_path):
    target = safe_path(workspace, relative_path)
    if not target.is_file() or target.suffix != ".py":
        raise ValueError("ruff_check needs an existing Python file inside the workspace")
    binary = VENV / "bin" / "ruff"
    if not binary.is_file():
        raise FileNotFoundError("Ruff is not installed in the curated intelligence venv")
    env = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL") if k in os.environ}
    rc, out, _ = run_capped(
        [str(binary), "check", "--output-format", "json", "--select", "E,F,B,S", str(target)],
        timeout=30, cwd=str(workspace), env=env, cap=2 * 1024 * 1024,
        merge_stderr=False)
    try:
        findings = json.loads(out or "[]")
    except json.JSONDecodeError:
        findings = []
    clean = [
        {
            "code": item.get("code"),
            "message": item.get("message"),
            "line": (item.get("location") or {}).get("row"),
            "column": (item.get("location") or {}).get("column"),
        }
        for item in findings[:100]
    ]
    db.audit(user, "intelligence.ruff", f"path={relative_path} findings={len(clean)}")
    return {"tool": "ruff", "path": relative_path, "findings": clean,
            "finding_count": len(clean), "clean": not clean, "exit_code": rc}


def extract_html(user, body):
    result = _run_runner("extract_html", {
        "html": body.get("html", ""),
        "url": body.get("url", ""),
    })
    db.audit(user, "intelligence.trafilatura", f"chars={result.get('chars', 0)}")
    return result


def vector_memory_search(user, query, limit=5):
    items = memory.list_memory(user, limit=1000)
    result = _run_runner("vector_search", {"items": items, "query": query, "limit": limit})
    db.audit(user, "intelligence.sqlite_vec", f"indexed={result.get('indexed', 0)}")
    return result


def property_test(user, workspace, relative_path, function_name, kind, examples=100):
    target = safe_path(workspace, relative_path)
    if not target.is_file() or target.suffix != ".py":
        raise ValueError("property_test needs an existing Python file inside the workspace")
    result = _run_runner("property_test", {
        "path": str(target),
        "function": function_name,
        "kind": kind,
        "examples": examples,
    }, timeout=60)
    db.audit(user, "intelligence.hypothesis",
             f"path={relative_path} kind={kind} status={result.get('status')}")
    return result


def fsrs_review(body):
    """Schedule a review card with py-fsrs (MIT) in the isolated venv."""
    body = body or {}
    return _run_runner("fsrs_review", {
        "rating": body.get("rating", "good"),
        "card": body.get("card"),
        "when": body.get("when"),
    })
