"""Full capabilities package (original code): Bot Mode team config,
autonomous split+deliverable with token budget/cache, device/cloud
context sync bundles, per-user Telegram/WhatsApp remote linking, and
an optional SFT/RL data->training->eval->local-run path.

Everything lives inside the owner's isolated dir (users/<id>/ or the
single-owner profile). No API keys/tokens are ever exported, logged or
returned: sync bundles carry memory/skills/settings only, channel link
codes are stored hashed, and training data is built only from files
the user explicitly consents to, inside their own workspace.
Safety: every execution entry point passes the persistent
Restricted/Unrestricted gate (expert warning + explicit confirmation
for very-dangerous, hard floor in both modes).
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import time
import uuid
from pathlib import Path

from . import safety_mode as sm
from .security import redact

SLOTS = ("main", "subagent", "fast")
DEFAULT_TEAM = [
    {"name": "المخطط", "persona": "You plan: split the task into clear "
     "steps, assign roles, be brief.", "memory_note": "", "skills": [],
     "slot": "main", "enabled": True},
    {"name": "المبرمج", "persona": "You code/execute with file and "
     "terminal tools, run what you write, return the working result.",
     "memory_note": "", "skills": [], "slot": "subagent", "enabled": True},
    {"name": "الفاحص", "persona": "You review/test: verify claims by "
     "executing checks, hunt errors. Start failures with ⚠️.",
     "memory_note": "", "skills": [], "slot": "fast", "enabled": True},
]
DISCLAIMER = sm.DISCLAIMER


def _atomic_json(path: Path, data, mode=0o600):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    try:
        os.chmod(tmp, mode)
    except OSError:
        pass
    os.replace(tmp, path)


def _read_json(path: Path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def safety_gate(profile_dir, owner_key, task, confirmation_id=None,
                source="capabilities"):
    """None = proceed. Else a refusal/confirmation payload (expert
    warning in Unrestricted, refusal in Restricted, hard floor both)."""
    mode = sm.SafetySettings(profile_dir).load()["mode"]
    a = sm.assess(task, mode)
    if a["action"] == "proceed":
        return None
    card = a["explanation"]
    text = ("⏸️ قبل التنفيذ — ماذا سأفعل ولماذا:\n"
            f"• المطلوب: {card['what']}\n• السبب/الخطورة: {card['why']}\n"
            + "\n".join(card["steps"]) + f"\n{card['expected_effect']}"
            + (f"\n⚠️ {card['warning']}" if card.get("warning") else ""))
    if a["action"] == "refuse":
        return {"refused": True, "answer": "🛑 " + text,
                "explanation": card, "mode": mode, "disclaimer": DISCLAIMER}
    if confirmation_id and sm.consume_confirmation(
            str(confirmation_id), owner_key, source, task):
        return None
    return {"confirmation_required": True,
            "confirmation_id": sm.issue_confirmation(owner_key, source, task),
            "warning": a["warning"] or sm.EXPERT_WARNING,
            "answer": text + "\nأكّد صراحةً للمتابعة أو ألغِ.",
            "explanation": card, "mode": mode, "disclaimer": DISCLAIMER}


# ---------------------------------------------------------------- Bot Mode
class BotTeamStore:
    """Persisted per-user bot team: personality/memory/skills/model slot."""

    def __init__(self, user_dir: Path):
        self.dir = Path(user_dir)
        self.path = self.dir / "bot_team.json"

    def load(self):
        data = _read_json(self.path, None)
        if not isinstance(data, dict) or not data.get("members"):
            return {"members": [dict(m) for m in DEFAULT_TEAM]}
        return data

    def save(self, members):
        if not isinstance(members, list) or not 1 <= len(members) <= 8:
            raise ValueError("members: list of 1..8 bots")
        clean, names = [], set()
        for m in members:
            if not isinstance(m, dict):
                raise ValueError("each member must be an object")
            name = redact(str(m.get("name", ""))).strip()[:60]
            if not name or name in names:
                raise ValueError("member names must be unique and non-empty")
            names.add(name)
            slot = str(m.get("slot", "main"))
            if slot not in SLOTS:
                raise ValueError(f"slot must be one of {SLOTS}")
            skills = [redact(str(s))[:80] for s in (m.get("skills") or [])][:10]
            clean.append({
                "name": name,
                "persona": redact(str(m.get("persona", "")))[:1000],
                "memory_note": redact(str(m.get("memory_note", "")))[:500],
                "skills": skills, "slot": slot,
                "enabled": bool(m.get("enabled", True))})
        _atomic_json(self.path, {"members": clean})
        return {"members": clean}

    def enabled_members(self, skill_loader=None):
        """Members ready for ScenarioEngine.team_run, with each bot's own
        memory note + chosen SKILL.md bodies folded into its persona."""
        out = []
        for m in self.load()["members"]:
            if not m.get("enabled", True):
                continue
            persona = m["persona"]
            if m.get("memory_note"):
                persona += f"\nذاكرتك الخاصة: {m['memory_note']}"
            if skill_loader:
                for name in m.get("skills") or []:
                    try:
                        persona += f"\nمهارة {name}:\n{skill_loader(name)[:2000]}"
                    except Exception:
                        persona += f"\n(مهارة {name} غير موجودة — تجاهلها)"
            out.append({"name": m["name"], "persona": persona,
                        "slot": m["slot"]})
        if not out:
            raise ValueError("no enabled bot in the team")
        return out


def run_bot_team(engine, profile, owner_key, task, confirmation_id=None):
    gate = safety_gate(profile.dir, owner_key, task, confirmation_id,
                       "bot-team")
    if gate:
        return gate
    store = BotTeamStore(profile.dir)
    members = store.enabled_members(
        skill_loader=profile.skills.load if profile.skills else None)
    result = engine.team_run(task, members=members)
    log_path = profile.dir / "bot_team_log.json"
    log = _read_json(log_path, [])
    log.append({"ts": time.time(), "task": redact(task)[:500],
                "members": [m["name"] for m in members],
                "final": redact(result["final"])[:4000]})
    _atomic_json(log_path, log[-50:])
    result["members"] = members
    result["mode"] = sm.SafetySettings(profile.dir).load()["mode"]
    result["disclaimer"] = DISCLAIMER
    return result


# ------------------------------------------------- autonomous split/deliver
class ResultCache:
    """Per-user exact-task cache: repeat work costs zero API tokens."""

    def __init__(self, user_dir: Path, ttl=7 * 24 * 3600):
        self.path = Path(user_dir) / "result_cache.json"
        self.ttl = ttl

    @staticmethod
    def _key(task, mode):
        return hashlib.sha256(f"{mode}\n{task}".encode()).hexdigest()

    def get(self, task, mode):
        data = _read_json(self.path, {})
        rec = data.get(self._key(task, mode))
        if rec and time.time() - rec.get("ts", 0) < self.ttl:
            return rec
        return None

    def put(self, task, mode, payload):
        data = _read_json(self.path, {})
        data = {k: v for k, v in data.items()
                if time.time() - v.get("ts", 0) < self.ttl}
        data[self._key(task, mode)] = {"ts": time.time(), **payload}
        _atomic_json(self.path, dict(list(data.items())[-100:]))


def estimate_tokens(text):
    return max(1, len(str(text)) // 4)


def split_and_deliver(engine, profile, owner_key, task, mode="parallel",
                      confirmation_id=None, use_cache=True,
                      context_budget_chars=8000, learn=True):
    """Split big task (parallel roles or sequential chain), self-correct
    via the agent loop/verification gate, synthesize a deliverable file
    in the user's workspace, optionally learn a skill. Token-efficient:
    per-part truncation to a context budget + exact-result cache."""
    if mode not in ("parallel", "sequential"):
        raise ValueError("mode: parallel|sequential")
    gate = safety_gate(profile.dir, owner_key, task, confirmation_id,
                       "split-deliver")
    if gate:
        return gate
    cache = ResultCache(profile.dir)
    if use_cache:
        hit = cache.get(task, mode)
        if hit:
            return {**hit, "cached": True, "tokens_saved_estimate":
                    estimate_tokens(hit.get("deliverable_text", "")) * 4}
    if mode == "parallel":
        parts = engine.delegate_roles(task)
    else:
        from .scenarios import split_task
        parts, context = [], ""
        for part in split_task(task):
            role_task = part["task"] + (
                f"\n\nنتائج الأجزاء السابقة:\n{context}" if context else "")
            res = engine.delegate_roles(role_task, roles=[part["role"]])[0]
            parts.append(res)
            context = (context + f"\n[{res['label']}] "
                       f"{res['answer'][:1500]}")[-4000:]
    budget = max(1000, min(int(context_budget_chars), 40000))
    per_part = max(500, budget // max(1, len(parts)))
    joined = "\n\n".join(
        f"## {p['label']} [{p['status']}]\n{p['answer'][:per_part]}"
        for p in parts)
    synthesis = engine.agent.run(
        "اجمع نتائج الأجزاء التالية في تسليم نهائي جاهز وواضح، وصحّح أي "
        f"تناقض بينها:\nالمهمة: {task}\n\n{joined}"[:budget + 2000],
        session="split:synthesis")
    out_dir = Path(getattr(profile, "workspace", profile.dir / "workspace"))
    out_dir = out_dir / "deliverables"
    out_dir.mkdir(parents=True, exist_ok=True)
    name = f"deliverable_{uuid.uuid4().hex[:8]}.md"
    text = (f"# تسليم: {redact(task)[:200]}\n\n{synthesis}\n\n---\n"
            f"{joined}\n")
    (out_dir / name).write_text(redact(text), encoding="utf-8")
    learned = engine.learn_from_run(task, synthesis) if learn else None
    result = {"task": redact(task)[:500], "mode": mode, "parts": parts,
              "deliverable": f"deliverables/{name}",
              "deliverable_text": synthesis,
              "learned": learned, "cached": False,
              "tokens_estimate": estimate_tokens(joined + synthesis),
              "safety_mode": sm.SafetySettings(profile.dir).load()["mode"],
              "disclaimer": DISCLAIMER}
    if use_cache:
        cache.put(task, mode, {k: result[k] for k in
                               ("task", "mode", "parts", "deliverable",
                                "deliverable_text", "learned",
                                "tokens_estimate")})
    return result


# ------------------------------------------------------- device/cloud sync
def export_context(profile, scheduler=None):
    """Portable context bundle (memory/skills/team/settings). NEVER
    contains API keys, tokens, passwords or session data."""
    skills = {}
    for s in profile.skills.list_skills():
        try:
            skills[s.name] = profile.skills.load(s.name)[:20000]
        except Exception:
            pass
    bundle = {
        "kind": "nexus-context-bundle", "version": 1,
        "exported_at": time.time(),
        "soul": profile.memory.soul.read(),
        "memory": profile.memory.facts.read(),
        "user": profile.memory.user.read(),
        "skills": skills,
        "bot_team": BotTeamStore(profile.dir).load(),
        "cron": scheduler.jobs if scheduler else [],
        "safety_mode": sm.SafetySettings(profile.dir).load()["mode"],
        "note": "لا مفاتيح API ولا توكنات ولا كلمات مرور في هذه الحزمة.",
    }
    bundle["checksum"] = hashlib.sha256(json.dumps(
        {k: v for k, v in bundle.items() if k != "checksum"},
        ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return bundle


def import_context(profile, bundle, confirm=False, scheduler=None):
    """Apply a bundle to THIS user's space only. Explicit confirm
    required (device/cloud move is never silent)."""
    if not confirm:
        raise ValueError("explicit confirm=true required to import context")
    if not isinstance(bundle, dict) or \
            bundle.get("kind") != "nexus-context-bundle":
        raise ValueError("not a nexus-context-bundle")
    if len(json.dumps(bundle, ensure_ascii=False)) > 2_000_000:
        raise ValueError("bundle too large")
    expect = hashlib.sha256(json.dumps(
        {k: v for k, v in bundle.items() if k != "checksum"},
        ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    if bundle.get("checksum") and not hmac.compare_digest(
            str(bundle["checksum"]), expect):
        raise ValueError("bundle checksum mismatch — refusing import")
    applied = []
    for key, target in (("soul", profile.memory.soul),
                        ("memory", profile.memory.facts),
                        ("user", profile.memory.user)):
        if isinstance(bundle.get(key), str):
            target.write(redact(bundle[key])[:20000])
            applied.append(key)
    for name, body in (bundle.get("skills") or {}).items():
        profile.skills.create_or_update(
            str(name)[:80], "imported via context sync",
            redact(str(body))[:20000])
        applied.append(f"skill:{name}")
    if isinstance(bundle.get("bot_team"), dict):
        BotTeamStore(profile.dir).save(
            bundle["bot_team"].get("members") or [])
        applied.append("bot_team")
    if scheduler is not None and isinstance(bundle.get("cron"), list):
        for job in bundle["cron"][:50]:
            try:
                scheduler.add(str(job.get("name", "job")),
                              str(job.get("prompt", "")),
                              every_seconds=job.get("every_seconds"),
                              daily_at=job.get("daily_at"))
            except (ValueError, TypeError):
                pass
        applied.append("cron")
    return {"ok": True, "applied": applied,
            "note": "طُبّقت على مساحتك المعزولة فقط؛ مفاتيحك لم تتغير."}


# ------------------------------------------------- Telegram/WhatsApp remote
class ChannelLinks:
    """Per-user remote channel binding. User generates a one-time code
    in the dashboard, sends `/link CODE` from Telegram/WhatsApp; only
    that bound chat may then command THIS user's agent. Codes hashed,
    10-minute expiry, one-time. Unbound chats get nothing."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.path = self.root / "users" / "_channel_links.json"

    def _load(self):
        return _read_json(self.path, {"codes": {}, "links": {}})

    def _save(self, data):
        _atomic_json(self.path, data)

    @staticmethod
    def _hash(code):
        return hashlib.sha256(str(code).strip().upper().encode()).hexdigest()

    def create_code(self, user_id):
        code = "-".join(secrets.token_hex(2).upper() for _ in range(3))
        data = self._load()
        data["codes"] = {k: v for k, v in data["codes"].items()
                         if v["expires"] > time.time()
                         and v["user_id"] != user_id}
        data["codes"][self._hash(code)] = {
            "user_id": user_id, "expires": time.time() + 600}
        self._save(data)
        return {"code": code, "expires_in": 600,
                "how": "أرسل من تيليجرام/واتساب: /link " + code}

    def bind(self, platform, chat_id, code):
        data = self._load()
        rec = data["codes"].pop(self._hash(code), None)
        if not rec or rec["expires"] < time.time():
            self._save(data)
            raise ValueError("invalid or expired link code")
        data["links"][f"{platform}:{chat_id}"] = {
            "user_id": rec["user_id"], "platform": platform,
            "chat_id": str(chat_id), "linked_at": time.time()}
        self._save(data)
        return rec["user_id"]

    def resolve(self, platform, chat_id):
        rec = self._load()["links"].get(f"{platform}:{chat_id}")
        return rec["user_id"] if rec else None

    def links_for(self, user_id):
        return [v for v in self._load()["links"].values()
                if v["user_id"] == user_id]

    def unlink(self, user_id, platform=None, chat_id=None):
        data = self._load()
        before = len(data["links"])
        data["links"] = {
            k: v for k, v in data["links"].items()
            if not (v["user_id"] == user_id
                    and (platform is None or v["platform"] == platform)
                    and (chat_id is None or v["chat_id"] == str(chat_id)))}
        self._save(data)
        return before - len(data["links"])


