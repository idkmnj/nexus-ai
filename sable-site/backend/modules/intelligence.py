"""Local curated intelligence tools, isolated from the stdlib backend process."""
import json
import os
import subprocess
from pathlib import Path

from . import db, memory
from .curated import CATALOG
from .security import safe_path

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
    proc = subprocess.run(
        [str(python), str(RUNNER)],
        input=json.dumps({"operation": operation, **payload}, ensure_ascii=False),
        capture_output=True,
        text=True,
        timeout=timeout,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "HYPOTHESIS_STORAGE_DIRECTORY": "/tmp/sable-hypothesis"},
    )
    try:
        result = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError:
        result = {"error": (proc.stdout + proc.stderr)[:500]}
    if proc.returncode != 0:
        raise ValueError(result.get("error") or "curated tool failed")
    return result


def ruff_check(user, workspace, relative_path):
    target = safe_path(workspace, relative_path)
    if not target.is_file() or target.suffix != ".py":
        raise ValueError("ruff_check needs an existing Python file inside the workspace")
    binary = VENV / "bin" / "ruff"
    if not binary.is_file():
        raise FileNotFoundError("Ruff is not installed in the curated intelligence venv")
    proc = subprocess.run(
        [str(binary), "check", "--output-format", "json", "--select", "E,F,B,S", str(target)],
        capture_output=True,
        text=True,
        timeout=30,
        cwd=str(workspace),
    )
    try:
        findings = json.loads(proc.stdout or "[]")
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
            "finding_count": len(clean), "clean": not clean, "exit_code": proc.returncode}


def extract_html(user, body):
    result = _run_runner("extract_html", {
        "html": body.get("html", ""),
        "url": body.get("url", ""),
    })
    db.audit(user, "intelligence.trafilatura", f"chars={result.get('chars', 0)}")
    return result


def vector_memory_search(user, query, limit=5):
    items = memory.list_memory(user)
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
