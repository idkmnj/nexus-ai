"""Sable Next tools as agent skills (max 3 tools per role, approval-gated).

Binary tools (ast-grep, Repomix, OpenSpec, Schemathesis, Gitleaks,
OSV-Scanner) execute only through the local router
(~/workspace/tools/sable-next/bin/sable-next-tools.py, override with
SABLE_NEXT_ROUTER) with fixed, allowlisted argument shapes built here --
never raw user argv, never a shell. Every run needs explicit approval
(approved=true), is confined to the user's workspace, runs with a scrubbed
environment (no API keys/tokens), a timeout, and capped/redacted output.
Gitleaks always runs --redact=100 and only rule/file/line summaries leave
this module, never a found secret. OSV-Scanner queries osv.dev (package
names/versions only), so it additionally needs network_approved=true --
visible approval for the external send; its guided fix is never run.
Motion Canvas and Kokoro are light local operations only (project
scaffold / voice plan written into the workspace): render dependencies
and Kokoro weights (327MB + torch, no Arabic voice) are NOT installed
under the tight local RAM budget, and status says so honestly.
On hosts without the router (e.g. the cloud image) binary tools report
installed=false and runs fail closed with a clear error.
"""
import hashlib, json, os, re, subprocess, sys, time
from pathlib import Path
from urllib.parse import urlparse
from . import db, security

ROUTER = Path(os.environ.get(
    "SABLE_NEXT_ROUTER",
    Path.home() / "workspace/tools/sable-next/bin/sable-next-tools.py"))

# skill name -> tool; roles are the 9 pipeline roles (modules/pipeline.py)
TOOLS = {
    "ast-grep": {"skill": "ast-grep-structural", "version": "0.51.4",
                 "roles": ["executor", "programmer", "code_reviewer",
                           "security_auditor", "qa_tester"],
                 "operation": "structural search (read-only, no rewrite)"},
    "repomix": {"skill": "repomix-context", "version": "1.19.0",
                "roles": ["planner", "researcher", "executor", "programmer",
                          "code_reviewer", "memory_skills", "coordinator"],
                "operation": "pack workspace subset to stdout (secret scan on)"},
    "openspec": {"skill": "openspec-planning", "version": "2.4.1",
                 "roles": ["planner", "coordinator"],
                 "operation": "list / validate specs (read-only)"},
    # schemathesis dropped from security_auditor to keep <=3 tools/role
    # once the two pre-ship scanners joined that role.
    "schemathesis": {"skill": "schemathesis-api-testing", "version": "4.36.0",
                     "roles": ["programmer", "qa_tester"],
                     "operation": "property API tests vs loopback base URL only"},
    "gitleaks": {"skill": "security-scanners-gitleaks-osv", "version": "8.30.1",
                 "roles": ["security_auditor", "code_reviewer"],
                 "operation": "pre-ship secret scan of workspace dir (--redact=100, local only)"},
    "osv-scanner": {"skill": "security-scanners-gitleaks-osv", "version": "2.7.1",
                    "roles": ["security_auditor", "qa_tester"],
                    "operation": "dependency vulnerability scan; queries osv.dev, needs network_approved=true; no guided fix"},
    "motion-canvas": {"skill": "motion-canvas-video", "version": "3.17.2",
                      "roles": ["executor"],
                      "operation": "scaffold a Motion Canvas explainer project in workspace (render deps not installed)",
                      "local": True},
    "pint": {"skill": "pint-units", "version": "0.24.4",
             "roles": ["planner", "researcher"],
             "operation": "unit conversion + dimensional analysis (BSD, local, no network)"},
    "kokoro": {"skill": "kokoro-voice", "version": "82M",
               "roles": ["coordinator", "researcher"],
               "operation": "local voice plan (chunked text + synth script); weights not downloaded, no Arabic voice",
               "local": True},
}
ROLE_TOOLS = {}
for _tool, _meta in TOOLS.items():
    for _role in _meta["roles"]:
        ROLE_TOOLS.setdefault(_role, []).append(_tool)
# invariant: at most 3 sable-next tools per agent role
assert all(len(v) <= 3 for v in ROLE_TOOLS.values()), ROLE_TOOLS

_LANGS = {"py", "python", "js", "javascript", "ts", "typescript", "tsx",
          "java", "go", "rust", "rs", "c", "cpp", "cs", "rb", "ruby",
          "php", "html", "css", "json", "yaml", "yml", "sh", "bash"}
