"""GitHub batch 3 tools for Sable (2026-12-14, until 19:00 batch).

Eight medium/light, permissively licensed, key-free tools downloaded from
GitHub releases only, hash-pinned in tools/github-batch3/manifest.json,
licenses kept under tools/github-batch3/licenses/. They fill domains
batches 1-2 missed and duplicate none of their 25 tools:

  git-design: delta    files: fd          web-qa: lychee (offline only)
  documents:  pdfcpu   code-metrics: scc  data: gron
  text:       sd       web: htmlq

Safety contract -- NO auto-allow, NO keys, NO network, NO shell:
- Every run needs explicit per-call approval (approved=true); nothing is
  persisted as an allow rule and permission "allow" rules are ignored.
- Guests refused; cloud multi-user exec gate honoured (binaries local).
- Fixed argv, scrubbed child env (no API keys/tokens), size-capped
  inputs, timeouts/output caps, temp dirs deleted after. lychee always
  runs --offline (external links excluded, never fetched); fd/scc/lychee
  only ever see files the caller supplied into a fresh temp dir; sd is
  fixed-string replacement only (no regex surprise); htmlq selector is
  validated and cannot read files/URLs.
"""
import base64
import hashlib
import json
import re
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "tools" / "github-batch3"
BIN = ROOT / "bin"
MAX_TEXT = 200_000
MAX_OUT = 60_000
TIMEOUT = 25

TOOLS = {
    "delta": {"repo": "dandavison/delta", "tag": "0.23.0", "license": "MIT",
              "domain": "git-design", "bin": "delta",
              "benefit_ar": "عرض فروقات Git بشكل مقروء ملوّن بدل diff خام",
              "ops": ["version", "format_diff"]},
    "fd": {"repo": "sharkdp/fd", "tag": "v10.5.2",
           "license": "MIT OR Apache-2.0", "domain": "files", "bin": "fd",
           "benefit_ar": "بحث ملفات سريع وبسيط داخل ملفات المهمة",
           "ops": ["version", "find_names"]},
    "lychee": {"repo": "lycheeverse/lychee", "tag": "lychee-v0.24.2",
               "license": "MIT OR Apache-2.0", "domain": "web-qa",
               "bin": "lychee",
               "benefit_ar": "فحص روابط Markdown المحلية المكسورة أوفلاين بلا شبكة",
               "ops": ["version", "check_offline"]},
    "pdfcpu": {"repo": "pdfcpu/pdfcpu", "tag": "v0.16.4",
               "license": "Apache-2.0", "domain": "documents",
               "bin": "pdfcpu",
               "benefit_ar": "التحقق من سلامة PDF ومعلوماته (صفحات/حجم) محليا",
               "ops": ["version", "validate_pdf", "info_pdf"]},
    "scc": {"repo": "boyter/scc", "tag": "v4.1.0", "license": "MIT",
            "domain": "code-metrics", "bin": "scc",
            "benefit_ar": "عدّ أسطر الكود/التعليقات/الفراغ لكل لغة بدقة",
            "ops": ["version", "count_code"]},
    "gron": {"repo": "tomnomnom/gron", "tag": "v0.7.1", "license": "MIT",
             "domain": "data", "bin": "gron",
             "benefit_ar": "تسطيح JSON لأسطر قابلة للبحث والفهم",
             "ops": ["version", "flatten_json"]},
    "sd": {"repo": "chmln/sd", "tag": "v1.1.0", "license": "MIT",
           "domain": "text", "bin": "sd",
           "benefit_ar": "استبدال نص ثابت سريع وآمن بلا تعقيد sed",
           "ops": ["version", "replace_text"]},
    "htmlq": {"repo": "mgdm/htmlq", "tag": "v0.4.0", "license": "MIT",
              "domain": "web", "bin": "htmlq",
              "benefit_ar": "استخراج نص/عناصر من HTML بمحدد CSS محليا",
              "ops": ["version", "query_html"]},
}

REJECTED = [
    {"name": "HKUDS/CLI-Anything generator + CLI-Hub install",
     "why": "Apache-2.0 and strong, but generator needs a frontier model "
            "and writes/publishes code, hub installs arbitrary harnesses; "
            "linked as an approval-gated skill contract only, not run"},
    {"name": "typst v0.15.1 / typos v1.53.0 / ast-grep 0.51.4 (this batch)",
     "why": "measured binaries 55MB / 33MB / 58MB: over the light budget "
            "(typst already in batch 2, ast-grep skill already linked)"},
    {"name": "getzola/zola as 'MIT'",
     "why": "raw LICENSE verified EUPL-1.2 (copyleft), not MIT; batch-2 "
            "metadata corrected, not re-linked here"},
    {"name": "evanw/esbuild", "why": "no GitHub release binary assets "
     "(npm distribution); batch is GitHub-downloads only"},
    {"name": "jgm/pandoc (GPL), resvg MPL builds, nuclei/offensive",
     "why": "copyleft or dangerous surface; defensive permissive only"},
    {"name": "f/prompts.chat full app, design-skill scripts/logos",
     "why": "already linked as filtered CC0 data / original contracts; "
            "upstream code, scripts and brand assets never run or copied"},
]


