"""GitHub batch 2 tools for Sable (2026-12-14 evening, medium tools).

Sixteen medium/light, permissively licensed, key-free tools downloaded from
GitHub releases (hash-pinned in tools/github-batch2/manifest.json, licenses
in tools/github-batch2/licenses/), covering every domain batch 1 missed:

  programming: ruff          search:      ripgrep
  data:        jq            documents:   typst
  design:      pastel        media:       oxipng, resvg
  web:         zola, xh      writing:     vale
  protection:  minisign, restic, syft (SBOM)
  diagrams:    d2            speech:      piper (female Lessac voice, English)
  games:       godot

Safety contract -- NO auto-allow, NO keys, NO arbitrary passthrough:
- Every run needs explicit per-call approval (approved=true); nothing is
  persisted as an allow rule and permission "allow" rules are ignored here.
- Guests are refused; cloud multi-user exec gate is honoured (binaries are
  local-only and are not shipped in the cloud image).
- Fixed argv only, never a shell; child env is scrubbed (no API keys,
  tokens or HOME secrets); inputs size-capped; timeouts/output caps;
  temp dirs deleted after. xh runs --offline only (no network at all).
- Piper honesty: its Arabic voice is male-only, so Arabic speech stays on
  the browser's female Arabic voice (the UI default); Piper here is a local
  English female voice (Lessac) and Arabic text is refused with that reason.
"""
import base64
import io
import hashlib
import json
import os
import re
import struct
import subprocess
import tempfile
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "tools" / "github-batch2"
BIN = ROOT / "bin"
MAX_TEXT = 200_000
MAX_OUT = 120_000
TIMEOUT = 30

TOOLS = {
    "ruff": {"repo": "astral-sh/ruff", "tag": "0.17.7", "license": "MIT",
             "domain": "programming", "bin": "ruff",
             "benefit_ar": "فحص وتنسيق بايثون بسرعة Rust: أخطاء حقيقية قبل التشغيل",
             "ops": ["version", "lint_python"]},
    "ripgrep": {"repo": "BurntSushi/ripgrep", "tag": "16.0.0",
                "license": "MIT OR Unlicense", "domain": "search", "bin": "rg",
                "benefit_ar": "بحث نصي فائق السرعة داخل النصوص والكود",
                "ops": ["version", "search_text"]},
    "jq": {"repo": "jqlang/jq", "tag": "jq-1.8.2", "license": "MIT",
           "domain": "data", "bin": "jq",
           "benefit_ar": "استعلام وتحويل JSON بدقة كاملة من سطر واحد",
           "ops": ["version", "query"]},
    "typst": {"repo": "typst/typst", "tag": "v0.15.1", "license": "Apache-2.0",
              "domain": "documents", "bin": "typst",
              "benefit_ar": "تنضيد مستندات ومعادلات إلى PDF/SVG بلا LaTeX ثقيل",
              "ops": ["version", "compile_svg", "compile_pdf"]},
    "pastel": {"repo": "sharkdp/pastel", "tag": "v0.12.0",
               "license": "MIT OR Apache-2.0", "domain": "design", "bin": "pastel",
               "benefit_ar": "تحويل ألوان ولوحات تصميم دقيقة للواجهات",
               "ops": ["version", "color"]},
    "oxipng": {"repo": "oxipng/oxipng", "tag": "v10.2.1", "license": "MIT",
               "domain": "media", "bin": "oxipng",
               "benefit_ar": "ضغط PNG بلا فقدان جودة: صور أخف للمواقع",
               "ops": ["version", "optimize_png"]},
    "resvg": {"repo": "linebender/resvg", "tag": "v0.51.0",
              "license": "MIT OR Apache-2.0", "domain": "media", "bin": "resvg",
              "benefit_ar": "تحويل SVG إلى PNG عالي الجودة للمشاركة والطباعة",
              "ops": ["version", "svg_to_png"]},
    "zola": {"repo": "getzola/zola", "tag": "v0.23.6", "license": "EUPL-1.2",
             "domain": "web", "bin": "zola",
             "benefit_ar": "بناء موقع ثابت سريع من Markdown بملف واحد",
             "ops": ["version", "build_site"]},
    "xh": {"repo": "ducaale/xh", "tag": "v0.26.3", "license": "MIT",
           "domain": "web", "bin": "xh",
           "benefit_ar": "معاينة طلبات API قبل إرسالها (أوفلاين فقط، بلا شبكة)",
           "ops": ["version", "offline_request"]},
    "vale": {"repo": "errata-ai/vale", "tag": "v3.31.0", "license": "MIT",
             "domain": "writing", "bin": "vale",
             "benefit_ar": "تدقيق أسلوب الكتابة بقواعد قابلة للتخصيص",
             "ops": ["version", "lint_text"]},
    "minisign": {"repo": "jedisct1/minisign", "tag": "2.0.1", "license": "ISC",
                 "domain": "protection", "bin": "minisign",
                 "benefit_ar": "توقيع ملفات والتحقق منها بمفاتيح صغيرة بسيطة",
                 "ops": ["version", "sign_verify"]},
    "restic": {"repo": "restic/restic", "tag": "v0.20.0",
               "license": "BSD-2-Clause", "domain": "protection", "bin": "restic",
               "benefit_ar": "نسخ احتياطي مشفر ومزال التكرار (تجربة مؤقتة هنا)",
               "ops": ["version", "backup_text"]},
    "syft": {"repo": "anchore/syft", "tag": "v1.57.2", "license": "Apache-2.0",
             "domain": "protection", "bin": "syft",
             "benefit_ar": "جرد مكونات البرنامج SBOM: تعرف شنو داخل حزمتك بالضبط",
             "ops": ["version", "sbom_files"]},
    "d2": {"repo": "terrastruct/d2", "tag": "v0.11.0", "license": "MPL-2.0",
           "domain": "diagrams", "bin": "d2",
           "benefit_ar": "رسم مخططات معمارية من نص إلى SVG نظيف",
           "ops": ["version", "diagram_svg"]},
    "piper": {"repo": "rhasspy/piper", "tag": "2023.11.14-2", "license": "MIT",
              "domain": "speech", "bin": "piper",
              "benefit_ar": "صوت بنت محلي (Lessac إنجليزي) بلا إنترنت ولا مفتاح؛ العربي يبقى صوت بنت المتصفح",
              "ops": ["version", "speak_female"]},
    "godot": {"repo": "godotengine/godot", "tag": "4.8-stable", "license": "MIT",
              "domain": "games", "bin": "godot",
              "benefit_ar": "محرك ألعاب كامل 2D/3D: فحص سكربتات GDScript فعلياً",
              "ops": ["version", "check_script"]},
}

