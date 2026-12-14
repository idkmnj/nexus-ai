"""GitHub batches 4-7 for Sable (2026-12-14, until 21:00 Baghdad).

24 medium, permissively licensed (MPL-2.0 for OpenTofu noted), key-free
tools downloaded from GitHub releases only, hash-pinned in
tools/github-batch{4,5,6,7}/manifest.json, licenses kept beside them.
They duplicate none of batches 1-3 (33 tools) and cover every domain:

  batch 4 programming/data/quality: bat, shfmt, taplo, actionlint, cue, dasel
  batch 5 media/design/web/docs/archive/files:
          minify, glow, marp, caddy, ouch, eza
  batch 6 math/3d/geo/writing/web-quality/media:
          fend, gltfpack, pmtiles, typos, biome, avifenc
  batch 7 protection/iac/security/devops/database:
          cyclonedx, tfsec, revive, tofu, kustomize, litestream

Safety contract -- NO auto-allow, NO keys, NO network, NO shell:
every run needs explicit per-call approval (approved=true); guests and
cloud multi-user exec refused; fixed argv; scrubbed env; capped
inputs/outputs/timeouts; supplied files only in fresh temp dirs that are
deleted after; archive listing only (no extraction); litestream replica
is a temp local dir; caddy/tofu only format (never serve/apply).
"""
import base64
import hashlib
import json
import re
import sqlite3
import subprocess
import tempfile
from pathlib import Path

BASE = Path(__file__).resolve().parents[2] / "tools"
MAX_TEXT = 200_000
MAX_OUT = 60_000
TIMEOUT = 40


def _t(batch, repo, tag, lic, domain, benefit, ops, binname=None):
    return {"batch": batch, "repo": repo, "tag": tag, "license": lic,
            "domain": domain, "benefit_ar": benefit, "ops": ops,
            "bin": binname or ""}