def _manifest():
    try:
        return json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


def status():
    man = _manifest().get("tools", {})
    out = []
    for name, meta in TOOLS.items():
        b = BIN / meta["bin"]
        entry = dict(meta, name=name, present=b.is_file(),
                     binary_bytes=b.stat().st_size if b.is_file() else None)
        entry.update({k: man.get(name, {}).get(k) for k in
                      ("asset", "asset_bytes", "asset_sha256",
                       "upstream_checksum_verified", "binary_sha256")})
        out.append(entry)
    return {"batch": "github-3", "tools": out, "rejected": REJECTED,
            "rules": {"auto_allow": False, "approval_per_run": True,
                      "keys_required": False, "shell": False,
                      "network": False, "env_scrubbed": True,
                      "max_text_chars": MAX_TEXT}}


def _env():
    return {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": "/tmp",
            "NO_COLOR": "1", "TERM": "dumb"}


def _run(argv, stdin_text="", timeout=TIMEOUT, cwd=None):
    try:
        p = subprocess.run(argv, input=stdin_text.encode(), capture_output=True,
                           timeout=timeout, env=_env(), cwd=cwd)
    except subprocess.TimeoutExpired:
        raise ValueError(f"tool timed out after {timeout}s")
    return (p.returncode,
            p.stdout.decode("utf-8", "replace")[:MAX_OUT],
            p.stderr.decode("utf-8", "replace")[:4000])


def _text(args, key="text"):
    v = args.get(key)
    if v is None:
        raise ValueError(f"{key} is required")
    v = str(v)
    if len(v) > MAX_TEXT:
        raise ValueError(f"{key} too large (max {MAX_TEXT} chars)")
    return v


def _bin(name):
    b = BIN / TOOLS[name]["bin"]
    if not b.is_file():
        raise ValueError(f"{name} binary missing (not downloaded for this platform)")
    return str(b)


def _version(name):
    argv = [_bin(name), "version"] if name == "pdfcpu" else [_bin(name), "--version"]
    rc, out, err = _run(argv)
    first = (out or err).strip().splitlines()
    return {"version": first[0] if first else "", "exit_code": rc}


def run(user, body):
    """Run one batch-3 tool. Approval is per call; never auto-allowed."""
    if not isinstance(body, dict) or body.get("approved") is not True:
        raise PermissionError(
            "approval_required: github-batch3 tools run only with explicit "
            "visible approval per call (approved=true); there is no auto-allow")
    if str(user).startswith("g_"):
        raise PermissionError("guest_limited: github-batch3 tools need a real account")
    from .security import cloud_exec_disabled
    if cloud_exec_disabled():
        raise PermissionError("cloud_exec_disabled: tool execution is disabled in cloud multi-user mode")
    name = str(body.get("tool") or "")
    if name not in TOOLS:
        raise ValueError(f"unknown github-batch3 tool: {name}")
    args = body.get("args") or {}
    if not isinstance(args, dict):
        raise ValueError("args must be an object")
    op = str(args.get("op") or "version")
    if op not in TOOLS[name]["ops"]:
        raise ValueError(f"op {op} not allowed for {name}; allowed: {TOOLS[name]['ops']}")
    result = _version(name) if op == "version" else _OPS[(name, op)](args)
    try:
        from . import db
        db.audit(user, "github_batch3.run", f"{name}:{op}")
    except Exception:
        pass
    return {"tool": name, "op": op, "result": result}


# ------------------------------------------------------------------- ops
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _delta_format(args):
    rc, out, err = _run([_bin("delta"), "--paging=never", "--no-gitconfig",
                         "--width", "100"], stdin_text=_text(args))
    return {"exit_code": rc, "formatted": _ANSI.sub("", out).strip()[:MAX_OUT],
            "stderr": err.strip()[:500]}


_SAFE_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-]{0,80}$")


def _write_files(td, files):
    if not isinstance(files, dict) or not files or len(files) > 50:
        raise ValueError("files must be an object of 1..50 name->text entries")
    total = 0
    for name, content in files.items():
        parts = str(name).split("/")
        if len(parts) > 4 or any(not _SAFE_NAME.match(p) or p in (".", "..")
                                 for p in parts):
            raise ValueError(f"unsafe file name: {name}")
        text = str(content)
        total += len(text)
        if total > MAX_TEXT:
            raise ValueError("files too large in total")
        p = Path(td).joinpath(*parts)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


def _fd_find(args):
    pattern = str(args.get("pattern") or "")
    if not pattern or len(pattern) > 100 or pattern.startswith("-"):
        raise ValueError("pattern required (max 100 chars, no leading -)")
    with tempfile.TemporaryDirectory() as td:
        _write_files(td, args.get("files"))
        rc, out, err = _run([_bin("fd"), "--type", "f", "--hidden",
                             "--no-ignore", pattern, td], cwd=td)
        matches = sorted(str(Path(p).relative_to(td))
                         for p in out.strip().splitlines() if p.strip())
    return {"exit_code": rc, "matches": matches[:200],
            "match_count": len(matches), "stderr": err.strip()[:500]}


