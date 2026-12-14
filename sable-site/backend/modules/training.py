"""Sable training pipeline: consent-based dataset prep with secret scrubbing,
held-out evaluation, lawful-distillation guard, a real tiny local model
(agent-router logistic regression, stdlib only), a training-budget advisor,
and GGUF/Ollama export planning.

Policy (user-set, 2026-12-14): NO artificial training limits from Sable.
Any model size / epochs / dataset size the user chooses is allowed. Before
starting, the agent *advises* (chat `/train advise` or API
`POST /api/training/advise`) on sensible resource/cost bounds — model size,
time, GPU/VRAM, approximate cost — and the USER picks. The advisor only
warns about physical facts (VRAM OOM, time, money); it never blocks a
choice. Starting still needs the user's explicit choice + dataset consent
(that is their decision recorded, not our permission).

Distillation rule (fixed): only from an OPEN teacher model + documented
data. Outputs of Claude / Groq-hosted models / Gemini / GPT are never
training data here.

Actual GPU SFT/LoRA runs on the user's Colab/cloud GPU via the generated
script (training/colab/train_sft_lora.py); nothing is faked locally. The
tiny router below really trains locally on CPU in seconds and is measured
on a held-out split with unseen phrasings.
"""
import hashlib, json, math, random, re, time
from collections import Counter, defaultdict
from pathlib import Path
from . import db, files as files_mod

TEXT_EXT = {".txt", ".md", ".py", ".js", ".ts", ".json", ".html", ".css",
            ".csv", ".jsonl", ".rst", ".yaml", ".yml", ".toml", ".sh"}
SKIP_DIRS = {".sable", "__pycache__", "node_modules", ".git", "training",
             ".venv", "venv", "dist", "build"}
# Files that must never enter a dataset, even with consent: they hold secrets.
SECRET_FILE = re.compile(
    r"(^\.env($|\.)|^\.envrc$|credentials?|secrets?|\.pem$|\.key$|"
    r"(^|[._-])id_(rsa|dsa|ecdsa|ed25519)($|[._-])|"
    r"\.p12$|\.pfx$|\.(keystore|jks|keytab)$|service-account.*\.json$|"
    r"^\.(npmrc|pypirc|netrc|dockercfg)$|(^|[._-])auth\.json$|"
    r"\.tfstate($|\.)|(^|[._-])kubeconfig$)", re.I)