TOOLS = {
    # batch 4
    "bat": _t(4, "sharkdp/bat", "v0.27.0", "MIT OR Apache-2.0", "programming",
              "عرض كود ملوّن مقروء مع ترقيم أسطر", ["version", "highlight"]),
    "shfmt": _t(4, "mvdan/sh", "v3.12.0", "BSD-3-Clause", "programming",
                "تنسيق سكربتات Shell بثبات", ["version", "format_shell"]),
    "taplo": _t(4, "tamasfe/taplo", "0.10.0", "MIT", "data",
                "تنسيق وتدقيق TOML (إعدادات المشاريع)", ["version", "format_toml"]),
    "actionlint": _t(4, "rhysd/actionlint", "v1.7.7", "MIT", "devops",
                     "تدقيق GitHub Actions قبل ما تفشل بالسحابة",
                     ["version", "lint_workflow"]),
    "cue": _t(4, "cue-lang/cue", "v0.14.1", "Apache-2.0", "data",
              "تحقق من الإعدادات بمخطط CUE صارم", ["version", "format_cue", "vet"]),
    "dasel": _t(4, "TomWright/dasel", "v2.8.1", "MIT", "data",
                "استعلام JSON/YAML/TOML/XML بمحدد واحد", ["version", "query"]),
    # batch 5
    "minify": _t(5, "tdewolff/minify", "v2.24.3", "MIT", "web",
                 "تصغير HTML/CSS/JS/JSON/SVG لتسريع الموقع", ["version", "minify"]),
    "glow": _t(5, "charmbracelet/glow", "v2.1.1", "MIT", "documents",
               "عرض Markdown مقروء بالترمنال", ["version", "render_markdown"]),
    "marp": _t(5, "marp-team/marp-cli", "v4.2.3", "MIT", "documents",
               "تحويل Markdown إلى شرائح عرض HTML", ["version", "slides_html"]),
    "caddy": _t(5, "caddyserver/caddy", "v2.10.2", "Apache-2.0", "web",
                "تنسيق Caddyfile (بلا تشغيل خادم)", ["version", "format_caddyfile"]),
    "ouch": _t(5, "ouch-org/ouch", "0.6.1", "MIT OR Apache-2.0", "archive",
               "ضغط نص/ملفات وقراءة قائمة أرشيف بلا فك", ["version", "compress_text", "list_archive"]),
    "eza": _t(5, "eza-community/eza", "v0.23.4", "MIT", "files",
              "عرض شجرة ملفات واضحة", ["version", "tree"]),
    # batch 6
    "fend": _t(6, "printfn/fend", "v1.5.6", "MIT", "math",
               "حاسبة بوحدات وتحويلات (طول/كتلة/عملات رمزية)", ["version", "calc"]),
    "gltfpack": _t(6, "zeux/meshoptimizer", "v0.24", "MIT", "3d",
                   "ضغط وتحسين نماذج glTF إلى GLB", ["version", "pack_gltf"]),
    "pmtiles": _t(6, "protomaps/go-pmtiles", "v1.28.2", "BSD-3-Clause", "geo",
                  "خرائط PMTiles: تحويل MBTiles وفحص الأرشيف", ["version", "convert_mbtiles", "show"]),
    "typos": _t(6, "crate-ci/typos", "v1.40.0", "MIT OR Apache-2.0", "writing",
                "كشف أخطاء إملائية بالكود والنص", ["version", "check_text"]),
    "biome": _t(6, "biomejs/biome", "@biomejs/biome@2.3.0",
                "MIT OR Apache-2.0", "web-quality",
                "تنسيق وتدقيق JS/TS/JSON/CSS بسرعة", ["version", "format_code", "lint_code"]),
    "avifenc": _t(6, "AOMediaCodec/libavif", "v1.3.0", "BSD-2-Clause", "media",
                  "ترميز صور AVIF أصغر من JPEG/PNG", ["version", "encode_png"]),
    # batch 7
    "cyclonedx": _t(7, "CycloneDX/cyclonedx-cli", "v0.30.0", "Apache-2.0",
                    "protection", "التحقق من SBOM بصيغة CycloneDX",
                    ["version", "validate_sbom"]),
    "tfsec": _t(7, "aquasecurity/tfsec", "v1.28.14", "MIT", "security",
                "فحص Terraform عن إعدادات خطرة", ["version", "scan_tf"]),
    "revive": _t(7, "mgechev/revive", "v1.7.0", "MIT", "programming",
                 "تدقيق كود Go بقواعد واضحة", ["version", "lint_go"]),
    "tofu": _t(7, "opentofu/opentofu", "v1.10.6", "MPL-2.0", "iac",
               "تنسيق ملفات OpenTofu/Terraform (بلا apply)", ["version", "format_hcl"]),
    "kustomize": _t(7, "kubernetes-sigs/kustomize", "kustomize/v5.7.1",
                    "Apache-2.0", "devops",
                    "بناء Kubernetes manifests من طبقات", ["version", "build"]),
    "litestream": _t(7, "benbjohnson/litestream", "v0.3.13", "Apache-2.0",
                     "database", "نسخ SQLite واسترجاعه والتحقق منه محلياً",
                     ["version", "backup_restore_sqlite"]),
}
for _name, _meta in TOOLS.items():
    _meta["bin"] = _meta["bin"] or _name

REJECTED = [
    {"name": "gosec (batch 7 first pick)",
     "why": "downloaded and run: needs a Go toolchain that is not on this "
            "machine (files=0); replaced by revive which really lints Go"},
    {"name": "helm / libwebp cwebp (first picks)",
     "why": "no such GitHub release assets (404 verified); replaced by "
            "kustomize / avifenc with verified assets"},
    {"name": "pandoc/shellcheck/hadolint (GPL), terraform (BUSL)",
     "why": "copyleft/restricted; permissive or MPL-noted only"},
    {"name": "trivy/grype (vuln DB network + huge), yt-dlp (downloading)",
     "why": "network/DB weight or download surface; defensive local only"},
    {"name": "offensive scanners, unrestricted models, leaked prompts",
     "why": "fixed refusal, unchanged"},
]