REJECTED = [
    {"name": "tailwindcss standalone (~109MB), opa (~65MB), sops (~52MB)",
     "why": "over the medium budget for this batch; revisit singly if needed"},
    {"name": "ffmpeg/yt-dlp/aria2 (GPL), pandoc (GPL), ImageMagick delegates",
     "why": "copyleft/delegate surface not accepted for bundling here"},
    {"name": "llama.cpp/whisper.cpp release assets",
     "why": "no matching linux asset name verified this batch; models are a separate decision"},
    {"name": "nuclei/ffuf/rustscan and offensive scanners",
     "why": "dangerous surface; defensive tools only"},
    {"name": "vault (BSL), terraform (BSL), tldraw/Remotion (restricted)",
     "why": "not permissively licensed for bundling into Sable"},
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
        entry = dict(meta, name=name, present=b.exists(),
                     binary_bytes=(b.stat().st_size if b.is_file() else None))
        entry.update({k: man.get(name, {}).get(k) for k in
                      ("asset", "asset_bytes", "asset_sha256",
                       "upstream_checksum_verified", "binary_sha256",
                       "license_file")})
        out.append(entry)
    return {"batch": "github-2", "tools": out, "rejected": REJECTED,
            "rules": {"auto_allow": False, "approval_per_run": True,
                      "keys_required": False, "shell": False,
                      "env_scrubbed": True, "max_text_chars": MAX_TEXT}}


def verify_hashes():
    man = _manifest().get("tools", {})
    results = {}
    for name, info in man.items():
        checks = {}
        asset = ROOT / "downloads" / info.get("asset", "")
        if asset.is_file() and info.get("asset_sha256"):
            checks["asset"] = hashlib.sha256(asset.read_bytes()).hexdigest() == info["asset_sha256"]
        b = BIN / TOOLS[name]["bin"] if name in TOOLS else None
        real = b.resolve() if b else None
        if real and real.is_file() and info.get("binary_sha256"):
            checks["binary"] = hashlib.sha256(real.read_bytes()).hexdigest() == info["binary_sha256"]
        results[name] = checks
    return results


def _env(extra=None):
    env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": "/tmp",
           "NO_COLOR": "1", "TERM": "dumb"}
    if extra:
        env.update(extra)
    return env