# ---------------------------------------------------------------- scrubbing
_SCRUB = [
    ("private_key_block", re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S)),
    # Truncated PEM (no END line): redact to end of text rather than leak
    # the key body; runs after the complete-block pattern above.
    ("private_key_block", re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*", re.S)),
    ("openai_style_key", re.compile(r"\bsk-(ant-)?[A-Za-z0-9_\-]{16,}\b")),
    ("github_token", re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")),
    ("aws_key", re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("google_api_key", re.compile(r"\bAIza[A-Za-z0-9_\-]{30,}\b")),
    ("hf_token", re.compile(r"\bhf_[A-Za-z0-9]{20,}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}\b")),
    ("provider_key", re.compile(
        r"\b(?:gsk|xai|glpat|r8)[-_][A-Za-z0-9_\-]{16,}\b"
        r"|\bnpm_[A-Za-z0-9]{20,}\b|\bpypi-[A-Za-z0-9_\-]{20,}\b")),
    ("telegram_token", re.compile(r"\b\d{6,}:[A-Za-z0-9_\-]{30,}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{5,}\b")),
    ("bearer", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9_\-\.]{12,}")),
    # Authorization header of any scheme (Basic/Token/...), then bare
    # "Basic <base64-with-a-digit>" outside a header.
    ("authorization", re.compile(
        r"(?i)(authorization\s*[:=]\s*)(?:basic|bearer|token|digest)\s+\S+")),
    ("basic_auth", re.compile(
        r"(?i)\bBasic\s+(?=[A-Za-z0-9+/=]*\d)[A-Za-z0-9+/]{8,}={0,2}")),
    ("url_credentials", re.compile(r"(://[^/\s:@]+:)[^/\s@]+(@)")),
    # name = value / "name": "value" / PREFIX_SECRET_SUFFIX=value. The name
    # may carry _/- separated segments around the keyword (AWS_SECRET_...,
    # DATABASE_PASSWORD, MY_API_KEY) and may be JSON-quoted; the value may
    # be a quoted passphrase with spaces. Keyword must be a whole segment,
    # so tokenizer=/secretary:/max_tokens= are not redacted.
    ("assigned_secret", re.compile(
        r"(?i)(?<![\w-])((?:[A-Za-z0-9]+[_-])*"
        r"(?:api[_-]?key|access[_-]?key|secret[_-]?key|client[_-]?secret|"
        r"auth[_-]?token|access[_-]?token|private[_-]?key|password|passwd|"
        r"secret|token|credential)(?:[_-][A-Za-z0-9]+)*)"
        r"([\"']?\s*[:=]\s*)(\"[^\"]{4,}\"|'[^']{4,}'|[^\s\"',}\]]{4,})")),
    ("assigned_secret", re.compile(
        r"(كلمة\s*(?:السر|المرور)|المفتاح\s*السري|رمز\s*الدخول)"
        r"(\s*[:=]\s*)(\"[^\"]{4,}\"|'[^']{4,}'|\S{4,})")),
]
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b")
_PHONE = re.compile(r"(?<!\d)(\+?\d[\d\s\-]{8,}\d)(?!\d)")
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

def _redact_phones(text):
    """Redact phone-like numbers, but not ISO dates (2026-12-14 matched the
    old pattern and silently ate every date in a dataset) and not short
    digit runs: a phone carries 9-15 digits."""
    count = 0
    def _rep(m):
        nonlocal count
        candidate = m.group(1).strip()
        digits = sum(ch.isdigit() for ch in candidate)
        if _ISO_DATE.match(candidate) or not 9 <= digits <= 15:
            return m.group(0)
        count += 1
        return "[REDACTED:phone]"
    return _PHONE.sub(_rep, text), count

def scrub_secrets(text, redact_pii=False):
    """Return (clean_text, {kind: count}). Secrets become [REDACTED:kind]."""
    counts = {}
    out = str(text)
    for kind, pat in _SCRUB:
        def _rep(m, kind=kind):
            counts[kind] = counts.get(kind, 0) + 1
            if kind == "url_credentials":
                return m.group(1) + "[REDACTED]" + m.group(2)
            if kind == "authorization":
                return m.group(1) + "[REDACTED]"
            if kind == "assigned_secret":
                return m.group(1) + m.group(2) + "[REDACTED]"
            return f"[REDACTED:{kind}]"
        out = pat.sub(_rep, out)
    if redact_pii:
        out, n = _EMAIL.subn("[REDACTED:email]", out)
        if n: counts["email"] = n
        out, n = _redact_phones(out)
        if n: counts["phone"] = n
    return out, counts

def _repetition_ratio(text):
    """1.0 = pure repetition junk (same sentence pasted over and over)."""
    sents = [x.strip().lower() for x in re.split(r"[.!؟?\n]+", text) if len(x.strip()) > 8]
    if len(sents) >= 4:
        top = Counter(sents).most_common(1)[0][1]
        if top / len(sents) > 0.4:
            return 1.0
    words = text.split()
    if len(words) < 12:
        return 0.0
    uniq = len(set(w.lower() for w in words)) / len(words)
    return 1.0 if uniq < 0.08 else max(0.0, 0.72 - uniq)

def _chunks(text, size=1200):
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    buf = ""
    for p in paras:
        if len(buf) + len(p) + 2 <= size:
            buf = (buf + "\n\n" + p) if buf else p
        else:
            if buf: yield buf
            while len(p) > size:
                yield p[:size]; p = p[size:]
            buf = p
    if buf: yield buf

def _split_bucket(key, seed="sable-v1"):
    h = int(hashlib.sha256(f"{seed}:{key}".encode()).hexdigest()[:8], 16) % 100
    return "heldout" if h < 10 else ("val" if h < 20 else "train")

def _move_tail(train, needed, grouped):
    """Move ~needed examples off the tail of train; returns (train, moved).
    When grouped by source, whole sources move together -- slicing the tail
    mid-file would put one source in both train and held-out/val, breaking
    the grouped-split no-leakage guarantee."""
    if not grouped or needed <= 0 or len(train) <= 1:
        needed = max(0, min(needed, len(train) - 1))
        return train[:-needed], train[-needed:] if needed else []
    order = []  # sources by last appearance, latest first
    for e in reversed(train):
        if e["source"] not in order:
            order.append(e["source"])
    sizes = Counter(e["source"] for e in train)
    moved_sources, moved_n = [], 0
    for src in order:
        if moved_n >= needed:
            break
        if len(train) - moved_n - sizes[src] < 1:
            continue  # never empty train
        moved_sources.append(src); moved_n += sizes[src]
    if not moved_sources:  # one giant source: fall back to smallest source
        src = min(order, key=lambda s: sizes[s])
        if sizes[src] < len(train):
            moved_sources = [src]
    if not moved_sources:
        return train, []
    keep = [e for e in train if e["source"] not in moved_sources]
    moved = [e for e in train if e["source"] in moved_sources]
    return keep, moved

def build_dataset(user, workspace: Path, limit=20000, redact_pii=False,
                  seed="sable-v1"):
    """Dataset from the user's OWN workspace files. Caller must have the
    user's visible approval. Secret files are excluded outright, secret
    shapes inside other files are scrubbed and counted, exact/near
    duplicates and repetitive junk are dropped, and examples are split
    train/val/heldout grouped by source file (no same-file leakage) when
    there are enough sources, else by example hash."""
    workspace = Path(workspace)
    if not workspace.is_dir():
        raise ValueError(f"workspace is not a directory: {workspace}")
    if int(limit) < 1:
        raise ValueError("dataset limit must be >= 1")
    workspace_resolved = workspace.resolve()
    examples, scanned, skipped_secret_files = [], 0, []
    scrub_totals, dropped = Counter(), Counter()
    seen_exact, seen_prefix = set(), set()
    sources = set()
    for f in sorted(workspace.rglob("*")):
        if any(part in SKIP_DIRS for part in f.parts):
            continue
        if not f.is_file():
            continue
        rel = str(f.relative_to(workspace))
        # Symlink confinement: a link inside the workspace pointing outside
        # (e.g. link.md -> ~/notes/secret.md) must not smuggle external
        # files into the dataset; the secret-name check also applies to
        # the resolved target name, not just the link name.
        try:
            resolved = f.resolve()
        except OSError:
            continue
        if resolved != workspace_resolved and \
                workspace_resolved not in resolved.parents:
            dropped["outside_workspace_symlink"] += 1; continue
        if SECRET_FILE.search(f.name) or SECRET_FILE.search(resolved.name):
            skipped_secret_files.append(rel); continue
        if f.suffix.lower() not in TEXT_EXT:
            continue
        if f.stat().st_size > 2_000_000:
            dropped["file_too_large"] += 1; continue
        scanned += 1
        try:
            text = f.read_text(encoding="utf-8", errors="ignore").strip()
        except Exception:
            continue
        if not text:
            continue
        clean, counts = scrub_secrets(text, redact_pii=redact_pii)
        scrub_totals.update(counts)
        for chunk in _chunks(clean):
            if len(chunk) < 60:
                dropped["too_short"] += 1; continue
            if _repetition_ratio(chunk) > 0.72:
                dropped["repetitive_junk"] += 1; continue
            norm = re.sub(r"\s+", " ", chunk.lower()).strip()
            exact = hashlib.sha256(norm.encode()).hexdigest()
            prefix = hashlib.sha256(norm[:200].encode()).hexdigest()
            if exact in seen_exact or prefix in seen_prefix:
                dropped["duplicate"] += 1; continue
            seen_exact.add(exact); seen_prefix.add(prefix)
            examples.append({
                "instruction": f"اشرح أو أكمل محتوى {f.name}",
                "input": "", "output": chunk, "source": rel,
                "provenance": "user-owned workspace file; user approved dataset build",
                "sha256": exact})
            sources.add(rel)
            if len(examples) >= limit:
                break
        if len(examples) >= limit:
            break
    group_by_source = len(sources) >= 5
    splits = {"train": [], "val": [], "heldout": []}
    for e in examples:
        key = e["source"] if group_by_source else e["sha256"]
        splits[_split_bucket(key, seed)].append(e)
    # Guarantee a usable held-out set when data allows: move the tail of
    # train (different sources when grouped) — never copy, so no leakage.
    if len(examples) >= 20 and not splits["heldout"]:
        splits["train"], splits["heldout"] = _move_tail(
            splits["train"], max(2, len(examples) // 10), group_by_source)
    if len(examples) >= 20 and not splits["val"] and len(splits["train"]) > 4:
        splits["train"], splits["val"] = _move_tail(
            splits["train"], max(2, len(examples) // 10), group_by_source)
    leak = leakage_check(splits["train"], splits["heldout"])
    # Reproducibility + quality stats: a fingerprint over the sorted example
    # hashes identifies this exact dataset build; length/language stats let
    # the advisor/user sanity-check before paying for GPU time.
    lengths = sorted(len(e["output"]) for e in examples)
    def _pct(p):
        return lengths[min(len(lengths) - 1, int(p * len(lengths)))] if lengths else 0
    arabic_chars = sum(1 for e in examples for ch in e["output"]
                       if "\u0600" <= ch <= "\u06FF")
    latin_chars = sum(1 for e in examples for ch in e["output"]
                      if ch.isascii() and ch.isalpha())
    manifest = {
        "created_at": db.now(), "seed": seed, "consent": "user approved (approved=true)",
        "files_scanned": scanned, "sources": sorted(sources),
        "skipped_secret_files": skipped_secret_files,
        "secrets_scrubbed": dict(scrub_totals), "dropped": dict(dropped),
        "counts": {k: len(v) for k, v in splits.items()},
        "split_method": "grouped-by-source-file" if group_by_source else "by-example-hash",
        "leakage_train_vs_heldout": leak,
        "provenance": "user-owned files only; no third-party model outputs",
        "dataset_sha256": hashlib.sha256(
            "\n".join(sorted(e["sha256"] for e in examples)).encode()).hexdigest(),
        "quality": {
            "output_chars_p10": _pct(0.10), "output_chars_median": _pct(0.50),
            "output_chars_p90": _pct(0.90),
            "arabic_char_ratio": round(arabic_chars / max(1, arabic_chars + latin_chars), 4),
            "sources_n": len(sources)},
        "total_chars": sum(len(e["output"]) for e in examples),
        "approx_tokens": sum(len(e["output"]) for e in examples) // 4}
    def _jsonl(rows):
        return "\n".join(json.dumps(r, ensure_ascii=False) for r in rows)
    files_mod.write(user, workspace, "training/train.jsonl", _jsonl(splits["train"]))
    files_mod.write(user, workspace, "training/val.jsonl", _jsonl(splits["val"]))
    files_mod.write(user, workspace, "training/heldout.jsonl", _jsonl(splits["heldout"]))
    files_mod.write(user, workspace, "training/examples.jsonl", _jsonl(splits["train"]))
    w = files_mod.write(user, workspace, "training/manifest.json",
                        json.dumps(manifest, ensure_ascii=False, indent=2))
    files_mod.write(user, workspace, "training/train_sft.py", COLAB_SCRIPT)
    files_mod.write(user, workspace, "training/Modelfile", ollama_modelfile())
    db.audit(user, "training.dataset",
             f"{len(examples)} examples from {scanned} files; scrubbed={dict(scrub_totals)}")
    return {"examples": len(examples), "files_scanned": scanned,
            "counts": manifest["counts"], "manifest": manifest,
            "dataset": "training/train.jsonl", "val": "training/val.jsonl",
            "heldout": "training/heldout.jsonl", "script": "training/train_sft.py",
            "backup": w.get("backup"), "checkpoint_id": w.get("checkpoint_id"),
            "advisor_hint": "قبل التدريب شغّل /train advise أو POST /api/training/advise "
                            "ليقترح الوكيل حد الموارد/التكلفة، وأنت تختار — بلا سقف من عندنا.",
            "gpu_note": "التدريب الفعلي على Colab T4 أو كرت سحابي بحسابك؛ 1.5B-3B LoRA مريح و7B QLoRA بحذر على T4، وأي حجم أكبر على كرت أكبر باختيارك.",
            "loss_note": "راقب loss على train وval معاً؛ نزول train وصعود val = overfitting، أوقف مبكراً."}

# ------------------------------------------------------- distillation guard
_FORBIDDEN_TEACHERS = ("claude", "anthropic", "groq", "gemini", "google ai",
                       "gpt-", "gpt4", "gpt-4", "gpt-5", "chatgpt", "openai",
                       "o1-", "o3-", "o4-")
_OPEN_TEACHERS = {  # name fragment -> license note the user must still verify
    "qwen": "Apache-2.0 (most Qwen releases; verify the exact checkpoint)",
    "llama": "Meta Llama community license (conditions apply; verify)",
    "mistral": "Apache-2.0 (verify exact checkpoint)", "mixtral": "Apache-2.0",
    "deepseek": "MIT / DeepSeek license per release (verify)",
    "phi-": "MIT (verify)", "gemma": "Gemma terms of use (verify)",
    "falcon": "Apache-2.0 / TII terms per release (verify)",
    "smollm": "Apache-2.0", "olmo": "Apache-2.0", "yi-": "Apache-2.0 (verify)",
    "internlm": "Apache-2.0 (verify)", "command-r": "CC-BY-NC (non-commercial! verify)",
}
_REQUIRED_PROVENANCE = ("teacher", "teacher_license", "source_dataset",
                        "source_license", "generated_at", "method")

def validate_distillation(meta):
    """Lawful-distillation gate. Returns verdict dict; never approves
    Claude/Groq/Gemini/GPT outputs, unknown teachers, or undocumented data."""
    if not isinstance(meta, dict):
        return {"allowed": False, "verdict": "rejected",
                "reason": "distillation metadata must be an object naming the "
                          "teacher and its documented provenance."}
    meta = dict(meta)
    teacher = str(meta.get("teacher") or "").strip().lower()
    missing = [k for k in _REQUIRED_PROVENANCE if not str(meta.get(k) or "").strip()]
    if not teacher:
        return {"allowed": False, "verdict": "rejected",
                "reason": "teacher is required: distillation must name its teacher model."}
    for bad in _FORBIDDEN_TEACHERS:
        if bad in teacher:
            return {"allowed": False, "verdict": "rejected",
                    "reason": f"'{meta.get('teacher')}' outputs are not training data in Sable "
                              "(no Claude/Groq/Gemini/GPT outputs). Use an open teacher + documented data."}
    # Fragment must start a name segment: "Qwen/Qwen2.5", "meta-llama/..."
    # match, "fakeqwen-clone" does not.
    matched = next((v for k, v in _OPEN_TEACHERS.items()
                    if re.search(r"(?<![a-z0-9])" + re.escape(k), teacher)), None)
    if matched is None:
        return {"allowed": False, "verdict": "needs_review",
                "reason": "teacher is not a known open model; document its license and "
                          "that its terms allow training on its outputs before use."}
    license_text = (str(meta.get("teacher_license") or "") + " " +
                    str(meta.get("source_license") or "")).lower()
    if any(flag in license_text for flag in
           ("proprietary", "all rights reserved", "no training",
            "non-commercial", "noncommercial", "cc-by-nc")):
        return {"allowed": False, "verdict": "needs_review",
                "reason": "declared license looks proprietary/non-commercial; "
                          "verify it actually permits training on these outputs "
                          "and your intended use before proceeding."}
    if missing:
        return {"allowed": False, "verdict": "incomplete_provenance",
                "missing": missing,
                "reason": "documented provenance is required: " + ", ".join(missing)}
    return {"allowed": True, "verdict": "allowed",
            "teacher_license_note": matched,
            "reason": "open teacher + documented provenance; still verify the exact "
                      "checkpoint license and source-data license yourself."}

# ---------------------------------------------------------------- evaluation
_TOKEN = re.compile(r"[\w\u0600-\u06FF]+", re.UNICODE)
def _tokens(s):
    return _TOKEN.findall(str(s).lower())

def _f1(pred_toks, ref_toks):
    if not pred_toks or not ref_toks:
        return 0.0
    common = sum((Counter(pred_toks) & Counter(ref_toks)).values())
    if not common:
        return 0.0
    p, r = common / len(pred_toks), common / len(ref_toks)
    return 2 * p * r / (p + r)

def _rouge_l(pred, ref):
    if not pred or not ref:
        return 0.0
    dp = [0] * (len(ref) + 1)
    for a in pred:
        prev = 0
        for j, b in enumerate(ref, 1):
            cur = dp[j]
            dp[j] = prev + 1 if a == b else max(dp[j], dp[j - 1])
            prev = cur
    lcs = dp[-1]
    if not lcs:
        return 0.0
    p, r = lcs / len(pred), lcs / len(ref)
    return 2 * p * r / (p + r)

def _wilson_ci(successes, n, z=1.96):
    """95% Wilson interval for a proportion: honest uncertainty on small
    held-out sets (e.g. 75/128 is not the same evidence as 750/1280)."""
    if not n:
        return [0.0, 0.0]
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return [round(max(0.0, centre - half), 4), round(min(1.0, centre + half), 4)]

def _bootstrap_ci(values, seed=7, rounds=1000):
    """Deterministic bootstrap 95% CI for a mean (seeded: same data, same CI)."""
    if not values:
        return [0.0, 0.0]
    rng = random.Random(seed); n = len(values); means = []
    for _ in range(rounds):
        means.append(sum(values[rng.randrange(n)] for _ in range(n)) / n)
    means.sort()
    return [round(means[int(0.025 * rounds)], 4),
            round(means[min(rounds - 1, int(0.975 * rounds))], 4)]

def evaluate_heldout(pairs):
    """pairs: [{prediction, reference}] from the HELD-OUT split only.
    Honest surface metrics (not a quality guarantee)."""
    if pairs is not None and not isinstance(pairs, (list, tuple)):
        return {"n": 0, "error": "pairs must be a list of {prediction, reference}"}
    if any(not isinstance(p, dict) for p in (pairs or [])):
        return {"n": 0, "error": "each pair must be an object {prediction, reference}"}
    rows = [(str(p.get("prediction") or ""), str(p.get("reference") or ""))
            for p in (pairs or [])]
    if not rows:
        return {"n": 0, "error": "no held-out prediction/reference pairs"}
    exact = contains = 0; f1s, rouges, ratios = [], [], []
    for pred, ref in rows:
        pn, rn = " ".join(_tokens(pred)), " ".join(_tokens(ref))
        exact += pn == rn and bool(rn)
        contains += bool(rn) and rn in pn
        f1s.append(_f1(_tokens(pred), _tokens(ref)))
        rouges.append(_rouge_l(_tokens(pred)[:400], _tokens(ref)[:400]))
        ratios.append(len(pred) / max(1, len(ref)))
    n = len(rows)
    return {"n": n, "exact_match": round(exact / n, 4),
            "exact_match_ci95": _wilson_ci(exact, n),
            "contains_reference": round(contains / n, 4),
            "token_f1": round(sum(f1s) / n, 4),
            "token_f1_ci95": _bootstrap_ci(f1s),
            "rouge_l": round(sum(rouges) / n, 4),
            "avg_length_ratio": round(sum(ratios) / n, 3),
            "note": "surface metrics on held-out data only; read samples by eye too. "
                    "Compare against the base model on the same held-out set before claiming improvement."}

def classification_metrics(y_true, y_pred):
    if len(y_true) != len(y_pred):
        raise ValueError(
            f"y_true/y_pred length mismatch: {len(y_true)} vs {len(y_pred)} "
            "(refusing to silently truncate and misreport accuracy)")
    labels = sorted(set(y_true) | set(y_pred))
    n = len(y_true)
    acc = sum(a == b for a, b in zip(y_true, y_pred)) / n if n else 0.0
    majority = Counter(y_true).most_common(1)[0][1] / n if n else 0.0
    per, confusion = {}, defaultdict(Counter)
    for a, b in zip(y_true, y_pred):
        confusion[a][b] += 1
    for lab in labels:
        tp = confusion[lab][lab]
        fp = sum(confusion[o][lab] for o in labels if o != lab)
        fn = sum(confusion[lab][o] for o in labels if o != lab)
        p = tp / (tp + fp) if tp + fp else 0.0
        r = tp / (tp + fn) if tp + fn else 0.0
        per[lab] = {"precision": round(p, 4), "recall": round(r, 4),
                    "f1": round(2 * p * r / (p + r), 4) if p + r else 0.0,
                    "support": sum(confusion[lab].values())}
    macro = sum(v["f1"] for v in per.values()) / len(per) if per else 0.0
    correct = sum(a == b for a, b in zip(y_true, y_pred))
    return {"n": n, "accuracy": round(acc, 4),
            "accuracy_ci95": _wilson_ci(correct, n),
            "majority_baseline_accuracy": round(majority, 4),
            "macro_f1": round(macro, 4), "per_label": per,
            "confusion": {k: dict(v) for k, v in confusion.items()}}

def leakage_check(train_rows, heldout_rows):
    """Exact + 8-gram shingle overlap between train and held-out."""
    def text_of(r):
        return str(r.get("output") or r.get("text") or "") if isinstance(r, dict) else str(r)
    def shingles(t):
        toks = _tokens(t)
        return {" ".join(toks[i:i + 8]) for i in range(max(0, len(toks) - 7))}
    train_hashes = {hashlib.sha256(re.sub(r"\s+", " ", text_of(r).lower()).encode()).hexdigest()
                    for r in train_rows}
    train_shingles = set()
    for r in train_rows:
        train_shingles |= shingles(text_of(r))
    exact = shingle_hits = 0
    for r in heldout_rows:
        h = hashlib.sha256(re.sub(r"\s+", " ", text_of(r).lower()).encode()).hexdigest()
        exact += h in train_hashes
        if shingles(text_of(r)) & train_shingles:
            shingle_hits += 1
    n = len(heldout_rows)
    return {"heldout_n": n, "exact_overlap": exact,
            "shingle_overlap_rows": shingle_hits,
            "clean": exact == 0 and shingle_hits == 0,
            "note": "shingle overlap can occur from shared boilerplate; exact overlap must be 0."}

# ------------------------------------------------------------- budget advisor
# Rough public specs; estimates are ranges, not quotes. Prices are NOT baked
# in (they change): the user passes price_per_hour for their provider, or
# Colab free = 0 with session/disconnect risk.
GPUS = {  # name -> (vram_gb, fp16/bf16 TFLOPS theoretical)
    "t4": (15, 65), "l4": (24, 121), "a10": (24, 125), "rtx3090": (24, 71),
    "rtx4090": (24, 165), "a100-40": (40, 312), "a100-80": (80, 312),
    "h100": (80, 989), "v100": (16, 125), "cpu": (0, 0.2),
}

def _vram_estimate(params_b, method, seq_len, batch):
    p = params_b * 1e9
    if method == "full":
        weights = p * 12 / 1e9          # bf16 w+g + Adam states
    elif method == "qlora":
        weights = p * 0.55 / 1e9 + 0.4  # 4-bit base + adapters/overhead
    else:                                # lora, bf16 base frozen
        weights = p * 2 / 1e9 + 0.3
    # activations w/ gradient checkpointing, very rough, grows w/ seq*batch
    act = 0.6 + (seq_len * batch) / 8192 * (0.5 + params_b * 0.12)
    return round(weights + act, 1)

def _time_estimate_hours(params_b, total_tokens, gpu_key):
    _, tflops = GPUS.get(gpu_key, (0, 65))
    flops = 6 * params_b * 1e9 * total_tokens   # fwd+bwd rule of thumb
    lo = flops / (tflops * 1e12 * 0.35) / 3600  # optimistic utilisation
    hi = flops / (tflops * 1e12 * 0.15) / 3600  # pessimistic utilisation
    return round(lo, 2), round(hi, 2)

def _option(name, params_b, method, epochs, tokens, seq_len, batch,
            gpu_key, vram_gb, price):
    total = tokens * epochs
    vram = _vram_estimate(params_b, method, seq_len, batch)
    lo, hi = _time_estimate_hours(params_b, total, gpu_key)
    return {"name": name, "params_b": params_b, "method": method,
            "epochs": epochs, "seq_len": seq_len, "batch": batch,
            "train_tokens": total, "vram_gb_estimate": vram,
            "fits_gpu": (vram <= vram_gb) if vram_gb else None,
            "time_hours_range": [lo, hi],
            "cost_range": ([round(lo * price, 2), round(hi * price, 2)]
                           if price is not None else None),
            "disk_gb": {"adapter": round(0.05 + params_b * 0.02, 2) if method != "full" else None,
                        "merged_bf16": round(params_b * 2, 1),
                        "gguf_q4_k_m": round(params_b * 0.6, 1)}}

def advise_training(examples=None, tokens=None, avg_tokens_per_example=350,
                    params_b=None, epochs=None, method=None, seq_len=None,
                    batch=4, gpu="t4", vram_gb=None, price_per_hour=None,
                    budget=None, goal="balanced"):
    """Recommend resource/cost bounds; the user chooses. NO artificial cap:
    a custom params_b/epochs/method of any size is echoed back as a valid
    choice with physical warnings only (OOM/time/cost), never a refusal.
    Physically impossible inputs (negative/NaN sizes, unknown method) are
    rejected as input errors -- that is not a cap: any positive size, however
    large, is still echoed back as an allowed choice."""
    def _num(name, value, minimum, exclusive=False):
        try:
            v = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{name} must be a number, got {value!r}")
        if not math.isfinite(v) or (v <= minimum if exclusive else v < minimum):
            raise ValueError(f"{name} must be {'>' if exclusive else '>='} "
                             f"{minimum}, got {value!r}")
        return v
    warnings = []
    examples = int(_num("examples", examples or 0, 0))
    avg_tokens_per_example = int(_num("avg_tokens_per_example",
                                      avg_tokens_per_example, 0, exclusive=True))
    tokens = int(_num("tokens", tokens, 0)) if tokens is not None else 0
    tokens = tokens or examples * avg_tokens_per_example
    if params_b is not None:
        params_b = _num("params_b", params_b, 0, exclusive=True)
    if epochs is not None:
        epochs = int(_num("epochs", epochs, 0, exclusive=True))
        if epochs < 1:
            raise ValueError("epochs must be >= 1")
    if method is not None and str(method).lower() not in ("full", "lora", "qlora"):
        raise ValueError(f"method must be full|lora|qlora, got {method!r}")
    if seq_len is not None:
        seq_len = int(_num("seq_len", seq_len, 0, exclusive=True))
    batch = int(_num("batch", batch, 0, exclusive=True))
    if vram_gb is not None:
        vram_gb = _num("vram_gb", vram_gb, 0, exclusive=True)
    if price_per_hour is not None:
        price_per_hour = _num("price_per_hour", price_per_hour, 0)
    if budget is not None:
        budget = _num("budget", budget, 0)
    if goal not in ("balanced", "speed", "quality"):
        warnings.append(f"goal غير معروف ({goal!r}): استُعمل balanced.")
        goal = "balanced"
    gpu_requested = str(gpu or "t4")
    gpu_key = gpu_requested.lower().replace(" ", "").replace("_", "-")
    if gpu_key not in GPUS:
        warnings.append(f"GPU غير معروف ({gpu_requested!r}): التقدير على أساس "
                        f"t4؛ مرّر vram_gb وسعر كرتك الحقيقي لتقدير أدق.")
        gpu_key = "t4"
    vram_gb = float(vram_gb or GPUS[gpu_key][0])
    price = float(price_per_hour) if price_per_hour is not None else None
    seq = int(seq_len or (512 if avg_tokens_per_example <= 400 else
                          1024 if avg_tokens_per_example <= 900 else 2048))
    if examples and examples < 500:
        rec_params, rec_method, rec_epochs = 1.5, "lora", 3
        why = "بيانات قليلة (<500 مثال): نموذج صغير + LoRA يتعلم أسرع وأقل overfitting؛ الأكبر يهدر وقتاً ومالاً غالباً."
    elif examples and examples < 5000:
        rec_params, rec_method, rec_epochs = 3.0, "lora", 3
        why = "بيانات متوسطة: 3B LoRA توازن جودة/وقت ممتاز على T4."
    elif examples:
        rec_params, rec_method, rec_epochs = 7.0, "qlora", 2
        why = "بيانات كبيرة: 7B QLoRA يستوعب أكثر، لكنه أبطأ؛ قارنه بـ3B على held-out قبل دفع كلفته."
    else:
        rec_params, rec_method, rec_epochs = 3.0, "lora", 3
        why = "لا حجم بيانات معروف بعد: ابدأ ببناء البيانات ثم أعد الاستشارة بالأرقام الحقيقية."
    if goal == "speed":
        rec_params, rec_epochs = min(rec_params, 1.5), min(rec_epochs, 2)
    elif goal == "quality" and examples >= 2000:
        rec_params, rec_method = max(rec_params, 7.0), "qlora"
    options = [
        _option("quick", 1.5, "lora", 2, tokens, seq, batch, gpu_key, vram_gb, price),
        _option("recommended", rec_params, rec_method, rec_epochs, tokens, seq,
                batch, gpu_key, vram_gb, price),
        _option("max_quality", 7.0, "qlora", 3, tokens, seq, batch, gpu_key,
                vram_gb, price),
    ]
    custom = None
    if params_b is not None or epochs is not None or method is not None:
        custom = _option("your_choice", float(params_b or rec_params),
                         str(method or rec_method).lower(),
                         int(epochs or rec_epochs), tokens, seq, batch,
                         gpu_key, vram_gb, price)
        warnings = []
        if custom["fits_gpu"] is False:
            warnings.append(f"ذاكرة الكرت {vram_gb}GB أقل من التقدير {custom['vram_gb_estimate']}GB: "
                            "سيحدث OOM فيزيائياً على هذا الكرت — الخيارات: كرت أكبر، QLoRA، "
                            "batch/seq أصغر، أو تشغيله بمكان آخر. اختيارك يبقى مسموحاً وسيُصدَّر كما هو.")
        if budget is not None and custom["cost_range"] and custom["cost_range"][1] > float(budget):
            warnings.append("أعلى تقدير للكلفة يتجاوز ميزانيتك المعلنة؛ قلّل epochs أو اختر كرتاً أرخص إن أردت.")
        custom["warnings"] = warnings
        custom["allowed"] = True   # no artificial cap, ever
    return {
        "policy": "بلا حدود مصطنعة من Sable: أي حجم/epochs/بيانات تختارها مسموحة. "
                  "الوكيل ينصح قبل البدء بحد الموارد/التكلفة المناسب (حجم، وقت، GPU، كلفة تقريبية) "
                  "وأنت تختار؛ التحذير فيزيائي فقط (OOM/وقت/مال) ولا يمنع اختيارك.",
        "inputs": {"examples": examples, "tokens_estimate": tokens,
                   "avg_tokens_per_example": avg_tokens_per_example,
                   "gpu": gpu_key, "vram_gb": vram_gb,
                   "price_per_hour": price, "budget": budget, "goal": goal},
        "recommendation": {"params_b": rec_params, "method": rec_method,
                           "epochs": rec_epochs, "seq_len": seq, "why": why},
        "options": options, "your_choice": custom, "warnings": warnings,
        "cost_note": ("الكلفة = الوقت × سعرك بالساعة الذي أدخلته؛ Colab المجاني سعره 0 لكن "
                      "الجلسة قد تنقطع والكرت غير مضمون — احفظ checkpoints على Drive."
                      if price is None else
                      "الكلفة تقدير من سعرك المدخل ومدى الوقت؛ ليست عرض سعر."),
        "honesty": "تقديرات بمدى (استغلال كرت 15-35%) لا وعود: البيانات والseq والbatch تغيّرها. "
                   "الجودة لا تُضمن بالحجم؛ الحكم هو held-out مقابل النموذج الأساسي.",
        "next_step": "اختر خياراً (quick/recommended/max_quality) أو حدّد your_choice بنفسك، "
                     "ثم /train dataset بموافقتك، ثم شغّل سكربت Colab بإعدادات اختيارك."}

def advisor_reply(adv):
    lines = [adv["policy"]] + [f"⚠ {w}" for w in adv.get("warnings", [])] + [
             f"التوصية: {adv['recommendation']['params_b']}B "
             f"{adv['recommendation']['method']} × {adv['recommendation']['epochs']} epochs "
             f"— {adv['recommendation']['why']}"]
    for o in adv["options"] + ([adv["your_choice"]] if adv["your_choice"] else []):
        cost = f" · كلفة ~{o['cost_range'][0]}-{o['cost_range'][1]}" if o["cost_range"] else ""
        fits = "يناسب الكرت" if o["fits_gpu"] else ("لا يناسب ذاكرة الكرت (OOM)" if o["fits_gpu"] is False else "")
        lines.append(f"- {o['name']}: {o['params_b']}B {o['method']} ×{o['epochs']} · "
                     f"VRAM ~{o['vram_gb_estimate']}GB {fits} · وقت ~{o['time_hours_range'][0]}-"
                     f"{o['time_hours_range'][1]} ساعة{cost} · GGUF Q4 ~{o['disk_gb']['gguf_q4_k_m']}GB")
        for w in o.get("warnings", []):
            lines.append(f"  ⚠ {w}")
    lines += [adv["cost_note"], adv["honesty"], adv["next_step"]]
    return "\n".join(lines)

# ------------------------------------------------------------------- export
def ollama_modelfile(model_name="sable-model", gguf_path="./sable-model-q4_k_m.gguf",
                     system="You are Sable, a helpful coding agent. Answer in the user's language."):
    # model_name/gguf_path land in shell commands and Modelfile directives:
    # a newline would inject extra directives (e.g. a second FROM).
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}", str(model_name)):
        raise ValueError(f"invalid model_name: {model_name!r}")
    if not re.fullmatch(r"[^\s\"']+", str(gguf_path)):
        raise ValueError(f"invalid gguf_path: {gguf_path!r}")
    system = str(system).replace('"""', "''")
    return (f"# Sable export — build with: ollama create {model_name} -f Modelfile\n"
            f"FROM {gguf_path}\n"
            f"PARAMETER temperature 0.7\nPARAMETER num_ctx 4096\n"
            f"PARAMETER stop \"<|im_end|>\"\n"
            f"SYSTEM \"\"\"{system}\"\"\"\n")

def export_plan(params_b=3.0, quant="Q4_K_M", model_name="sable-model"):
    """GGUF/Ollama export steps + sizes. Runs on the machine that trained
    (Colab), using llama.cpp; no weights are downloaded by Sable itself."""
    quant = str(quant).upper()
    sizes = {"Q4_K_M": 0.6, "Q5_K_M": 0.72, "Q8_0": 1.05, "F16": 2.0}
    if quant not in sizes:
        raise ValueError(f"quant must be one of {sorted(sizes)}, got {quant!r}")
    params_b = float(params_b)
    if not math.isfinite(params_b) or params_b <= 0:
        raise ValueError(f"params_b must be > 0, got {params_b!r}")
    return {"quant": quant,
            "gguf_gb_estimate": round(params_b * sizes[quant], 1),
            "steps": [
                "# 1) merge LoRA into base (in train_sft_lora.py: --merge) -> merged/",
                "git clone --depth 1 https://github.com/ggml-org/llama.cpp && pip install -r llama.cpp/requirements.txt",
                "python llama.cpp/convert_hf_to_gguf.py merged --outfile sable-model-f16.gguf --outtype f16",
                "cmake -S llama.cpp -B llama.cpp/build && cmake --build llama.cpp/build -j --target llama-quantize",
                f"./llama.cpp/build/bin/llama-quantize sable-model-f16.gguf sable-model-{quant.lower()}.gguf {quant}",
                f"ollama create {model_name} -f Modelfile   # Modelfile FROM ./sable-model-{quant.lower()}.gguf",
                f"ollama run {model_name}"],
            "modelfile": ollama_modelfile(model_name, f"./sable-model-{quant.lower()}.gguf"),
            "note": "Q4_K_M توازن حجم/جودة؛ Q8_0 أدق وأكبر. تحقق من رخصة النموذج الأساسي قبل أي توزيع."}

def validate_gguf(path):
    p = Path(path)
    if not p.is_file():
        return {"ok": False, "error": "file not found"}
    with p.open("rb") as fh:
        head = fh.read(8)
    ok = head[:4] == b"GGUF"
    return {"ok": ok, "magic": head[:4].decode("latin1"),
            "version": int.from_bytes(head[4:8], "little") if ok else None,
            "size_gb": round(p.stat().st_size / 1e9, 3)}

# ------------------------------------------------------ tiny local real model
# Agent-router: multinomial logistic regression over hashed word+char n-grams,
# pure stdlib, trains on CPU in seconds. Seed data below is hand-written for
# Sable (documented synthetic seed, no third-party model outputs). Held-out
# templates are phrasings never seen in training, so the score is honest.
ROUTER_LABELS = ["planner", "python-developer", "web-researcher", "code-reviewer",
                 "file-manager", "android-assistant", "general-assistant", "training",
                 "github-tools"]
_SEED = {
 "planner": (
  ["خطط لي مشروع {t} خطوة بخطوة", "ضع خطة عمل لتنفيذ {t}", "قسّم مهمة {t} إلى مراحل",
   "ما الخطوات اللازمة لبناء {t}؟", "رتب أولويات العمل على {t}", "plan the steps to build {t}",
   "break down the task of {t} into stages", "make a roadmap for {t}",
   "what is the order of work for {t}?", "organize a plan for {t}"],
  ["أريد خارطة طريق واضحة قبل البدء بـ{t}", "كيف نبدأ وننهي {t} بترتيب صحيح؟",
   "give me a step by step strategy for {t}", "sequence the work needed for {t}"]),
 "python-developer": (
  ["اكتب كود بايثون لحساب {t}", "اصلح خطأ في سكربت {t}", "برمج دالة تتعامل مع {t}",
   "عندي bug في كود {t} ساعدني", "اكتب سكربت يعالج {t}", "write python code for {t}",
   "fix this python error in {t}", "implement a function that handles {t}",
   "debug my script about {t}", "code a small program for {t}"],
  ["الكود ينهار عند تشغيل {t} ما السبب؟", "أنشئ لي برنامجاً بلغة بايثون عن {t}",
   "my python crashes on {t}, help me fix it", "build a script to process {t}"]),
 "web-researcher": (
  ["ابحث في الإنترنت عن {t}", "ما أحدث الأخبار حول {t}؟", "اجمع معلومات ومصادر عن {t}",
   "قارن بين خيارات {t} من الويب", "ابحث لي عن دراسات {t}", "search the web for {t}",
   "find sources and references about {t}", "what is the latest news on {t}?",
   "research {t} and summarize findings", "look up information about {t} online"],
  ["أحتاج تقريراً بمصادر موثوقة عن {t}", "تصفح المواقع واجمع لي آخر ما قيل عن {t}",
   "gather online evidence about {t}", "find recent articles covering {t}"]),
 "code-reviewer": (
  ["راجع الكود وابحث عن أخطاء في {t}", "افحص جودة كود {t} وأمانه", "هل كود {t} فيه ثغرات؟",
   "قيّم أداء دالة {t} واقترح تحسينات", "راجع هذا الملف مراجعة نقدية {t}",
   "review this code for bugs in {t}", "check the security of {t} code",
   "audit the quality of {t}", "critique my implementation of {t}",
   "find vulnerabilities in {t}"],
  ["انظر للكود بعين ناقدة وأخبرني بعيوب {t}", "هل تنفيذ {t} آمن ونظيف؟ راجعه",
   "inspect {t} for flaws and risks", "give a critical review of {t} code"]),
 "file-manager": (
  ["اقرأ ملف {t} واعرض محتواه", "أنشئ ملفاً جديداً باسم {t}", "رتب ملفات مجلد {t}",
   "انسخ ملف {t} إلى مكان آخر", "احذف الملفات القديمة في {t}", "read the file {t}",
   "create a new file named {t}", "organize the folder {t}",
   "move and rename files in {t}", "list the files inside {t}"],
  ["افتح لي مستند {t} من مساحة العمل", "نظّم لي أوراق ومجلدات {t}",
   "show me the contents of document {t}", "tidy up my workspace files {t}"]),
 "android-assistant": (
  ["افتح تطبيق {t} على هاتفي", "شغّل إعدادات الأندرويد الخاصة بـ{t}",
   "أرسل أمراً لجهازي لفتح {t}", "تحكم بهاتفي وافتح {t}", "على الجوال شغّل {t}",
   "open the {t} app on my phone", "run an android command for {t}",
   "control my phone to launch {t}", "on my mobile start {t}",
   "send a command to my android device {t}"],
  ["من الهاتف ادخل على {t}", "جهازي الأندرويد يحتاج تشغيل {t}",
   "launch {t} on the handset please", "use the phone companion for {t}"]),
 "general-assistant": (
  ["مرحبا كيف حالك اليوم؟", "اشرح لي ببساطة ما هو {t}", "ترجم هذه الجملة عن {t}",
   "اكتب لي رسالة قصيرة عن {t}", "ما رأيك في {t}؟", "hello how are you",
   "explain {t} in simple words", "translate this sentence about {t}",
   "write a short message about {t}", "tell me a joke about {t}"],
  ["صباح الخير، حدثني عن {t}", "لخص لي فكرة {t} بكلمات سهلة",
   "good morning, chat with me about {t}", "give me a simple summary of {t}"]),
 "training": (
  ["درّب نموذجاً على بيانات {t}", "أريد تدريباً دقيقاً LoRA على {t}",
   "جهّز بيانات تدريب من ملفات {t}", "قيّم النموذج المدرب على {t}",
   "كم يكلف تدريب نموذج {t}؟", "train a model on {t} data",
   "fine-tune with LoRA on {t}", "prepare a training dataset from {t}",
   "evaluate the trained model on {t}", "export the model to GGUF {t}"],
  ["علّم النموذج من أمثلة {t} وقس أداءه", "ما حد الموارد المناسب لتدريب {t}؟",
   "teach the model using {t} examples", "advise me on GPU and cost to train {t}"]),
 "github-tools": (
  ["شغّل ruff لفحص كود {t}", "ابحث بـ ripgrep داخل {t}", "استعلم بـ jq عن JSON {t}",
   "ابنِ موقعاً ثابتاً بـ zola لـ{t}", "حوّل مستند typst إلى PDF {t}",
   "اضغط صورة PNG بـ oxipng {t}", "افحص سكربت godot للعبة {t}",
   "انطق بصوت piper البنت {t}", "اجرد مكونات syft لحزمة {t}",
   "وقّع ملف {t} بـ minisign", "run ruff on {t} code",
   "search with ripgrep in {t}", "query JSON with jq for {t}",
   "build a static site with zola for {t}", "compile typst to PDF {t}",
   "check the godot script for {t}",
   "شغّل actionlint على workflow {t}", "افحص terraform بـ tfsec لـ{t}",
   "ابنِ manifests بـ kustomize لـ{t}", "حوّل شرائح marp لعرض {t}",
   "رمّز صورة avif لـ{t}", "دقق workflow n8n لأتمتة {t}",
   "افحص الواجهة بـ playwright لـ{t}", "حوّل موقعاً بـ firecrawl إلى markdown {t}",
   "حلل قمع posthog لمنتج {t}", "خطط أداة composio لربط {t}",
   "run biome lint on {t}", "validate the sbom with cyclonedx for {t}"],
  ["استخدم أداة GitHub المناسبة لفحص {t}", "شغّل أداة محلية من أدوات GitHub على {t}",
   "use the right github tool for {t}", "run a local github binary on {t}",
   "أتمت {t} بنمط n8n آمن", "صوّر واجهة {t} بمتصفح حقيقي",
   "automate {t} with a safe workflow pattern",
   "screenshot the {t} interface in a real browser"]),
}
_SEED_EXTRA = {
 "planner": ["أحتاج خطة مفصلة قبل تنفيذ {t}", "نظّم مراحل مشروع {t} من البداية للنهاية",
   "ما ترتيب الخطوات الصحيح لإنجاز {t}؟", "ارسم لي مسار العمل الكامل لـ{t}",
   "i need a detailed plan before starting {t}", "outline the phases of {t}"],
 "python-developer": ["ساعدني أكتب دالة بايثون تخدم {t}", "السكربت الخاص بـ{t} يعطي خطأ، أصلحه",
   "حوّل فكرة {t} إلى كود يعمل", "برمجة {t} بلغة بايثون من الصفر",
   "help me write a python function for {t}", "turn the idea of {t} into working code"],
 "web-researcher": ["دوّر بالويب على معلومات دقيقة عن {t}", "ما يقوله الباحثون عن {t}؟ ابحث",
   "اجمع روابط ومصادر موثقة حول {t}", "تحقق من الأخبار المتداولة عن {t} عبر الإنترنت",
   "look for documented facts about {t} on the web", "what do researchers say about {t}? search"],
 "code-reviewer": ["دقّق في كود {t} وابحث عن الثغرات", "مراجعة أمنية شاملة لتنفيذ {t}",
   "هل توجد أخطاء منطقية في {t}؟ افحص", "قيّم نظافة وقابلية صيانة كود {t}",
   "audit {t} code for security holes", "check {t} implementation for logic errors"],
 "file-manager": ["اعرض قائمة الملفات الموجودة في {t}", "انقل ملف {t} وأعد تسميته",
   "اكتب محتوى جديداً داخل ملف {t}", "ابحث عن ملف {t} في مساحة العمل",
   "show the files stored in {t}", "rename and move the {t} file"],
 "android-assistant": ["من جوالي افتح قسم {t}", "أرسل إشعاراً أو أمراً لهاتفي بخصوص {t}",
   "شغّل على الجهاز المحمول {t}", "ادخل إعدادات الهاتف وفعّل {t}",
   "from my mobile open {t}", "activate {t} in phone settings"],
 "general-assistant": ["أهلا بك، ما أخبارك؟", "اشرح مفهوم {t} بأسلوب مبسط",
   "اكتب فقرة لطيفة عن {t}", "ساعدني أفهم {t} من الأساس",
   "hey there, how is your day?", "explain the concept of {t} simply"],
 "training": ["أريد نموذجاً مدرباً على أمثلة {t}", "ضبط دقيق للنموذج باستخدام بيانات {t}",
   "حوّل النموذج المدرب إلى Ollama {t}", "قارن أداء النموذج قبل وبعد تدريب {t}",
   "i want a model trained on {t} examples", "compare model quality before and after training on {t}"],
}
for _lab, _tpls in _SEED_EXTRA.items():
    _SEED[_lab] = (_SEED[_lab][0] + _tpls, _SEED[_lab][1])

_TOPICS = ["المتجر الإلكتروني", "حاسبة الرواتب", "تطبيق الملاحظات", "لعبة بسيطة",
           "الموقع الشخصي", "قاعدة البيانات", "the shop app", "a calculator",
           "the notes tool", "a small game", "the website", "the database"]
_HELDOUT_TOPICS = ["نظام الحجوزات", "أداة التقارير", "the booking system", "a report tool"]

def seed_router_data():
    train, heldout = [], []
    for label, (tr, ho) in _SEED.items():
        for i, tpl in enumerate(tr):
            for topic in (_TOPICS[i % len(_TOPICS)], _TOPICS[(i + 5) % len(_TOPICS)]):
                train.append({"text": tpl.format(t=topic), "label": label,
                              "provenance": "hand-written Sable seed (synthetic, documented)"})
        for i, tpl in enumerate(ho):
            for topic in _HELDOUT_TOPICS:
                heldout.append({"text": tpl.format(t=topic), "label": label,
                                "provenance": "hand-written Sable seed, held-out phrasings"})
    return train, heldout

def _normalize_ar(text):
    t = str(text).lower()
    t = re.sub(r"[\u064b-\u0652\u0640]", "", t)
    for a, b in (("إ", "ا"), ("أ", "ا"), ("آ", "ا"), ("ة", "ه"), ("ى", "ي"), ("ؤ", "و"), ("ئ", "ي")):
        t = t.replace(a, b)
    return t

# dim=16384 + IDF weighting chosen by grouped 4-fold CV over seed templates
# (2026-12-14): CV accuracy 0.754 vs 0.715 for dim=4096/no-IDF; dim=32768
# and stronger L2 were worse. Selection used train templates only, never
# the held-out phrasings.
ROUTER_DIM = 16384

def _features(text, dim=ROUTER_DIM, idf=None):
    toks = _tokens(_normalize_ar(text))
    feats = Counter()
    grams = list(toks) + [f"{a} {b}" for a, b in zip(toks, toks[1:])]
    s = " " + " ".join(toks) + " "
    grams += [s[i:i + n] for n in (3, 4, 5) for i in range(len(s) - n + 1)]
    for g in grams:
        idx = int(hashlib.md5(g.encode()).hexdigest()[:8], 16) % dim
        feats[idx] += 1.0
    if idf:
        default = idf.get("__default__", 1.0)
        feats = {k: v * idf.get(k, default) for k, v in feats.items()}
    norm = math.sqrt(sum(v * v for v in feats.values())) or 1.0
    return {k: v / norm for k, v in feats.items()}

def _compute_idf(feature_dicts):
    df = Counter()
    for f in feature_dicts:
        for k in f:
            df[k] += 1
    n = len(feature_dicts)
    idf = {k: math.log((1 + n) / (1 + v)) + 1.0 for k, v in df.items()}
    idf["__default__"] = math.log(1 + n) + 1.0
    return idf

class TinyRouter:
    """Multinomial logistic regression (SGD, L2, IDF features). Real
    training, tiny size."""
    def __init__(self, labels=None, dim=ROUTER_DIM):
        self.labels = list(labels or ROUTER_LABELS); self.dim = dim
        self.W = [[0.0] * dim for _ in self.labels]
        self.b = [0.0] * len(self.labels)
        self.idf = None
    def _scores(self, feats):
        return [self.b[i] + sum(self.W[i][k] * v for k, v in feats.items())
                for i in range(len(self.labels))]
    def predict(self, text):
        scores = self._scores(_features(text, self.dim, self.idf))
        m = max(scores); exps = [math.exp(s - m) for s in scores]
        tot = sum(exps); best = max(range(len(scores)), key=lambda i: scores[i])
        return {"label": self.labels[best],
                "confidence": round(exps[best] / tot, 4),
                "scores": {self.labels[i]: round(exps[i] / tot, 4)
                           for i in range(len(self.labels))}}
    def fit(self, rows, epochs=60, lr=0.6, l2=1e-4, seed=7):
        if int(epochs) < 1:
            raise ValueError("epochs must be >= 1")
        rows = [r for r in rows if r["label"] in self.labels]
        if not rows:
            raise ValueError("no training rows with known labels")
        raw = [_features(r["text"], self.dim) for r in rows]
        self.idf = _compute_idf(raw)
        data = [(_features(r["text"], self.dim, self.idf),
                 self.labels.index(r["label"])) for r in rows]
        rng = random.Random(seed); history = []
        for epoch in range(epochs):
            rng.shuffle(data); loss = correct = 0
            for feats, y in data:
                scores = self._scores(feats); m = max(scores)
                exps = [math.exp(s - m) for s in scores]; tot = sum(exps)
                probs = [e / tot for e in exps]
                loss += -math.log(max(probs[y], 1e-12))
                correct += max(range(len(scores)), key=lambda i: scores[i]) == y
                step = lr / (1 + epoch * 0.08)
                for i in range(len(self.labels)):
                    grad = probs[i] - (1.0 if i == y else 0.0)
                    if abs(grad) < 1e-9: continue
                    self.b[i] -= step * grad
                    Wi = self.W[i]
                    for k, v in feats.items():
                        Wi[k] -= step * (grad * v + l2 * Wi[k])
            if epoch % 10 == 0 or epoch == epochs - 1:
                history.append({"epoch": epoch + 1,
                                "loss": round(loss / len(data), 4),
                                "train_accuracy": round(correct / len(data), 4)})
        return history
    def to_dict(self):
        out = {"kind": "sable-tiny-router-logreg", "labels": self.labels,
               "dim": self.dim, "bias": self.b,
               "weights": {str(i): {str(k): round(v, 6) for k, v in enumerate(row) if v}
                           for i, row in enumerate(self.W)}}
        if self.idf:
            out["idf"] = {str(k): round(v, 6) for k, v in self.idf.items()}
        return out
    @classmethod
    def from_dict(cls, d):
        # The model file lives in the user workspace and may come from a
        # downloaded dataset: bound every dimension before allocating, so a
        # crafted dim/labels cannot OOM the server on load.
        if not isinstance(d, dict):
            raise ValueError("router model must be an object")
        labels, dim = d.get("labels"), d.get("dim")
        if not isinstance(labels, list) or not 1 <= len(labels) <= 256 \
                or not all(isinstance(x, str) and x for x in labels):
            raise ValueError("router labels must be 1..256 non-empty strings")
        if not isinstance(dim, int) or not 1 <= dim <= 65536:
            raise ValueError("router dim must be 1..65536")
        bias = d.get("bias")
        if not isinstance(bias, list) or len(bias) != len(labels) \
                or not all(isinstance(x, (int, float)) and math.isfinite(x)
                           for x in bias):
            raise ValueError("router bias must be finite numbers, one per label")
        weights = d.get("weights")
        if not isinstance(weights, dict):
            raise ValueError("router weights must be an object")
        r = cls(labels, dim); r.b = [float(x) for x in bias]
        for i, row in weights.items():
            if not isinstance(row, dict) or not 0 <= int(i) < len(labels):
                raise ValueError("router weight row out of range")
            for k, v in row.items():
                if not 0 <= int(k) < dim or not isinstance(v, (int, float)) \
                        or not math.isfinite(v):
                    raise ValueError("router weight out of range/non-finite")
                r.W[int(i)][int(k)] = float(v)
        idf = d.get("idf")  # optional: pre-IDF model files still load
        if idf is not None:
            if not isinstance(idf, dict) or len(idf) > dim + 1:
                raise ValueError("router idf must be an object within dim")
            parsed = {}
            for k, v in idf.items():
                if not isinstance(v, (int, float)) or not math.isfinite(v) \
                        or not 0 < v <= 100:
                    raise ValueError("router idf value out of range/non-finite")
                if k == "__default__":
                    parsed[k] = float(v)
                elif 0 <= int(k) < dim:
                    parsed[int(k)] = float(v)
                else:
                    raise ValueError("router idf key out of range")
            r.idf = parsed
        return r

def train_tiny_router(user=None, workspace=None, extra_rows=None, epochs=60):
    """Train on the documented seed (+ optional user-labelled rows), measure
    on held-out unseen phrasings, optionally save model+report to workspace."""
    train, heldout = seed_router_data()
    if extra_rows:
        if not isinstance(extra_rows, (list, tuple)):
            raise ValueError("extra_rows must be a list of {text, label}")
        for r in extra_rows:
            if not isinstance(r, dict):
                continue
            if r.get("label") in ROUTER_LABELS and r.get("text"):
                train.append({"text": str(r["text"]), "label": r["label"],
                              "provenance": "user-labelled"})
    # Before/after on the SAME held-out set: the untrained model (zero
    # weights) and the majority baseline are the honest "before".
    untrained = TinyRouter()
    before_acc = (sum(untrained.predict(r["text"])["label"] == r["label"]
                      for r in heldout) / len(heldout)) if heldout else 0.0
    t0 = time.time()
    model = TinyRouter(); history = model.fit(train, epochs=epochs)
    secs = round(time.time() - t0, 3)
    y_true = [r["label"] for r in heldout]
    y_pred = [model.predict(r["text"])["label"] for r in heldout]
    metrics = classification_metrics(y_true, y_pred)
    train_acc = sum(model.predict(r["text"])["label"] == r["label"]
                    for r in train) / len(train)
    report = {"model": "tiny agent-router (logistic regression, hashed n-grams)",
              "config": {"dim": ROUTER_DIM, "idf": True, "lr": 0.6, "l2": 1e-4,
                         "selection": "grouped 4-fold CV on train templates: "
                                      "0.754 vs 0.715 for dim=4096/no-IDF"},
              "labels": ROUTER_LABELS, "train_n": len(train),
              "heldout_n": len(heldout), "epochs": epochs,
              "train_seconds": secs, "history": history,
              "train_accuracy": round(train_acc, 4), "heldout": metrics,
              "before_after": {
                  "untrained_heldout_accuracy": round(before_acc, 4),
                  "majority_baseline_accuracy": metrics["majority_baseline_accuracy"],
                  "trained_heldout_accuracy": metrics["accuracy"],
                  "trained_accuracy_ci95": metrics["accuracy_ci95"],
                  "gain_over_untrained": round(metrics["accuracy"] - before_acc, 4),
                  "gain_over_majority": round(
                      metrics["accuracy"] - metrics["majority_baseline_accuracy"], 4)},
              "data_provenance": "hand-written Sable seed; held-out = unseen phrasings + unseen topics",
              "honesty": "هذا نموذج تصنيف صغير حقيقي (توجيه للوكيل المناسب) وليس LLM؛ "
                         "يثبت خط البيانات/التدريب/التقييم محلياً. تدريب LLM الفعلي بسكربت Colab."}
    if user and workspace:
        files_mod.write(user, Path(workspace), "training/router_model.json",
                        json.dumps(model.to_dict(), ensure_ascii=False))
        files_mod.write(user, Path(workspace), "training/router_report.json",
                        json.dumps(report, ensure_ascii=False, indent=2))
        db.audit(user, "training.tiny_router",
                 f"heldout_acc={metrics['accuracy']} n={len(heldout)}")
    return {"report": report, "model": model}

def load_router(workspace):
    p = Path(workspace) / "training" / "router_model.json"
    if not p.is_file():
        return None
    try:
        return TinyRouter.from_dict(json.loads(p.read_text(encoding="utf-8")))
    except Exception:
        return None

def route_with_router(workspace, text):
    model = load_router(workspace)
    return model.predict(text) if model else None

def status(workspace):
    ws = Path(workspace); out = {"workspace_training_dir": (ws / "training").is_dir()}
    man = ws / "training" / "manifest.json"
    if man.is_file():
        try: out["manifest"] = json.loads(man.read_text(encoding="utf-8"))
        except Exception: out["manifest"] = "unreadable"
    rep = ws / "training" / "router_report.json"
    if rep.is_file():
        try:
            r = json.loads(rep.read_text(encoding="utf-8"))
            out["tiny_router"] = {"heldout_accuracy": r["heldout"]["accuracy"],
                                  "heldout_n": r["heldout_n"],
                                  "train_n": r["train_n"]}
        except Exception:
            pass
    out["policy"] = advise_training()["policy"]
    return out

# ------------------------------------------------------------- Colab script
COLAB_SCRIPT = r'''#!/usr/bin/env python3
"""Sable SFT / LoRA / QLoRA training — run on YOUR Colab/cloud GPU.

No artificial limits from Sable: pass any --model/--epochs you choose.
Before starting, get advice:  /train advise  (chat) or
POST /api/training/advise — the agent estimates size/time/GPU/cost and
YOU pick. This script only warns if the GPU looks too small (OOM).

Setup (Colab cell):
  !pip install -q "trl>=0.12" "transformers>=4.44" "peft>=0.12" \
      "datasets>=2.20" "accelerate>=0.33" bitsandbytes
  # upload training/train.jsonl, val.jsonl, heldout.jsonl next to this file
Examples:
  python train_sft_lora.py --model Qwen/Qwen2.5-1.5B-Instruct --epochs 3
  python train_sft_lora.py --model Qwen/Qwen2.5-3B-Instruct  --epochs 3
  python train_sft_lora.py --model Qwen/Qwen2.5-7B-Instruct  --qlora --epochs 2
  python train_sft_lora.py --model <your-choice-any-size> --qlora --merge
Data rule: your own files / documented open data / open-teacher distillation
only. Never Claude/Groq/Gemini/GPT outputs.
"""
import argparse, json, os, sys

def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--model", default="Qwen/Qwen2.5-3B-Instruct",
                   help="any open HF model id you choose (verify its license)")
    p.add_argument("--train", default="training/train.jsonl")
    p.add_argument("--val", default="training/val.jsonl")
    p.add_argument("--heldout", default="training/heldout.jsonl")
    p.add_argument("--output", default="sable-adapter")
    p.add_argument("--epochs", type=float, default=3.0)
    p.add_argument("--lr", type=float, default=2e-4)
    p.add_argument("--seq-len", type=int, default=1024)
    p.add_argument("--batch", type=int, default=4)
    p.add_argument("--grad-accum", type=int, default=4)
    p.add_argument("--lora-r", type=int, default=16)
    p.add_argument("--qlora", action="store_true",
                   help="4-bit base (needed for 7B on a T4 15GB)")
    p.add_argument("--full", action="store_true", help="full fine-tune, no LoRA")
    p.add_argument("--merge", action="store_true",
                   help="merge adapter into base -> merged/ for GGUF export")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--resume", default=None,
                   help="checkpoint dir to resume from (Colab disconnects: "
                        "save checkpoints to Drive and resume, do not restart)")
    return p.parse_args()

def load_rows(path):
    if not os.path.exists(path):
        return []
    rows = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows

def to_text(row, tokenizer):
    msgs = [{"role": "user",
             "content": row["instruction"] + ("\n" + row["input"] if row.get("input") else "")},
            {"role": "assistant", "content": row["output"]}]
    if getattr(tokenizer, "chat_template", None):
        return tokenizer.apply_chat_template(msgs, tokenize=False)
    return f"### Instruction:\n{msgs[0]['content']}\n\n### Response:\n{msgs[1]['content']}"

def main():
    args = parse_args()
    import torch
    from datasets import Dataset
    from transformers import AutoModelForCausalLM, AutoTokenizer
    if not torch.cuda.is_available():
        print("WARNING: no CUDA GPU visible. Training will be extremely slow on CPU; "
              "use a Colab GPU runtime (T4) or your own cloud GPU.")
    else:
        props = torch.cuda.get_device_properties(0)
        print(f"GPU: {props.name}  VRAM: {props.total_memory/1e9:.1f}GB")
        if args.qlora is False and not args.full and "7B" in args.model and props.total_memory < 20e9:
            print("WARNING: 7B bf16 LoRA likely OOMs here; add --qlora (your choice, not a block).")
    train_rows, val_rows = load_rows(args.train), load_rows(args.val)
    if not train_rows:
        sys.exit(f"no training rows in {args.train} — build the dataset first (/train dataset)")
    print(f"train={len(train_rows)} val={len(val_rows)} model={args.model} "
          f"epochs={args.epochs} qlora={args.qlora} full={args.full}")
    import hashlib
    for path in (args.train, args.val, args.heldout):
        if os.path.exists(path):
            digest = hashlib.sha256(open(path, "rb").read()).hexdigest()
            print(f"dataset fingerprint {path} sha256={digest}")
    if not val_rows:
        print("WARNING: no val rows: overfitting will be invisible. "
              "Rebuild the dataset so val/heldout splits exist.")
    tokenizer = AutoTokenizer.from_pretrained(args.model)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    kwargs = {"torch_dtype": torch.bfloat16, "device_map": "auto"}
    if args.qlora:
        from transformers import BitsAndBytesConfig
        kwargs["quantization_config"] = BitsAndBytesConfig(
            load_in_4bit=True, bnb_4bit_quant_type="nf4",
            bnb_4bit_compute_dtype=torch.bfloat16, bnb_4bit_use_double_quant=True)
    model = AutoModelForCausalLM.from_pretrained(args.model, **kwargs)
    model.config.use_cache = False
    peft_config = None
    if not args.full:
        from peft import LoraConfig
        peft_config = LoraConfig(
            r=args.lora_r, lora_alpha=args.lora_r * 2, lora_dropout=0.05,
            bias="none", task_type="CAUSAL_LM",
            target_modules=["q_proj", "k_proj", "v_proj", "o_proj",
                            "gate_proj", "up_proj", "down_proj"])
    def make_ds(rows):
        return Dataset.from_list([{"text": to_text(r, tokenizer)} for r in rows])
    from trl import SFTConfig, SFTTrainer
    # TRL renamed max_seq_length -> max_length and added assistant-only
    # loss across versions: pass only what the installed version accepts,
    # so the same script runs on old and new Colab images.
    import inspect
    cfg_kwargs = dict(
        output_dir=args.output, num_train_epochs=args.epochs,
        per_device_train_batch_size=args.batch,
        gradient_accumulation_steps=args.grad_accum,
        learning_rate=args.lr, lr_scheduler_type="cosine", warmup_ratio=0.03,
        logging_steps=10, save_strategy="epoch",
        eval_strategy="epoch" if val_rows else "no",
        bf16=True, packing=False,
        gradient_checkpointing=True, report_to=[], seed=args.seed,
        dataset_text_field="text")
    accepted = inspect.signature(SFTConfig.__init__).parameters
    if "max_length" in accepted:
        cfg_kwargs["max_length"] = args.seq_len
    elif "max_seq_length" in accepted:
        cfg_kwargs["max_seq_length"] = args.seq_len
    if "assistant_only_loss" in accepted:
        # Train on the assistant reply only, not on the user's prompt:
        # better SFT signal per step (needs a chat template with
        # generation markers; TRL falls back loudly if unsupported).
        cfg_kwargs["assistant_only_loss"] = True
    cfg = SFTConfig(**cfg_kwargs)
    trainer = SFTTrainer(model=model, args=cfg, train_dataset=make_ds(train_rows),
                         eval_dataset=make_ds(val_rows) if val_rows else None,
                         peft_config=peft_config, processing_class=tokenizer)
    trainer.train(resume_from_checkpoint=args.resume)
    trainer.save_model(args.output)
    tokenizer.save_pretrained(args.output)
    print(f"saved adapter/model -> {args.output}")
    print("Watch: train loss down + val loss down = learning; val up = overfitting, stop earlier.")
    if args.merge and not args.full:
        print("merging LoRA into base (CPU bf16) -> merged/")
        from peft import PeftModel
        base = AutoModelForCausalLM.from_pretrained(
            args.model, torch_dtype=torch.bfloat16)
        merged = PeftModel.from_pretrained(base, args.output).merge_and_unload()
        merged.save_pretrained("merged"); tokenizer.save_pretrained("merged")
        print("merged/ ready. GGUF export:")
        print("  git clone --depth 1 https://github.com/ggml-org/llama.cpp")
        print("  pip install -r llama.cpp/requirements.txt")
        print("  python llama.cpp/convert_hf_to_gguf.py merged --outfile sable-f16.gguf --outtype f16")
        print("  cmake -S llama.cpp -B llama.cpp/build && cmake --build llama.cpp/build -j --target llama-quantize")
        print("  ./llama.cpp/build/bin/llama-quantize sable-f16.gguf sable-q4_k_m.gguf Q4_K_M")
        print("  ollama create sable-model -f Modelfile")
    print("Final check: generate answers for heldout.jsonl prompts (never trained on) "
          "and compare vs the base model before claiming improvement.")

if __name__ == "__main__":
    main()
'''