_VERSION_ARGS = {
    "cue": ["version"], "gltfpack": ["-h"], "pmtiles": ["--help"],
    "kustomize": ["version"], "litestream": ["version"],
    "revive": ["-version"], "avifenc": ["--version"],
    "eza": ["--version"], "tfsec": ["--version"],
}


def _root(batch):
    return BASE / f"github-batch{batch}"


def _bin(name):
    meta = TOOLS[name]
    b = _root(meta["batch"]) / "bin" / meta["bin"]
    if not b.is_file():
        raise ValueError(f"{name} binary missing (not downloaded here)")
    return str(b)


def _manifest(batch):
    try:
        return json.loads((_root(batch) / "manifest.json")
                          .read_text(encoding="utf-8")).get("tools", {})
    except Exception:
        return {}


def status(batch=None):
    mans = {b: _manifest(b) for b in (4, 5, 6, 7)}
    out = []
    for name, meta in TOOLS.items():
        if batch and meta["batch"] != batch:
            continue
        b = _root(meta["batch"]) / "bin" / meta["bin"]
        entry = dict(meta, name=name, present=b.is_file(),
                     binary_bytes=b.stat().st_size if b.is_file() else None)
        entry.update({k: mans[meta["batch"]].get(name, {}).get(k) for k in
                      ("asset", "asset_bytes", "asset_sha256",
                       "upstream_checksum_verified", "binary_sha256")})
        out.append(entry)
    return {"batch": f"github-{batch}" if batch else "github-4-7",
            "tools": out, "rejected": REJECTED,
            "rules": {"auto_allow": False, "approval_per_run": True,
                      "keys_required": False, "shell": False,
                      "network": False, "env_scrubbed": True,
                      "max_text_chars": MAX_TEXT}}


def verify_hashes():
    results = {}
    for batch in (4, 5, 6, 7):
        for name, info in _manifest(batch).items():
            checks = {}
            asset = _root(batch) / "downloads" / info.get("asset", "")
            if asset.is_file() and info.get("asset_sha256"):
                checks["asset"] = hashlib.sha256(
                    asset.read_bytes()).hexdigest() == info["asset_sha256"]
            if name in TOOLS:
                b = _root(batch) / "bin" / TOOLS[name]["bin"]
                if b.is_file() and info.get("binary_sha256"):
                    checks["binary"] = hashlib.sha256(
                        b.read_bytes()).hexdigest() == info["binary_sha256"]
            results[name] = checks
    return results


def _env(home="/tmp"):
    return {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": home,
            "NO_COLOR": "1", "TERM": "dumb", "GOCACHE": home + "/gocache",
            "CHECKPOINT_DISABLE": "1", "TF_IN_AUTOMATION": "1"}


def _run(argv, stdin_text="", timeout=TIMEOUT, cwd=None, home="/tmp"):
    try:
        p = subprocess.run(argv, input=stdin_text.encode(),
                           capture_output=True, timeout=timeout,
                           env=_env(home), cwd=cwd)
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


def _b64(args, key, max_bytes=600_000):
    raw = str(args.get(key) or "")
    if not raw or len(raw) > max_bytes * 4 // 3 + 100:
        raise ValueError(f"{key} required (max ~{max_bytes} bytes decoded)")
    try:
        return base64.b64decode(raw, validate=True)
    except Exception:
        raise ValueError(f"{key} is not valid base64")


_SAFE_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-]{0,80}$")


def _write_files(td, files, max_files=50):
    if not isinstance(files, dict) or not files or len(files) > max_files:
        raise ValueError(f"files must be an object of 1..{max_files} entries")
    total = 0
    for name, content in files.items():
        parts = str(name).split("/")
        if len(parts) > 5 or any(not _SAFE_NAME.match(p) or p in (".", "..")
                                 for p in parts):
            raise ValueError(f"unsafe file name: {name}")
        text = str(content)
        total += len(text)
        if total > MAX_TEXT:
            raise ValueError("files too large in total")
        p = Path(td).joinpath(*parts)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