def _lychee_check(args):
    with tempfile.TemporaryDirectory() as td:
        _write_files(td, args.get("files"))
        rc, out, err = _run([_bin("lychee"), "--offline", "--format", "json",
                             "--no-progress", td], cwd=td)
    data = {}
    if out.strip().startswith("{"):
        try:
            data = json.loads(out)
        except Exception:
            pass
    errors = []
    for src, items in (data.get("error_map") or {}).items():
        for it in items:
            errors.append({"url": it.get("url"),
                           "status": (it.get("status") or {}).get("text")})
    return {"exit_code": rc, "total": data.get("total"),
            "successful": data.get("successful"),
            "excluded_external": data.get("excludes"),
            "errors": errors[:50], "error_count": data.get("errors"),
            "network": False, "stderr": err.strip()[:500]}


def _pdf_bytes(args):
    raw = str(args.get("pdf_base64") or "")
    if not raw or len(raw) > 700_000:
        raise ValueError("pdf_base64 required (max ~500KB decoded)")
    try:
        data = base64.b64decode(raw, validate=True)
    except Exception:
        raise ValueError("pdf_base64 is not valid base64")
    if not data.startswith(b"%PDF-"):
        raise ValueError("not a PDF (missing %PDF- header)")
    return data


def _pdfcpu(args, mode):
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "doc.pdf"
        p.write_bytes(_pdf_bytes(args))
        rc, out, err = _run([_bin("pdfcpu"), mode, str(p)], cwd=td)
    text = (out + "\n" + err).replace(str(p), "doc.pdf")
    return {"exit_code": rc, "valid": rc == 0 if mode == "validate" else None,
            "output": text.strip()[:4000]}


def _scc_count(args):
    with tempfile.TemporaryDirectory() as td:
        _write_files(td, args.get("files"))
        rc, out, err = _run([_bin("scc"), "--format", "json", td], cwd=td)
    langs = []
    if out.strip().startswith("["):
        try:
            langs = [{"language": r.get("Name"), "code": r.get("Code"),
                      "comment": r.get("Comment"), "blank": r.get("Blank"),
                      "lines": r.get("Lines"), "files": r.get("Count")}
                     for r in json.loads(out)]
        except Exception:
            pass
    return {"exit_code": rc, "languages": langs,
            "total_code": sum(l["code"] or 0 for l in langs),
            "stderr": err.strip()[:500]}


def _gron_flatten(args):
    text = _text(args, "json")
    json.loads(text)  # validate before handing to gron
    rc, out, err = _run([_bin("gron")], stdin_text=text)
    return {"exit_code": rc, "lines": out.strip().splitlines()[:500],
            "stderr": err.strip()[:500]}


def _sd_replace(args):
    find = _text(args, "find")
    replace = str(args.get("replace") or "")
    if not find or len(find) > 500 or len(replace) > 5000:
        raise ValueError("find 1..500 chars, replace max 5000 chars")
    rc, out, err = _run([_bin("sd"), "-F", find, replace],
                        stdin_text=_text(args))
    return {"exit_code": rc, "text": out, "replacements_hint":
            _text(args).count(find), "stderr": err.strip()[:500]}


_SELECTOR = re.compile(r"^[A-Za-z0-9_\-\.\#\[\]\=\> \+\~\:\*\'\"]{1,120}$")


def _htmlq_query(args):
    selector = str(args.get("selector") or "").strip()
    if not _SELECTOR.match(selector) or selector.startswith("-"):
        raise ValueError("selector must be a simple CSS selector")
    rc, out, err = _run([_bin("htmlq"), "--text", selector],
                        stdin_text=_text(args, "html"))
    return {"exit_code": rc, "text": out.strip()[:MAX_OUT],
            "stderr": err.strip()[:500]}


_OPS = {
    ("delta", "format_diff"): _delta_format,
    ("fd", "find_names"): _fd_find,
    ("lychee", "check_offline"): _lychee_check,
    ("pdfcpu", "validate_pdf"): lambda a: _pdfcpu(a, "validate"),
    ("pdfcpu", "info_pdf"): lambda a: _pdfcpu(a, "info"),
    ("scc", "count_code"): _scc_count,
    ("gron", "flatten_json"): _gron_flatten,
    ("sd", "replace_text"): _sd_replace,
    ("htmlq", "query_html"): _htmlq_query,
}


def verify_hashes():
    man = _manifest().get("tools", {})
    results = {}
    for name, info in man.items():
        checks = {}
        asset = ROOT / "downloads" / info.get("asset", "")
        if asset.is_file() and info.get("asset_sha256"):
            checks["asset"] = hashlib.sha256(asset.read_bytes()).hexdigest() \
                == info["asset_sha256"]
        b = BIN / TOOLS[name]["bin"] if name in TOOLS else None
        if b and b.is_file() and info.get("binary_sha256"):
            checks["binary"] = hashlib.sha256(b.read_bytes()).hexdigest() \
                == info["binary_sha256"]
        results[name] = checks
    return results
