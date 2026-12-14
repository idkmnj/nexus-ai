"""GitHub batch 1 tools for Sable (2026-12-14, until 19:00 batch).

Nine medium/light, permissively licensed, key-free tools downloaded from
GitHub releases only, hash-checked (upstream checksums where published,
local SHA-256 otherwise), licenses kept under tools/github-batch1/licenses/:

  programming: uv (MIT OR Apache-2.0), just (CC0-1.0),
               hyperfine (MIT OR Apache-2.0)
  data:        duckdb (MIT), miller/mlr (BSD-2-Clause), yq (MIT)
  security:    zizmor (MIT), age (BSD-3-Clause), gitleaks (MIT)

Safety contract -- NO auto-allow, NO keys, NO heavy/dangerous surface:
- Every run needs explicit per-call approval (approved=true); nothing is
  persisted as an allow rule and there is no allowlist to flip on.
- Guests are refused; cloud multi-user exec gate is honoured.
- Fixed argv only, never a shell; child env is scrubbed (no API keys,
  tokens or HOME secrets are passed through); stdin text is size-capped;
  timeouts and output caps on every call; temp dirs are deleted after.
- Each tool exposes only narrow, useful operations (no arbitrary command
  passthrough): DuckDB is SELECT-only with external access disabled after
  the supplied CSV is loaded, zizmor runs --offline (no GitHub token),
  gitleaks scans stdin with redaction, age identities are never logged
  or stored.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "tools" / "github-batch1"
BIN = ROOT / "bin"
MAX_TEXT = 200_000
MAX_OUT = 60_000
TIMEOUT = 25

TOOLS = {
    "uv": {"repo": "astral-sh/uv", "tag": "0.13.15", "license": "MIT OR Apache-2.0",
           "domain": "programming", "bin": "uv",
           "benefit_ar": "مدير حزم وبايثون فائق السرعة: بيئات وتبعيات بلا انتظار",
           "ops": ["version", "python_list"]},
    "just": {"repo": "casey/just", "tag": "1.59.0", "license": "CC0-1.0",
             "domain": "programming", "bin": "just",
             "benefit_ar": "مشغّل مهام Justfile: أوامر المشروع موثقة وقابلة للاكتشاف",
             "ops": ["version", "list_recipes"]},
    "hyperfine": {"repo": "sharkdp/hyperfine", "tag": "v2.0.0",
                  "license": "MIT OR Apache-2.0", "domain": "programming",
                  "bin": "hyperfine",
                  "benefit_ar": "قياس أداء دقيق إحصائيا بدل التخمين",
                  "ops": ["version", "benchmark_python"]},
    "duckdb": {"repo": "duckdb/duckdb", "tag": "v2.0.1", "license": "MIT",
               "domain": "data", "bin": "duckdb",
               "benefit_ar": "SQL تحليلي سريع على CSV داخل الذاكرة بلا خادم",
               "ops": ["version", "sql_csv"]},
    "miller": {"repo": "johnkerl/miller", "tag": "v6.24.0",
               "license": "BSD-2-Clause", "domain": "data", "bin": "mlr",
               "benefit_ar": "معالجة CSV/JSON من سطر الأوامر: إحصاء وفرز وقص أعمدة",
               "ops": ["version", "csv_stats", "csv_sort"]},
    "yq": {"repo": "mikefarah/yq", "tag": "v4.55.1", "license": "MIT",
           "domain": "data", "bin": "yq",
           "benefit_ar": "استعلام وتحويل YAML/JSON بدقة jq",
           "ops": ["version", "query"]},
    "zizmor": {"repo": "zizmorcore/zizmor", "tag": "v1.33.1", "license": "MIT",
               "domain": "security", "bin": "zizmor",
               "benefit_ar": "تدقيق أمان GitHub Actions أوفلاين بلا توكن",
               "ops": ["version", "audit_workflow"]},
    "age": {"repo": "FiloSottile/age", "tag": "v1.4.0",
            "license": "BSD-3-Clause", "domain": "security", "bin": "age",
            "benefit_ar": "تشفير ملفات/نصوص حديث وبسيط بمفتاح عام",
            "ops": ["version", "keygen", "encrypt", "decrypt"]},
    "gitleaks": {"repo": "gitleaks/gitleaks", "tag": "v8.30.1",
                 "license": "MIT", "domain": "security", "bin": "gitleaks",
                 "benefit_ar": "كشف الأسرار المسربة في النص/الكود مع حجبها",
                 "ops": ["version", "scan_text"]},
}

REJECTED = [
    {"name": "anchore/syft + grype, aquasecurity/trivy",
     "why": "binaries/DB heavy (syft asset alone 31MB, ~90MB unpacked); batch is light-only"},
    {"name": "XAMPPRocky/tokei v14/v15",
     "why": "MIT OR Apache-2.0 but latest releases ship no linux binary asset; compiling = heavy toolchain"},
    {"name": "Wilfred/difftastic",
     "why": "MIT but repo ~1.7GB test corpus; not light for this batch"},
    {"name": "trufflehog (AGPL), shellcheck/hadolint (GPL)",
     "why": "copyleft not accepted for bundling into Sable in this batch"},
    {"name": "nuclei / offensive scanners",
     "why": "dangerous surface; defensive tools only"},
    {"name": "PyCQA/bandit, simonw/sqlite-utils",
     "why": "Apache-2.0 and good, but Python deps would come from PyPI; batch is GitHub-only downloads"},
]


def _manifest():
    p = ROOT / "manifest.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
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
    return {"batch": "github-1", "tools": out, "rejected": REJECTED,
            "rules": {"auto_allow": False, "approval_per_run": True,
                      "keys_required": False, "shell": False,
                      "env_scrubbed": True, "max_text_chars": MAX_TEXT}}


def _env():
    # Scrubbed: no API keys/tokens from the server process reach children.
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


def _text(args, key="text", required=True):
    v = args.get(key)
    if v is None:
        if required:
            raise ValueError(f"{key} is required")
        return ""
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
    argv = [_bin(name), "version"] if name == "gitleaks" else [_bin(name), "--version"]
    rc, out, err = _run(argv)
    return {"version": (out or err).strip().splitlines()[0] if (out or err).strip() else "",
            "exit_code": rc}


_FIELD = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\- ]{0,63}$")


def run(user, body):
    """Run one batch-1 tool. Approval is per call; never auto-allowed."""
    if not isinstance(body, dict) or body.get("approved") is not True:
        raise PermissionError(
            "approval_required: github-batch1 tools run only with explicit "
            "visible approval per call (approved=true); there is no auto-allow")
    if str(user).startswith("g_"):
        raise PermissionError("guest_limited: github-batch1 tools need a real account")
    from .security import cloud_exec_disabled
    if cloud_exec_disabled():
        raise PermissionError("cloud_exec_disabled: tool execution is disabled in cloud multi-user mode")
    name = str(body.get("tool") or "")
    if name not in TOOLS:
        raise ValueError(f"unknown github-batch1 tool: {name}")
    args = body.get("args") or {}
    if not isinstance(args, dict):
        raise ValueError("args must be an object")
    op = str(args.get("op") or "version")
    if op not in TOOLS[name]["ops"]:
        raise ValueError(f"op {op} not allowed for {name}; allowed: {TOOLS[name]['ops']}")
    if op == "version":
        result = _version(name)
    else:
        result = _OPS[(name, op)](args)
    try:
        from . import db
        db.audit(user, "github_batch1.run", f"{name}:{op}")  # never args/secrets
    except Exception:
        pass
    return {"tool": name, "op": op, "result": result}


# ------------------------------------------------------------------- ops
def _uv_python_list(args):
    rc, out, err = _run([_bin("uv"), "python", "list", "--only-installed",
                         "--no-python-downloads"])
    return {"exit_code": rc, "installed_pythons": out.strip().splitlines()[:20],
            "stderr": err.strip()[:500]}


def _just_list(args):
    text = _text(args)
    with tempfile.TemporaryDirectory() as td:
        jf = Path(td) / "justfile"
        jf.write_text(text, encoding="utf-8")
        rc, out, err = _run([_bin("just"), "--justfile", str(jf),
                             "--working-directory", td, "--list"], cwd=td)
    return {"exit_code": rc, "recipes": out.strip(), "stderr": err.strip()[:1000]}


def _hyperfine_benchmark(args):
    code = _text(args, "code")
    if len(code) > 5000:
        raise ValueError("code too large for benchmark (max 5000 chars)")
    runs = max(2, min(int(args.get("runs") or 3), 10))
    with tempfile.TemporaryDirectory() as td:
        rc, out, err = _run(
            [_bin("hyperfine"), "--runs", str(runs), "--warmup", "1",
             "--export-json", str(Path(td) / "bench.json"),
             f"{sys.executable} -c {json.dumps(code)}"],
            timeout=60, cwd=td)
        data = {}
        bp = Path(td) / "bench.json"
        if bp.is_file():
            data = json.loads(bp.read_text())
    bench = (data.get("results") or [{}])[0]
    times = [m["time_wall_clock"]["value"] for m in bench.get("measurements", [])
             if isinstance(m.get("time_wall_clock"), dict)]
    if not times and bench.get("mean") is not None:  # hyperfine v1 schema
        times = [bench["mean"]]
    import statistics
    return {"exit_code": rc, "runs": runs,
            "mean_seconds": statistics.fmean(times) if times else None,
            "stddev_seconds": statistics.pstdev(times) if len(times) > 1 else 0.0,
            "min_seconds": min(times) if times else None,
            "max_seconds": max(times) if times else None,
            "stderr": err.strip()[:500]}


_SQL_FORBIDDEN = re.compile(
    r"\b(attach|copy|install|load|pragma|create|insert|update|delete|drop|"
    r"alter|export|import|call|set|reset|vacuum|checkpoint|read_csv|"
    r"read_csv_auto|read_file|read_text|read_blob|read_parquet|read_json|"
    r"read_json_auto|st_read|glob|http_get)\b|https?://|['\"]/", re.I)


def _duckdb_sql_csv(args):
    csv_text = _text(args, "csv")
    sql = _text(args, "sql").strip().rstrip(";").strip()
    if not re.match(r"(?is)^(select|with)\b", sql) or ";" in sql \
            or _SQL_FORBIDDEN.search(sql):
        raise ValueError("sql must be a single read-only SELECT/WITH over table t")
    with tempfile.TemporaryDirectory() as td:
        data = Path(td) / "data.csv"
        data.write_text(csv_text, encoding="utf-8")
        script = (
            f"CREATE TABLE t AS SELECT * FROM read_csv_auto('{data}');"
            "SET enable_external_access=false;"
            "SET allow_community_extensions=false;"
            f"SELECT * FROM ({sql}) LIMIT 500;")
        rc, out, err = _run([_bin("duckdb"), ":memory:", "-batch", "-json",
                             "-c", script], cwd=td)
    rows = []
    if out.strip():
        try:
            rows = json.loads(out)
        except Exception:
            rows = [{"raw": out.strip()[:2000]}]
    return {"exit_code": rc, "rows": rows, "row_count": len(rows),
            "stderr": err.strip()[:1000]}


def _miller_stats(args):
    field = str(args.get("field") or "")
    if not _FIELD.match(field):
        raise ValueError("field must be a simple column name")
    rc, out, err = _run([_bin("miller"), "--csv", "stats1", "-a",
                         "count,mean,min,max,stddev", "-f", field],
                        stdin_text=_text(args, "csv"))
    return {"exit_code": rc, "stats_csv": out.strip(), "stderr": err.strip()[:500]}


def _miller_sort(args):
    field = str(args.get("field") or "")
    if not _FIELD.match(field):
        raise ValueError("field must be a simple column name")
    if args.get("numeric") and args.get("reverse"):
        flag = "-nr"
    elif args.get("numeric"):
        flag = "-n"
    elif args.get("reverse"):
        flag = "-r"
    else:
        flag = "-f"
    rc, out, err = _run([_bin("miller"), "--csv", "sort", flag, field],
                        stdin_text=_text(args, "csv"))
    return {"exit_code": rc, "sorted_csv": out.strip(), "stderr": err.strip()[:500]}


def _yq_query(args):
    expr = _text(args, "expr")
    if len(expr) > 500 or re.search(r"\b(env|strenv|load|load_str|system)\b", expr):
        raise ValueError("expr too long or uses a blocked operator (env/load/system)")
    fmt = str(args.get("input_format") or "yaml")
    if fmt not in ("yaml", "json"):
        raise ValueError("input_format must be yaml or json")
    rc, out, err = _run([_bin("yq"), "-p", fmt, "-o", "json", expr],
                        stdin_text=_text(args))
    value = None
    if out.strip():
        try:
            value = json.loads(out)
        except Exception:
            value = out.strip()
    return {"exit_code": rc, "value": value, "stderr": err.strip()[:1000]}


def _zizmor_audit(args):
    rc, out, err = _run([_bin("zizmor"), "--offline", "--format", "json", "-"],
                        stdin_text=_text(args, "workflow"))
    findings = []
    if out.strip().startswith("["):
        try:
            for f in json.loads(out):
                findings.append({
                    "ident": f.get("ident"), "desc": f.get("desc"),
                    "severity": (f.get("determinations") or {}).get("severity"),
                    "confidence": (f.get("determinations") or {}).get("confidence"),
                    "url": f.get("url")})
        except Exception:
            pass
    return {"exit_code": rc, "findings": findings,
            "finding_count": len(findings), "stderr": err.strip()[-500:]}


def _age_keygen(args):
    rc, out, err = _run([str(BIN / "age-keygen")])
    pub = re.search(r"age1[0-9a-z]+", err + out)
    priv = re.search(r"AGE-SECRET-KEY-(?:PQ-)?1[0-9A-Z]+", out)
    return {"exit_code": rc, "public_key": pub.group(0) if pub else None,
            "private_key": priv.group(0) if priv else None,
            "warning": "احفظ المفتاح الخاص عندك فقط؛ Sable لا يخزنه ولا يسجله"}


def _age_encrypt(args):
    recipient = str(args.get("recipient") or "").strip()
    if not re.fullmatch(r"age1[0-9a-z]{50,2500}", recipient):
        raise ValueError("recipient must be an age public key (age1...)")
    rc, out, err = _run([_bin("age"), "--encrypt", "--armor", "-r", recipient],
                        stdin_text=_text(args))
    return {"exit_code": rc, "ciphertext_armored": out.strip(),
            "stderr": err.strip()[:500]}


def _age_decrypt(args):
    identity = str(args.get("identity") or "").strip()
    if not re.fullmatch(r"AGE-SECRET-KEY-(?:PQ-)?1[0-9A-Z]{50,200}", identity):
        raise ValueError("identity must be an age private key")
    with tempfile.TemporaryDirectory() as td:
        idf = Path(td) / "identity.txt"
        idf.write_text(identity + "\n", encoding="utf-8")
        idf.chmod(0o600)
        rc, out, err = _run([_bin("age"), "--decrypt", "-i", str(idf)],
                            stdin_text=_text(args, "ciphertext"), cwd=td)
    return {"exit_code": rc, "plaintext": out, "stderr": err.strip()[:500]}


def _gitleaks_scan(args):
    with tempfile.TemporaryDirectory() as td:
        report = Path(td) / "report.json"
        rc, out, err = _run(
            [_bin("gitleaks"), "stdin", "--report-format", "json",
             "--report-path", str(report), "--exit-code", "0",
             "--log-level", "error"],
            stdin_text=_text(args), cwd=td)
        leaks = []
        if report.is_file() and report.stat().st_size:
            try:
                for item in json.loads(report.read_text()):
                    leaks.append({"rule": item.get("RuleID"),
                                  "description": item.get("Description"),
                                  "line": item.get("StartLine"),
                                  "entropy": item.get("Entropy")})
            except Exception:
                pass
    return {"exit_code": rc, "leaks": leaks, "leak_count": len(leaks),
            "secrets_redacted": True}


_OPS = {
    ("uv", "python_list"): _uv_python_list,
    ("just", "list_recipes"): _just_list,
    ("hyperfine", "benchmark_python"): _hyperfine_benchmark,
    ("duckdb", "sql_csv"): _duckdb_sql_csv,
    ("miller", "csv_stats"): _miller_stats,
    ("miller", "csv_sort"): _miller_sort,
    ("yq", "query"): _yq_query,
    ("zizmor", "audit_workflow"): _zizmor_audit,
    ("age", "keygen"): _age_keygen,
    ("age", "encrypt"): _age_encrypt,
    ("age", "decrypt"): _age_decrypt,
    ("gitleaks", "scan_text"): _gitleaks_scan,
}


def verify_hashes():
    """Re-hash downloaded assets + binaries against manifest.json."""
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