def _version(name):
    argv = [_bin(name)] + _VERSION_ARGS.get(name, ["--version"])
    rc, out, err = _run(argv)
    lines = [ln.strip() for ln in (out + "\n" + err).splitlines()
             if ln.strip() and "Trivy family" not in ln
             and "=====" not in ln]
    return {"version": lines[0] if lines else "", "exit_code": rc}


def run(user, body):
    """Run one batch 4-7 tool. Approval per call; never auto-allowed."""
    if not isinstance(body, dict) or body.get("approved") is not True:
        raise PermissionError(
            "approval_required: github batch 4-7 tools run only with "
            "explicit visible approval per call (approved=true); "
            "there is no auto-allow")
    if str(user).startswith("g_"):
        raise PermissionError(
            "guest_limited: github tools need a real account")
    from .security import cloud_exec_disabled
    if cloud_exec_disabled():
        raise PermissionError(
            "cloud_exec_disabled: tool execution is disabled in cloud "
            "multi-user mode")
    name = str(body.get("tool") or "")
    if name not in TOOLS:
        raise ValueError(f"unknown github batch 4-7 tool: {name}")
    args = body.get("args") or {}
    if not isinstance(args, dict):
        raise ValueError("args must be an object")
    op = str(args.get("op") or "version")
    if op not in TOOLS[name]["ops"]:
        raise ValueError(f"op {op} not allowed for {name}; "
                         f"allowed: {TOOLS[name]['ops']}")
    result = _version(name) if op == "version" else _OPS[(name, op)](args)
    try:
        from . import db
        db.audit(user, f"github_batch{TOOLS[name]['batch']}.run",
                 f"{name}:{op}")
    except Exception:
        pass
    return {"tool": name, "op": op, "result": result}


# ------------------------------------------------------------------- ops
def _bat(args):
    lang = str(args.get("language") or "python")
    if lang not in ("python", "javascript", "typescript", "rust", "go",
                    "bash", "json", "yaml", "toml", "markdown", "html",
                    "css", "sql", "text"):
        raise ValueError("language not in whitelist")
    rc, out, err = _run([_bin("bat"), "--language", lang, "--color=never",
                         "--style=numbers", "--paging=never", "-"],
                        stdin_text=_text(args))
    return {"exit_code": rc, "highlighted": out, "stderr": err.strip()[:300]}


def _simple_stdin(name, argv, key="text"):
    def fn(args):
        rc, out, err = _run([_bin(name)] + argv, stdin_text=_text(args, key))
        return {"exit_code": rc, "output": out,
                "stderr": err.strip()[:1000]}
    return fn


def _actionlint(args):
    rc, out, err = _run([_bin("actionlint"), "-shellcheck=",
                         "-pyflakes=", "-oneline",
                         "-stdin-filename", ".github/workflows/ci.yml",
                         "-"],
                        stdin_text=_text(args, "workflow"))
    return {"exit_code": rc, "ok": rc == 0,
            "findings": [ln for ln in out.splitlines() if ln.strip()][:50],
            "stderr": err.strip()[:500]}


def _cue_vet(args):
    with tempfile.TemporaryDirectory() as td:
        Path(td, "schema.cue").write_text(_text(args, "schema"),
                                          encoding="utf-8")
        Path(td, "data.json").write_text(_text(args, "data"),
                                         encoding="utf-8")
        rc, out, err = _run([_bin("cue"), "vet", "schema.cue", "data.json"],
                            cwd=td)
    return {"exit_code": rc, "valid": rc == 0,
            "output": (out + err).strip()[:2000]}


_SELECTOR = re.compile(r"^\.?[A-Za-z0-9_\-\.\[\] ]{1,120}$")


def _dasel(args):
    fmt = str(args.get("format") or "json")
    if fmt not in ("json", "yaml", "toml", "xml", "csv"):
        raise ValueError("format must be json|yaml|toml|xml|csv")
    sel = str(args.get("selector") or ".")
    if not _SELECTOR.match(sel) or sel.startswith("-"):
        raise ValueError("selector must be a simple path")
    rc, out, err = _run([_bin("dasel"), "-r", fmt, "-w", "json", sel],
                        stdin_text=_text(args))
    return {"exit_code": rc, "output": out.strip(),
            "stderr": err.strip()[:500]}