def _run(argv, stdin_text="", timeout=TIMEOUT, cwd=None, extra_env=None):
    try:
        p = subprocess.run(argv, input=stdin_text.encode(), capture_output=True,
                           timeout=timeout, env=_env(extra_env), cwd=cwd)
    except subprocess.TimeoutExpired:
        raise ValueError(f"tool timed out after {timeout}s")
    return (p.returncode,
            p.stdout.decode("utf-8", "replace")[:MAX_OUT],
            p.stderr.decode("utf-8", "replace")[:4000])


def _text(args, key="text", required=True, cap=MAX_TEXT):
    v = args.get(key)
    if v is None:
        if required:
            raise ValueError(f"{key} is required")
        return ""
    v = str(v)
    if len(v) > cap:
        raise ValueError(f"{key} too large (max {cap} chars)")
    return v


def _bin(name):
    b = BIN / TOOLS[name]["bin"]
    if not b.exists():
        raise ValueError(f"{name} binary missing (run tools/install_github_tools.py --batch 2)")
    return str(b)


def _version(name):
    if name == "piper":
        rc, out, err = _run([str(BIN / "piper-home" / "piper"), "--help"], extra_env={"LD_LIBRARY_PATH": str(BIN / "piper-home")})
        line = "piper 2023.11.14-2 (binary responds to --help)"
        return {"version": line, "exit_code": rc}
    if name == "godot":
        rc, out, err = _run([_bin(name), "--version"], timeout=60)
    elif name == "jq":
        rc, out, err = _run([_bin(name), "--version"])
    elif name == "restic":
        rc, out, err = _run([_bin(name), "version"])
    elif name == "minisign":
        rc, out, err = _run([_bin(name), "-v"])
    elif name == "syft":
        rc, out, err = _run([_bin(name), "version"])
    else:
        rc, out, err = _run([_bin(name), "--version"])
    text = (out or err).strip()
    return {"version": text.splitlines()[0] if text else "", "exit_code": rc}


def run(user, body):
    """Run one batch-2 tool. Approval is per call; never auto-allowed."""
    if not isinstance(body, dict) or body.get("approved") is not True:
        raise PermissionError(
            "approval_required: github-batch2 tools run only with explicit "
            "visible approval per call (approved=true); there is no auto-allow")
    if str(user).startswith("g_"):
        raise PermissionError("guest_limited: github-batch2 tools need a real account")
    from .security import cloud_exec_disabled
    if cloud_exec_disabled():
        raise PermissionError("cloud_exec_disabled: tool execution is disabled in cloud multi-user mode")
    name = str(body.get("tool") or "")
    if name not in TOOLS:
        raise ValueError(f"unknown github-batch2 tool: {name}")
    args = body.get("args") or {}
    if not isinstance(args, dict):
        raise ValueError("args must be an object")
    op = str(args.get("op") or "version")
    if op not in TOOLS[name]["ops"]:
        raise ValueError(f"op {op} not allowed for {name}; allowed: {TOOLS[name]['ops']}")
    result = _version(name) if op == "version" else _OPS[(name, op)](args)
    try:
        from . import db
        db.audit(user, "github_batch2.run", f"{name}:{op}")  # never args/secrets
    except Exception:
        pass
    return {"tool": name, "op": op, "result": result}


# ------------------------------------------------------------------- ops
def _ruff_lint(args):
    rc, out, err = _run([_bin("ruff"), "check", "--stdin-filename", "sable.py",
                         "--output-format", "json", "-"],
                        stdin_text=_text(args, "code"))
    findings = []
    try:
        for f in json.loads(out or "[]"):
            findings.append({"code": f.get("code"), "message": f.get("message"),
                             "row": (f.get("location") or {}).get("row"),
                             "column": (f.get("location") or {}).get("column")})
    except Exception:
        pass
    return {"exit_code": rc, "findings": findings, "finding_count": len(findings),
            "stderr": err.strip()[:500]}


