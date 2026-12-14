"""Sable subjects batch 2 (2026-12-14): licensed GitHub science/math/
education/Arabic tools, approval-gated, no keys, no network at run time.

Tools live as inspected shallow clones under
~/workspace/tools/sable-subjects2 (override SABLE_SUBJECTS2_ROUTER) and run
only through its router in a short-lived subprocess with a scrubbed
environment (no API keys/tokens forwarded), a timeout and capped output.
File outputs (genanki .apkg, typst .pdf) are confined to the user's
workspace; typst additionally compiles with --root at the document dir.
On hosts without the router (e.g. the cloud image) tools report
installed=false and runs fail closed with a clear error.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from . import db, security

ROUTER = Path(os.environ.get(
    "SABLE_SUBJECTS2_ROUTER",
    Path.home() / "workspace/tools/sable-subjects2/bin/subjects2.py"))

TOOLS = {
    "networkx": {"skill": "subjects2-science-math", "version": "3.7.1rc0.dev0",
                 "license": "BSD-3-Clause",
                 "operation": "graph shortest path + PageRank (math/science)"},
    "periodictable": {"skill": "subjects2-science-math", "version": "2.1.0",
                      "license": "Public domain",
                      "operation": "element data + formula molar mass (chemistry)"},
    "uncertainties": {"skill": "subjects2-science-math", "version": "git e111390",
                      "license": "BSD-3-Clause",
                      "operation": "measurement error propagation (physics)"},
    "fluids": {"skill": "subjects2-science-math", "version": "1.3.1",
               "license": "MIT",
               "operation": "Reynolds number + friction factor (engineering)"},
    "geographiclib": {"skill": "subjects2-science-math", "version": "git 1598d35",
                      "license": "MIT",
                      "operation": "WGS84 geodesic distance/azimuth (geography)"},
    "genanki": {"skill": "subjects2-education", "version": "0.13.1",
                "license": "MIT",
                "operation": "generate Anki .apkg flashcard deck in workspace"},
    "typst": {"skill": "subjects2-education", "version": "0.15.1",
              "license": "Apache-2.0",
              "operation": "compile Arabic/math .typ lesson to PDF in workspace"},
    "arabic-reshaper": {"skill": "subjects2-arabic-language", "version": "3.1.0",
                        "license": "MIT",
                        "operation": "Arabic presentation forms for dumb renderers"},
    "langdetect": {"skill": "subjects2-arabic-language", "version": "1.0.9",
                   "license": "Apache-2.0",
                   "operation": "language identification incl. Arabic"},
    "anyascii": {"skill": "subjects2-arabic-language", "version": "0.4.0.dev0",
                 "license": "ISC",
                 "operation": "lossy Unicode->ASCII transliteration (slug/search)"},
}


def _env():
    env = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL", "SYSTEMROOT")
           if k in os.environ}
    env.update(NO_COLOR="1", TERM="dumb", PYTHONDONTWRITEBYTECODE="1")
    # router resolves tool paths from its own location; pin HOME to the
    # router's home (~/workspace/tools/sable-subjects2/bin/<router>).
    if len(ROUTER.parents) > 4:
        env["HOME"] = str(ROUTER.parents[4])
    return env


def _router_status():
    if not ROUTER.is_file():
        return {}
    try:
        _rc, out, _ = security.run_capped(
            [sys.executable, str(ROUTER), "status"], timeout=15, env=_env(),
            cap=262144, merge_stderr=False)
        return json.loads(out or "{}").get("tools", {})
    except Exception:
        return {}


_cache = {"at": 0.0, "status": None}


def status():
    now = time.time()
    if _cache["status"] is None or now - _cache["at"] > 60:
        _cache.update(at=now, status=_router_status())
    tools = [{"tool": name, **meta,
              "installed": bool(_cache["status"].get(name, {}).get("installed")),
              "requires_approval": True, "network": False,
              "keys_required": False}
             for name, meta in TOOLS.items()]
    return {"pack": "subjects2-2026-12-14", "tools": tools,
            "router_present": ROUTER.is_file(),
            "rules": {"approval_required": True, "workspace_confined": True,
                      "raw_argv": False, "network": False,
                      "keys_required": False}}


def _confine(workspace, body):
    """Rewrite file paths in the payload to workspace-confined absolutes."""
    payload = dict(body)
    payload.pop("approved", None)
    payload.pop("role", None)
    tool = payload.get("tool")
    if tool == "genanki":
        rel = str(payload.get("out_path") or "subjects2/deck.apkg")
        if not rel.endswith(".apkg"):
            raise ValueError("genanki out_path must end with .apkg")
        payload["out_path"] = str(security.safe_path(Path(workspace), rel))
    if tool == "typst":
        src = security.safe_path(Path(workspace),
                                 str(payload.get("source_path") or ""))
        if src.suffix != ".typ" or not src.is_file():
            raise ValueError("typst source_path must be a .typ file in workspace")
        rel = str(payload.get("out_path") or "subjects2/lesson.pdf")
        if not rel.endswith(".pdf"):
            raise ValueError("typst out_path must end with .pdf")
        out = security.safe_path(Path(workspace), rel)
        out.parent.mkdir(parents=True, exist_ok=True)
        payload["source_path"], payload["out_path"] = str(src), str(out)
    return payload


def run(user, workspace, body):
    tool = str(body.get("tool") or "").strip()
    if tool not in TOOLS:
        raise ValueError(f"unknown subjects2 tool: {tool}")
    if not body.get("approved"):
        raise PermissionError(
            "approval_required: running a subjects2 tool needs explicit "
            "approval (approved=true)")
    if not ROUTER.is_file():
        raise RuntimeError("subjects2 router not installed on this host")
    payload = _confine(workspace, body)
    started = time.perf_counter()
    try:
        code, out, _trunc = security.run_capped(
            [sys.executable, str(ROUTER), "run"], timeout=90, env=_env(),
            cwd=str(workspace), cap=262144, cpu_seconds=90,
            input_text=json.dumps(payload, ensure_ascii=False),
            merge_stderr=False)
    except subprocess.TimeoutExpired:
        code, out = 124, json.dumps({"error": "timeout after 90s"})
    ms = round((time.perf_counter() - started) * 1000, 1)
    db.audit(user, "subjects2.run", f"tool={tool} exit={code} ms={ms}")
    try:
        data = json.loads(out or "{}")
    except Exception:
        data = {"error": "unparsable router output"}
    if code != 0 or "error" in data:
        raise ValueError(str(data.get("error") or f"subjects2 {tool} failed"))
    result = data.get("result", {})
    # Never leak absolute host paths back; report workspace-relative files.
    for key in ("out_path",):
        if key in payload and tool in ("genanki", "typst"):
            result["file"] = str(Path(payload[key]).relative_to(
                Path(workspace).resolve()))
    return {"tool": tool, "skill": TOOLS[tool]["skill"], "exit_code": 0,
            "duration_ms": ms, "result": result}