def _minify(args):
    kind = str(args.get("type") or "html")
    if kind not in ("html", "css", "js", "json", "svg", "xml"):
        raise ValueError("type must be html|css|js|json|svg|xml")
    text = _text(args)
    rc, out, err = _run([_bin("minify"), "--type", kind], stdin_text=text)
    return {"exit_code": rc, "output": out, "before": len(text),
            "after": len(out), "stderr": err.strip()[:300]}


def _marp(args):
    with tempfile.TemporaryDirectory() as td:
        Path(td, "slides.md").write_text(_text(args, "markdown"),
                                         encoding="utf-8")
        rc, out, err = _run([_bin("marp"), "slides.md", "-o", "slides.html",
                             "--no-stdin"], cwd=td, home=td, timeout=60)
        html = ""
        p = Path(td, "slides.html")
        if p.is_file():
            html = p.read_text(encoding="utf-8", errors="replace")
    title = re.search(r"<title>([^<]*)</title>", html)
    return {"exit_code": rc, "html_bytes": len(html.encode()),
            "title": title.group(1) if title else "",
            "html_preview": html[:2000], "stderr": err.strip()[:500]}


def _ouch_compress(args):
    fmt = str(args.get("format") or "zip")
    if fmt not in ("zip", "tar.gz"):
        raise ValueError("format must be zip|tar.gz")
    with tempfile.TemporaryDirectory() as td:
        Path(td, "sable.txt").write_text(_text(args), encoding="utf-8")
        out_name = f"out.{fmt}"
        rc, out, err = _run([_bin("ouch"), "compress", "sable.txt",
                             out_name, "-y"], cwd=td)
        data = Path(td, out_name).read_bytes() \
            if Path(td, out_name).is_file() else b""
    return {"exit_code": rc, "archive_bytes": len(data),
            "archive_base64": base64.b64encode(data).decode(),
            "sha256": hashlib.sha256(data).hexdigest(),
            "stderr": err.strip()[:300]}


def _ouch_list(args):
    data = _b64(args, "archive_base64")
    with tempfile.TemporaryDirectory() as td:
        Path(td, "a.zip").write_bytes(data)
        rc, out, err = _run([_bin("ouch"), "list", "a.zip"], cwd=td)
    return {"exit_code": rc, "listing": out.strip()[:4000],
            "extracted": False, "stderr": err.strip()[:300]}


def _eza(args):
    with tempfile.TemporaryDirectory() as td:
        _write_files(td, args.get("files"))
        rc, out, err = _run([_bin("eza"), "--tree", "--level=3",
                             td], cwd=td)
        tree = out.replace(td, ".")
    return {"exit_code": rc, "tree": tree.strip()[:4000],
            "stderr": err.strip()[:300]}


def _fend(args):
    expr = _text(args, "expression")
    if len(expr) > 300 or re.search(r"(;|&&|\|\||`|\$\()", expr):
        raise ValueError("expression too long or unsafe")
    rc, out, err = _run([_bin("fend")], stdin_text=expr + "\n")
    return {"exit_code": rc, "result": out.strip().splitlines()[-1]
            if out.strip() else "", "stderr": err.strip()[:300]}


def _gltfpack(args):
    with tempfile.TemporaryDirectory() as td:
        Path(td, "in.gltf").write_text(_text(args, "gltf"),
                                       encoding="utf-8")
        if args.get("bin_base64"):
            Path(td, "tri.bin").write_bytes(_b64(args, "bin_base64"))
            Path(td, "buffer.bin").write_bytes(_b64(args, "bin_base64"))
        rc, out, err = _run([_bin("gltfpack"), "-i", "in.gltf",
                             "-o", "out.glb"], cwd=td)
        data = Path(td, "out.glb").read_bytes() \
            if Path(td, "out.glb").is_file() else b""
    return {"exit_code": rc, "glb_bytes": len(data),
            "glb_magic": data[:4].decode("ascii", "replace"),
            "glb_base64": base64.b64encode(data).decode()
            if len(data) <= 300_000 else None,
            "stderr": (out + err).strip()[:500]}