def _rg_search(args):
    pattern = _text(args, "pattern", cap=500)
    text = _text(args)
    argv = [_bin("ripgrep"), "--json", "--max-count", "100"]
    if args.get("fixed"):
        argv.append("--fixed-strings")
    if args.get("ignore_case"):
        argv.append("--ignore-case")
    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / "input.txt"
        f.write_text(text, encoding="utf-8")
        rc, out, err = _run(argv + ["-e", pattern, str(f)], cwd=td)
    matches = []
    for line in out.splitlines():
        try:
            ev = json.loads(line)
        except Exception:
            continue
        if ev.get("type") == "match":
            d = ev["data"]
            matches.append({"line": d["line_number"],
                            "text": d["lines"]["text"].rstrip("\n")[:300]})
    return {"exit_code": rc, "matches": matches, "match_count": len(matches),
            "stderr": err.strip()[:500]}


_JQ_BLOCKED = re.compile(r"\b(env|input|inputs|halt|halt_error|debug|getpath|"
                         r"paths|leaf_paths|__loc__|\$ENV|\$__progname)\b")


def _jq_query(args):
    expr = _text(args, "expr", cap=1000)
    if _JQ_BLOCKED.search(expr):
        raise ValueError("expr uses a blocked jq operator (env/input/halt/debug)")
    text = _text(args, "json")
    json.loads(text)  # validate before handing to jq
    rc, out, err = _run([_bin("jq"), "-c", expr], stdin_text=text)
    value = None
    if out.strip():
        try:
            value = json.loads(out.strip().splitlines()[0])
        except Exception:
            value = out.strip()[:2000]
    return {"exit_code": rc, "value": value, "stderr": err.strip()[:1000]}


def _typst_compile(args, fmt):
    src = _text(args, "source", cap=50_000)
    if re.search(r"#(import|include|read|image)\b", src):
        raise ValueError("typst import/include/read/image are blocked (single-file only)")
    with tempfile.TemporaryDirectory() as td:
        (Path(td) / "main.typ").write_text(src, encoding="utf-8")
        out_path = Path(td) / f"out.{fmt}"
        rc, out, err = _run([_bin("typst"), "compile", "--root", td,
                             str(Path(td) / "main.typ"), str(out_path)],
                            cwd=td, timeout=60)
        data = out_path.read_bytes() if out_path.is_file() else b""
    result = {"exit_code": rc, "format": fmt, "bytes": len(data),
              "sha256": hashlib.sha256(data).hexdigest() if data else None,
              "stderr": err.strip()[:1000]}
    if fmt == "svg" and data:
        result["svg"] = data.decode("utf-8", "replace")[:MAX_OUT]
    if fmt == "pdf" and data and len(data) <= 300_000:
        result["pdf_base64"] = base64.b64encode(data).decode()
    return result


def _pastel_color(args):
    value = _text(args, "value", cap=100).strip()
    if not re.fullmatch(r"#?[0-9a-fA-F]{3,8}|[a-zA-Z ]{1,30}", value):
        raise ValueError("value must be a hex color or a color name")
    out = {}
    for fmt in ("hex", "rgb", "hsl"):
        rc, o, err = _run([_bin("pastel"), "format", fmt, value])
        out[fmt] = o.strip()
        out["exit_code"] = rc
    return out


def _oxipng_optimize(args):
    raw = base64.b64decode(_text(args, "png_base64", cap=3_000_000), validate=True)
    if len(raw) > 2_000_000 or not raw.startswith(b"\x89PNG"):
        raise ValueError("png_base64 must be a PNG up to 2MB")
    with tempfile.TemporaryDirectory() as td:
        src, dst = Path(td) / "in.png", Path(td) / "out.png"
        src.write_bytes(raw)
        rc, out, err = _run([_bin("oxipng"), "-o", "2", "--strip", "safe",
                             str(src), "--out", str(dst)], cwd=td, timeout=60)
        data = dst.read_bytes() if dst.is_file() else b""
    return {"exit_code": rc, "input_bytes": len(raw), "output_bytes": len(data),
            "saved_percent": round(100 * (1 - len(data) / len(raw)), 2) if data else None,
            "png_base64": base64.b64encode(data).decode() if data else None,
            "stderr": err.strip()[:500]}