_SECRET_GLOBS = (".env,.env.*,**/.env,**/.env.*,*.key,*.pem,*secret*,*token*,"
                 "*.db,*.sqlite,*.sqlite3,.sable_secret,**/credentials*")
_cache = {"at": 0.0, "status": None}


def _env():
    env = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL", "SYSTEMROOT")
           if k in os.environ}
    env.update(OPENSPEC_TELEMETRY="0", NO_COLOR="1", TERM="dumb",
               PYTHONDONTWRITEBYTECODE="1")
    # router resolves tool paths from ~; pin HOME to the router's own home
    # (~/workspace/tools/sable-next/bin/<router>) instead of inheriting env.
    if len(ROUTER.parents) > 4:
        env["HOME"] = str(ROUTER.parents[4])
    return env


def _router_status():
    if not ROUTER.is_file():
        return {name: {"installed": False} for name in TOOLS}
    try:
        _rc, out, _ = security.run_capped([sys.executable, str(ROUTER)],
                                          timeout=10, env=_env(), cap=262144,
                                          merge_stderr=False)
        data = json.loads(out or "{}")
        return {name: {"installed": bool(data.get(name, {}).get("installed"))}
                for name in TOOLS}
    except Exception:
        return {name: {"installed": False} for name in TOOLS}


def status():
    now = time.time()
    if _cache["status"] is None or now - _cache["at"] > 60:
        _cache.update(at=now, status=_router_status())
    tools = []
    for name, meta in TOOLS.items():
        local = bool(meta.get("local"))
        tools.append({"tool": name, "skill": meta["skill"],
                      "version": meta["version"], "roles": meta["roles"],
                      "operation": meta["operation"],
                      # local scaffold/plan ops need no binary; the heavy
                      # runtime (render deps / weights) stays uninstalled.
                      "installed": True if local else _cache["status"][name]["installed"],
                      "mode": "local-light" if local else "binary",
                      "runtime_ready": False if local else _cache["status"][name]["installed"],
                      "requires_approval": True,
                      "requires_network_approval": name == "osv-scanner"})
    return {"tools": tools, "role_tools": ROLE_TOOLS,
            "router_present": ROUTER.is_file(),
            "rules": {"approval_required": True, "max_tools_per_role": 3,
                      "workspace_confined": True, "raw_argv": False,
                      "osv_network_approval": True, "secrets_redacted": True}}


def tools_for_role(role, chosen_skill_names):
    """Sable-next tools a role may use from the <=3 skills chosen for a task."""
    chosen = set(chosen_skill_names or [])
    return [t for t in ROLE_TOOLS.get(role, []) if TOOLS[t]["skill"] in chosen][:3]


def _confined(workspace, rel):
    path = security.safe_path(Path(workspace), str(rel or "."))
    if not path.exists():
        raise ValueError(f"path not found in workspace: {rel}")
    return path