def _pmtiles_convert(args):
    data = _b64(args, "mbtiles_base64")
    if not data.startswith(b"SQLite format 3"):
        raise ValueError("not an MBTiles SQLite file")
    with tempfile.TemporaryDirectory() as td:
        Path(td, "in.mbtiles").write_bytes(data)
        rc, out, err = _run([_bin("pmtiles"), "convert", "in.mbtiles",
                             "out.pmtiles"], cwd=td)
        pm = Path(td, "out.pmtiles").read_bytes() \
            if Path(td, "out.pmtiles").is_file() else b""
        show = ""
        if pm:
            _, show, _ = _run([_bin("pmtiles"), "show", "out.pmtiles"],
                              cwd=td)
    return {"exit_code": rc, "pmtiles_bytes": len(pm),
            "pmtiles_base64": base64.b64encode(pm).decode()
            if len(pm) <= 300_000 else None,
            "show": show.strip()[:2000], "stderr": err.strip()[:300]}


def _pmtiles_show(args):
    data = _b64(args, "pmtiles_base64")
    with tempfile.TemporaryDirectory() as td:
        Path(td, "in.pmtiles").write_bytes(data)
        rc, out, err = _run([_bin("pmtiles"), "show", "in.pmtiles"], cwd=td)
    return {"exit_code": rc, "show": out.strip()[:2000],
            "stderr": err.strip()[:300]}


def _typos(args):
    with tempfile.TemporaryDirectory() as td:
        Path(td, "text.txt").write_text(_text(args), encoding="utf-8")
        rc, out, err = _run([_bin("typos"), "--format", "brief",
                             "text.txt"], cwd=td)
    return {"exit_code": rc, "clean": rc == 0,
            "findings": (out + err).strip()[:3000]}


def _biome(mode):
    def fn(args):
        fname = str(args.get("filename") or "a.js")
        if not re.match(r"^[A-Za-z0-9_\-]+\.(js|ts|json|css|jsx|tsx)$",
                        fname):
            raise ValueError("filename must be a simple js/ts/json/css name")
        argv = [_bin("biome"), mode, f"--stdin-file-path={fname}"]
        rc, out, err = _run(argv, stdin_text=_text(args, "code"))
        return {"exit_code": rc, "output": out,
                "stderr": err.strip()[:1500]}
    return fn


def _avifenc(args):
    data = _b64(args, "png_base64")
    if not data.startswith(b"\x89PNG"):
        raise ValueError("not a PNG")
    quality = args.get("quality", 60)
    if not isinstance(quality, int) or not 0 <= quality <= 100:
        raise ValueError("quality must be 0..100")
    with tempfile.TemporaryDirectory() as td:
        Path(td, "in.png").write_bytes(data)
        rc, out, err = _run([_bin("avifenc"), "-q", str(quality),
                             "in.png", "out.avif"], cwd=td, timeout=60)
        avif = Path(td, "out.avif").read_bytes() \
            if Path(td, "out.avif").is_file() else b""
    return {"exit_code": rc, "avif_bytes": len(avif), "png_bytes": len(data),
            "avif_base64": base64.b64encode(avif).decode()
            if len(avif) <= 300_000 else None,
            "stderr": (out + err).strip()[:300]}


def _cyclonedx(args):
    text = _text(args, "sbom")
    json.loads(text)
    with tempfile.TemporaryDirectory() as td:
        Path(td, "bom.json").write_text(text, encoding="utf-8")
        rc, out, err = _run([_bin("cyclonedx"), "validate",
                             "--input-file", "bom.json"], cwd=td, home=td)
    return {"exit_code": rc, "valid": rc == 0,
            "output": (out + err).strip()[:1000]}