def _resvg_svg_to_png(args):
    svg = _text(args, "svg", cap=100_000)
    if re.search(r"(href|xlink:href)\s*=\s*[\"'](https?:|file:|/)", svg, re.I):
        raise ValueError("external references in SVG are blocked")
    width = max(16, min(int(args.get("width") or 512), 2048))
    with tempfile.TemporaryDirectory() as td:
        src, dst = Path(td) / "in.svg", Path(td) / "out.png"
        src.write_text(svg, encoding="utf-8")
        rc, out, err = _run([_bin("resvg"), "--resources-dir", td,
                             "-w", str(width), str(src), str(dst)], cwd=td)
        data = dst.read_bytes() if dst.is_file() else b""
    dims = struct.unpack(">II", data[16:24]) if data[:8] == b"\x89PNG\r\n\x1a\n" else None
    return {"exit_code": rc, "png_bytes": len(data),
            "width": dims[0] if dims else None, "height": dims[1] if dims else None,
            "png_base64": base64.b64encode(data).decode() if 0 < len(data) <= 500_000 else None,
            "stderr": err.strip()[:500]}


def _zola_build(args):
    title = _text(args, "title", cap=200).strip() or "Sable Site"
    body = _text(args, "markdown", cap=50_000)
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "content").mkdir()
        (root / "templates").mkdir()
        (root / "config.toml").write_text(
            f'base_url = "https://example.invalid"\ntitle = {json.dumps(title, ensure_ascii=False)}\n'
            'compile_sass = false\ngenerate_feeds = false\n', encoding="utf-8")
        (root / "templates" / "index.html").write_text(
            "<!doctype html><title>{{ config.title }}</title>"
            "<h1>{{ config.title }}</h1>{{ section.content | safe }}", encoding="utf-8")
        (root / "templates" / "page.html").write_text(
            "<!doctype html><title>{{ page.title }}</title>{{ page.content | safe }}",
            encoding="utf-8")
        (root / "content" / "_index.md").write_text(
            "+++\ntitle = \"home\"\n+++\n\n" + body, encoding="utf-8")
        rc, out, err = _run([_bin("zola"), "build", "--output-dir", str(root / "public")],
                            cwd=td, timeout=60)
        index = root / "public" / "index.html"
        html = index.read_text(encoding="utf-8", errors="replace") if index.is_file() else ""
        files = sorted(str(p.relative_to(root / "public"))
                       for p in (root / "public").rglob("*") if p.is_file())[:50] \
            if (root / "public").exists() else []
    return {"exit_code": rc, "files": files, "index_html": html[:20000],
            "stderr": err.strip()[:1000]}


def _xh_offline(args):
    method = str(args.get("method") or "GET").upper()
    if method not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        raise ValueError("method must be GET/POST/PUT/PATCH/DELETE")
    url = _text(args, "url", cap=2000).strip()
    if not re.fullmatch(r"https://[A-Za-z0-9.\-]+(:\d+)?(/[^\s]*)?", url):
        raise ValueError("url must be an https URL (offline preview only)")
    fields = args.get("json_fields") or {}
    if not isinstance(fields, dict) or len(fields) > 20:
        raise ValueError("json_fields must be an object with at most 20 fields")
    argv = [_bin("xh"), "--offline", "--ignore-stdin", "--print=HB", method, url]
    for k, v in fields.items():
        if not re.fullmatch(r"[A-Za-z0-9_\-]{1,64}", str(k)):
            raise ValueError(f"bad field name: {k}")
        argv.append(f"{k}={str(v)[:500]}")
    rc, out, err = _run(argv)
    return {"exit_code": rc, "request_preview": out.strip()[:8000],
            "network_used": False, "stderr": err.strip()[:500]}


_VALE_STYLE = """extends: existence
message: "Avoid '%s' -- say it directly."
level: warning
ignorecase: true
tokens:
  - TODO
  - FIXME
  - very
  - really
  - just
  - basically
"""