def _argv(tool, workspace, body):
    """Fixed argument shapes only; user input fills validated slots."""
    if tool == "ast-grep":
        pattern = str(body.get("pattern") or "").strip()
        if not pattern or len(pattern) > 300 or "\x00" in pattern:
            raise ValueError("pattern required (max 300 chars)")
        lang = str(body.get("lang") or "py").lower()
        if lang not in _LANGS:
            raise ValueError(f"lang not allowed: {lang}")
        target = _confined(workspace, body.get("path", "."))
        return ["run", "--pattern", pattern, "--lang", lang,
                "--json=compact", str(target)], 30
    if tool == "repomix":
        target = _confined(workspace, body.get("path", "."))
        if not target.is_dir():
            raise ValueError("repomix path must be a workspace directory")
        return [str(target), "--stdout", "--style", "plain", "--compress",
                "--ignore", _SECRET_GLOBS, "--token-budget", "20000"], 60
    if tool == "openspec":
        op = str(body.get("operation") or "list").lower()
        if op not in ("list", "validate"):
            raise ValueError("openspec operation must be list or validate (read-only)")
        target = _confined(workspace, body.get("path", "."))
        if not target.is_dir():
            raise ValueError("openspec path must be a workspace directory")
        args = ["list"] if op == "list" else ["validate", "--all", "--no-interactive"]
        return (args, 60, target)
    if tool == "schemathesis":
        schema = _confined(workspace, body.get("path", ""))
        if not schema.is_file() or schema.suffix.lower() not in (".json", ".yaml", ".yml"):
            raise ValueError("schemathesis path must be an OpenAPI .json/.yaml file in workspace")
        base = str(body.get("base_url") or "").strip()
        parsed = urlparse(base)
        if parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("schemathesis base_url must be loopback http (127.0.0.1/localhost)")
        examples = max(1, min(20, int(body.get("max_examples") or 10)))
        return ["run", str(schema), "--url", base, "--max-examples", str(examples),
                "--phases", "examples,coverage",
                "--checks", "not_a_server_error,status_code_conformance"], 90
    if tool == "gitleaks":
        target = _confined(workspace, body.get("path", "."))
        # dir scan only (no git-history walk of foreign repos), always fully
        # redacted, JSON to stdout so run() can summarise rule/file/line.
        return ["dir", "--no-banner", "--no-color", "--redact=100",
                "--report-format", "json", "--report-path", "-",
                "--max-target-megabytes", "5", "--timeout", "55",
                "--log-level", "error", str(target)], 60
    if tool == "osv-scanner":
        if not body.get("network_approved"):
            raise PermissionError(
                "network_approval_required: osv-scanner queries osv.dev with "
                "package names/versions; approve that external send explicitly "
                "(network_approved=true)")
        target = _confined(workspace, body.get("path", "."))
        if not target.is_dir():
            raise ValueError("osv-scanner path must be a workspace directory")
        # scan only: never `fix`, never call-analysis (runs build scripts).
        return ["scan", "source", "--recursive", "--format", "json",
                "--data-source", "native", "--allow-no-lockfiles",
                str(target)], 60
    if tool == "pint":
        try:
            value = float(body.get("value"))
        except (TypeError, ValueError):
            raise ValueError("pint value must be a number")
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError("pint value must be finite")
        from_u = str(body.get("from_unit") or "").strip()
        to_u = str(body.get("to_unit") or "").strip()
        for u in (from_u, to_u):
            if not u or len(u) > 80 or "\x00" in u or u.startswith("-"):
                raise ValueError("pint units required (max 80 chars, no leading dash)")
        return [repr(value), from_u, to_u], 15
    raise ValueError(f"unknown sable-next tool: {tool}")


def _summarise(tool, out, err=""):
    """Structured, secret-free summary for scanner JSON; None if unparsable."""
    try:
        data = json.loads(out or "null")
    except Exception:
        return None
    if tool == "gitleaks" and isinstance(data, list):
        findings = [{"rule": str(f.get("RuleID", ""))[:80],
                     "file": str(f.get("File", ""))[-160:],
                     "line": f.get("StartLine")} for f in data[:50]
                    if isinstance(f, dict)]
        return {"finding_count": len(data), "findings": findings,
                "clean": len(data) == 0}
    if tool == "osv-scanner" and isinstance(data, dict):
        vulns, packages = [], 0
        for result in data.get("results") or []:
            for pkg in result.get("packages") or []:
                packages += 1
                info = pkg.get("package") or {}
                for vuln in pkg.get("vulnerabilities") or []:
                    if len(vulns) < 50:
                        vulns.append({"id": str(vuln.get("id", ""))[:40],
                                      "package": str(info.get("name", ""))[:80],
                                      "version": str(info.get("version", ""))[:40]})
        total = sum(len(p.get("vulnerabilities") or [])
                    for r in data.get("results") or []
                    for p in r.get("packages") or [])
        # osv.dev unreachable => empty results + error on stderr; that is
        # "unknown", never "clean" (measured on this host: query timeout).
        query_failed = packages == 0 and ("error" in err.lower()
                                          or "timeout" in err.lower())
        return {"vulnerability_count": total, "packages_scanned": packages,
                "vulnerabilities": vulns,
                "clean": total == 0 and packages > 0,
                "status": ("query_failed" if query_failed else
                           "findings" if total else
                           "clean" if packages else "no_packages")}
    return None


def _slug(text):
    return hashlib.sha1(str(text).encode()).hexdigest()[:8]