def _tfsec(args):
    with tempfile.TemporaryDirectory() as td:
        _write_files(td, args.get("files"))
        rc, out, err = _run([_bin("tfsec"), ".", "--format", "json",
                             "--no-colour"], cwd=td, home=td, timeout=60)
    results = []
    try:
        results = [{"rule_id": r.get("rule_id"),
                    "description": r.get("rule_description"),
                    "severity": r.get("severity")}
                   for r in (json.loads(out).get("results") or [])]
    except Exception:
        pass
    return {"exit_code": rc, "findings": results[:50],
            "finding_count": len(results), "stderr": err.strip()[:300]}


def _revive(args):
    with tempfile.TemporaryDirectory() as td:
        Path(td, "main.go").write_text(_text(args, "code"),
                                       encoding="utf-8")
        rc, out, err = _run([_bin("revive"), "-formatter", "friendly",
                             "main.go"], cwd=td, home=td)
    return {"exit_code": rc, "output": (out + err).strip()[:3000]}


def _kustomize(args):
    with tempfile.TemporaryDirectory() as td:
        _write_files(td, args.get("files"))
        rc, out, err = _run([_bin("kustomize"), "build", "."], cwd=td,
                            home=td)
    return {"exit_code": rc, "manifests": out[:MAX_OUT],
            "stderr": err.strip()[:500]}


def _litestream(args):
    data = _b64(args, "sqlite_base64")
    if not data.startswith(b"SQLite format 3"):
        raise ValueError("not a SQLite database")
    with tempfile.TemporaryDirectory() as td:
        dbp = Path(td, "app.db")
        dbp.write_bytes(data)
        con = sqlite3.connect(str(dbp))
        tables = [r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")]
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        con.close()
        replica = Path(td, "replica")
        rc, out, err = _run([_bin("litestream"), "replicate", "-exec",
                             "sleep 3", str(dbp),
                             f"file://{replica}"], cwd=td, home=td,
                            timeout=30)
        restored = Path(td, "restored.db")
        rc2, out2, err2 = _run([_bin("litestream"), "restore", "-o",
                                str(restored), f"file://{replica}"],
                               cwd=td, home=td)
        ok, rtables = False, []
        if restored.is_file():
            con = sqlite3.connect(str(restored))
            rtables = [r[0] for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")]
            ok = [t for t in rtables if not t.startswith("_litestream")] == tables
            con.close()
    return {"exit_code": rc, "restore_exit_code": rc2, "verified": ok,
            "tables": tables, "restored_tables": rtables,
            "stderr": (err + err2).strip()[-500:]}


_OPS = {
    ("bat", "highlight"): _bat,
    ("shfmt", "format_shell"): _simple_stdin("shfmt", []),
    ("taplo", "format_toml"): _simple_stdin("taplo", ["fmt", "-"]),
    ("actionlint", "lint_workflow"): _actionlint,
    ("cue", "format_cue"): _simple_stdin("cue", ["fmt", "-"]),
    ("cue", "vet"): _cue_vet,
    ("dasel", "query"): _dasel,
    ("minify", "minify"): _minify,
    ("glow", "render_markdown"): _simple_stdin(
        "glow", ["-s", "notty", "-w", "80", "-"], "markdown"),
    ("marp", "slides_html"): _marp,
    ("caddy", "format_caddyfile"): _simple_stdin("caddy", ["fmt", "-"]),
    ("ouch", "compress_text"): _ouch_compress,
    ("ouch", "list_archive"): _ouch_list,
    ("eza", "tree"): _eza,
    ("fend", "calc"): _fend,
    ("gltfpack", "pack_gltf"): _gltfpack,
    ("pmtiles", "convert_mbtiles"): _pmtiles_convert,
    ("pmtiles", "show"): _pmtiles_show,
    ("typos", "check_text"): _typos,
    ("biome", "format_code"): _biome("format"),
    ("biome", "lint_code"): _biome("lint"),
    ("avifenc", "encode_png"): _avifenc,
    ("cyclonedx", "validate_sbom"): _cyclonedx,
    ("tfsec", "scan_tf"): _tfsec,
    ("revive", "lint_go"): _revive,
    ("tofu", "format_hcl"): _simple_stdin("tofu", ["fmt", "-"]),
    ("kustomize", "build"): _kustomize,
    ("litestream", "backup_restore_sqlite"): _litestream,
}