def _vale_lint(args):
    text = _text(args, cap=50_000)
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "styles" / "Sable").mkdir(parents=True)
        (root / "styles" / "Sable" / "Direct.yml").write_text(_VALE_STYLE, encoding="utf-8")
        (root / ".vale.ini").write_text(
            "StylesPath = styles\nMinAlertLevel = suggestion\n"
            "[*.md]\nBasedOnStyles = Sable\n", encoding="utf-8")
        doc = root / "doc.md"
        doc.write_text(text, encoding="utf-8")
        rc, out, err = _run([_bin("vale"), "--config", str(root / ".vale.ini"),
                             "--output", "JSON", str(doc)], cwd=td)
    alerts = []
    try:
        data = json.loads(out or "{}")
        for items in data.values():
            for a in items:
                alerts.append({"check": a.get("Check"), "message": a.get("Message"),
                               "line": a.get("Line"), "match": a.get("Match")})
    except Exception:
        pass
    return {"exit_code": rc, "alerts": alerts, "alert_count": len(alerts),
            "stderr": err.strip()[:500]}


def _minisign_sign_verify(args):
    text = _text(args, cap=50_000)
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        pub, sec, doc = root / "key.pub", root / "key.sec", root / "doc.txt"
        doc.write_text(text, encoding="utf-8")
        rc1, o1, e1 = _run([_bin("minisign"), "-G", "-W", "-p", str(pub), "-s", str(sec)], cwd=td)
        rc2, o2, e2 = _run([_bin("minisign"), "-S", "-W", "-s", str(sec), "-m", str(doc)], cwd=td)
        rc3, o3, e3 = _run([_bin("minisign"), "-V", "-p", str(pub), "-m", str(doc)], cwd=td)
        pub_text = pub.read_text() if pub.is_file() else ""
        sec_text = sec.read_text() if sec.is_file() else ""
        sig = next((root / n for n in ("doc.txt.minisig2", "doc.txt.minisig")
                        if (root / n).is_file()), root / "doc.txt.minisig2")
        sig_text = sig.read_text() if sig.is_file() else ""
    return {"exit_code": rc3, "verified": rc3 == 0,
            "public_key_file": pub_text, "signature_file": sig_text,
            "secret_key_file": sec_text,
            "warning": "احفظ المفتاح السري عندك فقط؛ Sable لا يخزنه ولا يسجله",
            "stderr": (e1 + e2 + e3).strip()[:500]}


def _restic_backup(args):
    text = _text(args, cap=50_000)
    password = str(args.get("password") or "")
    if len(password) < 8:
        raise ValueError("password (min 8 chars) is required; it is used once and never stored")
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        repo, doc = root / "repo", root / "note.txt"
        doc.write_text(text, encoding="utf-8")
        env = {"RESTIC_PASSWORD": password, "RESTIC_REPOSITORY": str(repo)}
        rc1, o1, e1 = _run([_bin("restic"), "init"], cwd=td, extra_env=env)
        rc2, o2, e2 = _run([_bin("restic"), "backup", "--json", str(doc)], cwd=td, extra_env=env)
        rc3, o3, e3 = _run([_bin("restic"), "snapshots", "--json"], cwd=td, extra_env=env)
    snapshot_id = None
    for line in o2.splitlines():
        try:
            ev = json.loads(line)
            if ev.get("message_type") == "summary":
                snapshot_id = ev.get("snapshot_id")
        except Exception:
            pass
    snaps = []
    try:
        snaps = [{"id": s.get("short_id"), "time": s.get("time"),
                  "paths": s.get("paths")} for s in json.loads(o3 or "[]")]
    except Exception:
        pass
    return {"exit_code": rc3, "snapshot_id": snapshot_id, "snapshots": snaps,
            "ephemeral": True,
            "note": "مستودع مؤقت حُذف بعد التجربة؛ النسخ الدائم يحتاج مساحة عملك وموافقتك",
            "stderr": (e1 + e2 + e3).strip()[:500]}


_SBOM_FILES = {"requirements.txt", "package.json", "package-lock.json",
               "Cargo.toml", "Cargo.lock", "go.mod", "go.sum", "pyproject.toml",
               "Gemfile.lock", "composer.lock", "pom.xml"}


def _syft_sbom(args):
    files = args.get("files")
    if not isinstance(files, dict) or not files or len(files) > 10:
        raise ValueError("files must be an object of manifest name -> content (max 10)")
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        for name, content in files.items():
            if name not in _SBOM_FILES:
                raise ValueError(f"unsupported manifest file: {name}")
            (root / name).write_text(str(content)[:MAX_TEXT], encoding="utf-8")
        rc, out, err = _run([_bin("syft"), "scan", f"dir:{td}",
                             "-o", "syft-json", "-q"], cwd=td, timeout=90)
    packages = []
    try:
        data = json.loads(out or "{}")
        for a in data.get("artifacts", [])[:200]:
            packages.append({"name": a.get("name"), "version": a.get("version"),
                             "type": a.get("type"), "language": a.get("language")})
    except Exception:
        pass
    return {"exit_code": rc, "packages": packages, "package_count": len(packages),
            "stderr": err.strip()[:500]}