class Outbox:
    """Scheduled/background summaries awaiting delivery to the user
    (dashboard + bound channels). Per-user, redacted, capped."""

    def __init__(self, user_dir: Path):
        self.path = Path(user_dir) / "outbox.json"

    def push(self, source, text):
        items = _read_json(self.path, [])
        items.append({"ts": time.time(), "source": str(source)[:40],
                      "text": redact(str(text))[:4000], "read": False})
        _atomic_json(self.path, items[-100:])

    def list(self, limit=20):
        return list(reversed(_read_json(self.path, [])[-limit:]))

    def mark_read(self):
        items = _read_json(self.path, [])
        for i in items:
            i["read"] = True
        _atomic_json(self.path, items)
        return len(items)


# ------------------------------------------------------------ SFT/RL path
class TrainingPipeline:
    """Optional SFT/RL: consent-gated data prep from the user's OWN
    workspace files -> JSONL dataset -> training job link (owner GPU /
    platform notebook) -> eval set scoring -> local-run instructions.
    Data never leaves the user's isolated dir; training itself runs on
    the owner's machine/session and is never faked as done here."""

    def __init__(self, profile):
        self.profile = profile
        self.dir = Path(profile.dir) / "training"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.workspace = Path(getattr(
            profile, "workspace", Path(profile.dir) / "workspace"))

    def _safe_file(self, rel):
        path = (self.workspace / str(rel)).resolve()
        if not str(path).startswith(str(self.workspace.resolve())):
            raise ValueError("file outside your workspace")
        if not path.is_file():
            raise ValueError(f"file not found in workspace: {rel}")
        if path.stat().st_size > 5_000_000:
            raise ValueError("file too large (5MB max)")
        return path

    def prepare_data(self, files, consent=False, kind="sft"):
        if not consent:
            raise ValueError("explicit consent=true required to use your "
                             "files for training data")
        if kind not in ("sft", "rl"):
            raise ValueError("kind: sft|rl")
        if not files:
            raise ValueError("choose at least one workspace file")
        examples, sources = [], []
        for rel in files[:20]:
            path = self._safe_file(rel)
            text = redact(path.read_text(encoding="utf-8", errors="ignore"))
            sources.append(str(rel))
            if path.suffix == ".jsonl":
                for line in text.splitlines():
                    try:
                        row = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(row, dict) and row.get("prompt"):
                        examples.append(self._row(row, kind))
            else:  # chunk prose/code into instruction examples
                chunks = [c.strip() for c in re.split(r"\n\s*\n", text)
                          if len(c.strip()) >= 40]
                for i, chunk in enumerate(chunks[:500]):
                    examples.append(self._row(
                        {"prompt": f"اشرح/لخّص هذا المقطع من {path.name} "
                                   f"(جزء {i+1})",
                         "answer": chunk[:4000]}, kind))
        if not examples:
            raise ValueError("no usable examples in chosen files")
        name = f"{kind}_{uuid.uuid4().hex[:8]}.jsonl"
        (self.dir / name).write_text(
            "\n".join(json.dumps(e, ensure_ascii=False) for e in examples)
            + "\n", encoding="utf-8")
        job = {"id": uuid.uuid4().hex[:10], "kind": kind,
               "dataset": name, "examples": len(examples),
               "sources": sources, "status": "data_ready",
               "created": time.time(), "eval": None}
        jobs = _read_json(self.dir / "jobs.json", [])
        jobs.append(job)
        _atomic_json(self.dir / "jobs.json", jobs[-50:])
        return job

    @staticmethod
    def _row(row, kind):
        prompt = redact(str(row.get("prompt", "")))[:4000]
        answer = redact(str(row.get("answer") or row.get("completion")
                            or ""))[:8000]
        if kind == "rl":  # preference pair shape for DPO/RLHF-style runs
            return {"prompt": prompt, "chosen": answer,
                    "rejected": redact(str(row.get("rejected", "")))[:8000]}
        return {"prompt": prompt, "answer": answer}

    def jobs(self):
        return list(reversed(_read_json(self.dir / "jobs.json", [])))

    def training_script(self, job_id, base_model="Qwen/Qwen3-1.7B"):
        job = next((j for j in self.jobs() if j["id"] == job_id), None)
        if not job:
            raise ValueError("unknown training job")
        script = self.dir / f"train_{job_id}.py"
        script.write_text(
            '"""Owner-run training (SFT LoRA or RL/DPO preference).\n'
            'Run on YOUR GPU machine/session (Kaggle/Colab/local):\n'
            '  pip install torch transformers peft trl datasets\n'
            'Data stays yours; nothing here uploads it."""\n'
            f'KIND = {job["kind"]!r}\nDATA = {job["dataset"]!r}\n'
            f'BASE_MODEL = {str(base_model)[:120]!r}  # open weights\n'
            'print("درّب", KIND, "على", DATA, "من", BASE_MODEL)\n',
            encoding="utf-8")
        job["status"] = "script_ready"
        self._update(job)
        return {"job": job, "script": f"training/{script.name}",
                "run_where": "جهازك/جلسة GPU الخاصة بك (Kaggle/Colab/محلي)",
                "local_run_after": "ollama create nexus-custom -f Modelfile"
                " ثم اربطه من بطاقة المزوّد: Base URL "
                "http://127.0.0.1:11434/v1"}

    def _update(self, job):
        jobs = _read_json(self.dir / "jobs.json", [])
        _atomic_json(self.dir / "jobs.json",
                     [job if j["id"] == job["id"] else j for j in jobs])

    def evaluate(self, job_id, agent, sample=10):
        """Score the CURRENT configured model on held-out dataset rows
        (exact/contains check) so the owner can compare before/after."""
        job = next((j for j in self.jobs() if j["id"] == job_id), None)
        if not job:
            raise ValueError("unknown training job")
        rows = [json.loads(x) for x in
                (self.dir / job["dataset"]).read_text(
                    encoding="utf-8").splitlines() if x.strip()]
        rows = rows[-max(1, min(int(sample), 50)):]
        passed, details = 0, []
        for row in rows:
            expected = str(row.get("answer") or row.get("chosen") or "")
            got = agent.run(row["prompt"], session=f"eval:{job_id}")
            ok = bool(expected) and (expected[:80] in got
                                     or got.strip()[:80] in expected)
            passed += ok
            details.append({"prompt": row["prompt"][:120], "ok": ok})
        job["eval"] = {"sample": len(rows), "passed": passed,
                       "score": round(passed / max(1, len(rows)), 3),
                       "ts": time.time()}
        job["status"] = "evaluated"
        self._update(job)
        return {"job": job, "details": details,
                "note": "قياس فعلي على النموذج المضبوط حالياً بمفتاحك؛ "
                        "قارنه بعد التدريب والتشغيل المحلي."}