def _motion_canvas(workspace, body):
    """Scaffold (not render) a Motion Canvas explainer project, confined."""
    title = str(body.get("title") or "").strip()
    if not title or len(title) > 120 or "\x00" in title:
        raise ValueError("title required (max 120 chars)")
    try:
        duration = max(2, min(30, int(body.get("duration_seconds") or 6)))
    except (TypeError, ValueError):
        raise ValueError("duration_seconds must be an integer 2-30")
    root = security.safe_path(Path(workspace), f"motion-canvas/scene-{_slug(title)}")
    (root / "src" / "scenes").mkdir(parents=True, exist_ok=True)
    title_js = json.dumps(title, ensure_ascii=False)
    files = {
        "package.json": json.dumps({
            "name": "sable-motion-canvas-scene", "private": True,
            "scripts": {"dev": "vite", "build": "tsc && vite build"},
            "dependencies": {"@motion-canvas/core": "3.17.2",
                             "@motion-canvas/2d": "3.17.2"},
            "devDependencies": {"@motion-canvas/ui": "3.17.2",
                                "@motion-canvas/vite-plugin": "3.17.2",
                                "typescript": "^5.0.0", "vite": "^5.0.0"}},
            indent=2) + "\n",
        "vite.config.ts": ("import {defineConfig} from 'vite';\n"
                           "import motionCanvas from '@motion-canvas/vite-plugin';\n\n"
                           "export default defineConfig({plugins: [motionCanvas()]});\n"),
        "src/project.ts": ("import {makeProject} from '@motion-canvas/core';\n"
                           "import main from './scenes/main?scene';\n\n"
                           "export default makeProject({scenes: [main]});\n"),
        "src/scenes/main.tsx": (
            "import {Txt, makeScene2D} from '@motion-canvas/2d';\n"
            "import {createRef, waitFor} from '@motion-canvas/core';\n\n"
            "export default makeScene2D(function* (view) {\n"
            "  const title = createRef<Txt>();\n"
            "  view.fill('#0b0b10');\n"
            f"  view.add(<Txt ref={{title}} text={{{title_js}}} fill={'#ffffff'} "
            "fontSize={72} opacity={0} />);\n"
            "  yield* title().opacity(1, 1);\n"
            f"  yield* waitFor({duration});\n"
            "  yield* title().opacity(0, 1);\n"
            "});\n"),
        "README.md": ("# Sable Motion Canvas scene\n\nScaffold only: render "
                      "dependencies are not installed on the Sable host "
                      "(RAM budget). To render elsewhere: `npm install` "
                      "(pinned 3.17.2), `npm run dev`, export from the "
                      "editor; check frames before delivery.\n"),
    }
    for rel, content in files.items():
        path = security.safe_path(root, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return {"exit_code": 0, "summary": {
                "scaffolded": str(root.relative_to(Path(workspace).resolve())),
                "files": sorted(files), "duration_seconds": duration,
                "rendered": False,
                "note": "render deps not installed locally (RAM); scaffold ready to render elsewhere"},
            "output": f"scaffolded {len(files)} files under motion-canvas/scene-{_slug(title)}"}


_KOKORO_LANGS = {"a": "en-US", "b": "en-GB", "e": "es", "f": "fr",
                 "h": "hi", "i": "it", "j": "ja", "p": "pt-BR", "z": "zh"}


def _kokoro(workspace, body):
    """Voice plan only: chunk text + synth script. No weights, no Arabic."""
    text = str(body.get("text") or "").strip()
    if not text or len(text) > 4000 or "\x00" in text:
        raise ValueError("text required (max 4000 chars)")
    if re.search(r"[\u0600-\u06FF]", text):
        raise ValueError("kokoro has no Arabic voice; Arabic text is not supported by this tool")
    lang = str(body.get("lang_code") or "a").lower()
    if lang not in _KOKORO_LANGS:
        raise ValueError(f"lang_code not supported by kokoro: {lang} (no Arabic)")
    voice = str(body.get("voice") or "af_heart").strip()
    if not re.fullmatch(r"[a-z]{2}_[a-z]+", voice):
        raise ValueError("voice must look like af_heart")
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
    chunks, current = [], ""
    for sentence in sentences or [text]:
        if len(current) + len(sentence) + 1 > 200 and current:
            chunks.append(current); current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        chunks.append(current)
    root = security.safe_path(Path(workspace), f"kokoro/plan-{_slug(text)}")
    root.mkdir(parents=True, exist_ok=True)
    plan = {"tool": "kokoro", "lang_code": lang, "language": _KOKORO_LANGS[lang],
            "voice": voice, "chunks": chunks, "synthesised": False,
            "note": "weights (327MB) + torch not installed under local RAM budget; run synth.py where they are installed"}
    (root / "voice-plan.json").write_text(
        json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (root / "synth.py").write_text(
        '"""Kokoro synthesis for this plan; needs kokoro + weights installed."""\n'
        "import json\nfrom kokoro import KPipeline\n\n"
        f"plan = json.load(open('voice-plan.json', encoding='utf-8'))\n"
        f"pipeline = KPipeline(lang_code={lang!r})\n"
        "for i, chunk in enumerate(plan['chunks']):\n"
        f"    for _, _, audio in pipeline(chunk, voice={voice!r}):\n"
        "        print(i, len(audio))\n", encoding="utf-8")
    return {"exit_code": 0, "summary": {
                "plan": str((root / "voice-plan.json").relative_to(Path(workspace).resolve())),
                "chunks": len(chunks), "language": _KOKORO_LANGS[lang],
                "voice": voice, "synthesised": False,
                "note": plan["note"]},
            "output": f"voice plan: {len(chunks)} chunk(s), {_KOKORO_LANGS[lang]}, voice {voice}; not synthesised (weights absent)"}


def run(user, workspace, body):
    tool = str(body.get("tool") or "").strip()
    if tool not in TOOLS:
        raise ValueError(f"unknown sable-next tool: {tool}")
    if not body.get("approved"):
        raise PermissionError(
            "approval_required: running a sable-next tool needs explicit approval (approved=true)")
    role = str(body.get("role") or "").strip()
    if role and tool not in ROLE_TOOLS.get(role, []):
        raise PermissionError(f"tool {tool} is not assigned to role {role}")
    if TOOLS[tool].get("local"):
        started = time.perf_counter()
        result = (_motion_canvas if tool == "motion-canvas" else _kokoro)(workspace, body)
        ms = round((time.perf_counter() - started) * 1000, 1)
        db.audit(user, "sable_next.run", f"tool={tool} role={role or '-'} exit=0 ms={ms}")
        return {"tool": tool, "skill": TOOLS[tool]["skill"], "role": role or None,
                "exit_code": 0, "duration_ms": ms, "output": result["output"],
                "stderr": "", "truncated": False, "summary": result["summary"]}
    if not ROUTER.is_file():
        raise RuntimeError("sable-next router not installed on this host")
    if not _router_status()[tool]["installed"]:
        raise RuntimeError(f"sable-next tool not installed on this host: {tool}")
    built = _argv(tool, workspace, body)
    args, timeout = built[0], built[1]
    cwd = str(built[2]) if len(built) > 2 else str(workspace)
    started = time.perf_counter()
    try:
        code, out, _trunc = security.run_capped(
            [sys.executable, str(ROUTER), "run", tool, *args],
            timeout=timeout, env=_env(), cwd=cwd, cap=2 * 1024 * 1024,
            cpu_seconds=max(30, timeout), merge_stderr=False)
        err = ""
    except subprocess.TimeoutExpired:
        code, out, err = 124, "", f"timeout after {timeout}s"
    ms = round((time.perf_counter() - started) * 1000, 1)
    db.audit(user, "sable_next.run", f"tool={tool} role={role or '-'} exit={code} ms={ms}")
    summary = _summarise(tool, out, err)
    if summary is not None:
        # Scanner JSON parsed: return only the secret-free summary, never
        # the raw report (a finding must not carry the secret anywhere).
        return {"tool": tool, "skill": TOOLS[tool]["skill"], "role": role or None,
                "exit_code": code, "duration_ms": ms,
                "output": json.dumps(summary, ensure_ascii=False)[:20000],
                "stderr": security.redact(err[:2000]),
                "truncated": False, "summary": summary}
    return {"tool": tool, "skill": TOOLS[tool]["skill"], "role": role or None,
            "exit_code": code, "duration_ms": ms,
            "output": security.redact(out[:20000]) if len(out) <= 2000
                      else _redact_long(out),
            "stderr": security.redact(err[:2000]),
            "truncated": len(out) > 20000}


def _redact_long(text):
    # security.redact caps at 2000 chars; apply its patterns to a longer cap.
    out = text[:20000]
    for pat in security._SECRET_PATTERNS:
        out = pat.sub("[REDACTED]", out)
    return out