def _d2_diagram(args):
    src = _text(args, "source", cap=50_000)
    if re.search(r"@|import", src):
        raise ValueError("d2 imports are blocked (single diagram only)")
    with tempfile.TemporaryDirectory() as td:
        src_p, out_p = Path(td) / "in.d2", Path(td) / "out.svg"
        src_p.write_text(src, encoding="utf-8")
        rc, out, err = _run([_bin("d2"), str(src_p), str(out_p)], cwd=td, timeout=60)
        svg = out_p.read_text(encoding="utf-8", errors="replace") if out_p.is_file() else ""
    return {"exit_code": rc, "svg_bytes": len(svg.encode()),
            "svg": svg[:MAX_OUT], "stderr": err.strip()[:1000]}


def _piper_speak(args):
    text = _text(args, cap=500).strip()
    if re.search(r"[\u0600-\u06FF]", text):
        raise ValueError(
            "piper has no Arabic female voice (Arabic voice is male-only); "
            "Arabic speech uses the browser female voice by default")
    model = ROOT / "voices" / "en_US-lessac-medium.onnx"
    if not model.is_file():
        raise ValueError("piper female voice model missing (run the installer)")
    with tempfile.TemporaryDirectory() as td:
        wav_path = Path(td) / "out.wav"
        rc, out, err = _run(
            [str(BIN / "piper-home" / "piper"), "--model", str(model),
             "--espeak_data", str(BIN / "piper-home" / "espeak-ng-data"),
             "--output_file", str(wav_path)],
            stdin_text=text, cwd=td, timeout=60, extra_env={"LD_LIBRARY_PATH": str(BIN / "piper-home")})
        data = wav_path.read_bytes() if wav_path.is_file() else b""
    duration = None
    if data:
        try:
            with wave.open(io.BytesIO(data)) as w:
                duration = round(w.getnframes() / w.getframerate(), 2)
        except Exception:
            pass
    return {"exit_code": rc, "voice": "en_US-lessac-medium (female, local)",
            "wav_bytes": len(data), "duration_seconds": duration,
            "wav_base64": base64.b64encode(data).decode() if 0 < len(data) <= 2_000_000 else None,
            "stderr": err.strip()[:500]}


def _godot_check(args):
    code = _text(args, "code", cap=50_000)
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "project.godot").write_text(
            '; Engine configuration file.\nconfig_version=5\n\n[application]\n'
            'config/name="SableCheck"\n', encoding="utf-8")
        (root / "script.gd").write_text(code, encoding="utf-8")
        rc, out, err = _run(
            [_bin("godot"), "--headless", "--path", td,
             "--check-only", "--script", "res://script.gd"],
            cwd=td, timeout=90,
            extra_env={"HOME": td, "XDG_DATA_HOME": td, "XDG_CACHE_HOME": td})
    combined = (out + "\n" + err).strip()
    return {"exit_code": rc, "ok": rc == 0, "output": combined[:4000]}


_OPS = {
    ("ruff", "lint_python"): _ruff_lint,
    ("ripgrep", "search_text"): _rg_search,
    ("jq", "query"): _jq_query,
    ("typst", "compile_svg"): lambda a: _typst_compile(a, "svg"),
    ("typst", "compile_pdf"): lambda a: _typst_compile(a, "pdf"),
    ("pastel", "color"): _pastel_color,
    ("oxipng", "optimize_png"): _oxipng_optimize,
    ("resvg", "svg_to_png"): _resvg_svg_to_png,
    ("zola", "build_site"): _zola_build,
    ("xh", "offline_request"): _xh_offline,
    ("vale", "lint_text"): _vale_lint,
    ("minisign", "sign_verify"): _minisign_sign_verify,
    ("restic", "backup_text"): _restic_backup,
    ("syft", "sbom_files"): _syft_sbom,
    ("d2", "diagram_svg"): _d2_diagram,
    ("piper", "speak_female"): _piper_speak,
    ("godot", "check_script"): _godot_check,
}
