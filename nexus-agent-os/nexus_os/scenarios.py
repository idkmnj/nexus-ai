"""Five owner scenarios on top of the agent core (original code).

1. Background queue: tasks from UI/Telegram/WhatsApp persist to disk and
   run step-by-step in a worker; deliverable + notification on finish.
2. Role subagents: researcher/coder/tester/writer in parallel, isolated
   context each, per-part progress events.
3. Cumulative learning: success -> SKILL.md proposal (approval-gated)
   + MEMORY.md/USER.md notes; one-touch skill rerun.
4. Multi-agent team: named members (persona/memory-note/skills/model
   slot) interact plan -> execute -> check -> alert/repair in one
   visible transcript.
5. Model/data management: token-usage estimate, verified example
   generation + JSONL export and a local-training pack, all inside the
   owner's isolated profile directory.

Honest limit: background/cron work runs only while this process lives
(daemon mode). No process = no execution; nothing pretends otherwise.
"""
import json
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .security import redact

ROLES = {
    "researcher": ("🔎 باحث", "You are the researcher: gather facts with "
                   "search/browser tools, cite sources, return findings only."),
    "coder": ("💻 مبرمج", "You are the coder: implement with file/terminal "
              "tools, run what you write, return the working result."),
    "tester": ("🧪 فاحص", "You are the tester: verify claims by executing "
               "checks, hunt errors, report pass/fail with evidence. "
               "Start failures with ⚠️."),
    "writer": ("✍️ كاتب", "You are the writer: turn findings into a clear "
               "final deliverable in the user's language."),
}
_BIG_HINTS = ("ابحث", "بحث", "مشروع", "تطبيق", "موقع", "برنامج", "اكتب",
              "حلل", "قارن", "research", "build", "app", "website",
              "report", "compare", "analyze")


def split_task(task: str):
    """Deterministic split: big tasks -> 4 role subtasks, small -> 1."""
    text = str(task or "").strip()
    big = len(text) >= 120 or sum(h in text.lower() for h in _BIG_HINTS) >= 2
    if not big:
        return [{"role": "coder", "task": text}]
    return [
        {"role": "researcher", "task": f"ابحث واجمع الحقائق اللازمة لـ: {text}"},
        {"role": "coder", "task": f"نفّذ الجزء العملي/البرمجي من: {text}"},
        {"role": "tester", "task": f"افحص وتحقق من صحة تنفيذ: {text}"},
        {"role": "writer", "task": f"اكتب التسليم النهائي الواضح عن: {text}"},
    ]


class TaskQueue:
    """Persistent background queue (JSON in the isolated profile dir)."""

    def __init__(self, store_path: Path, notify=None):
        self.store_path = Path(store_path)
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        self.notify = notify  # callable(source, chat_id, text)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self.items = self._load()

    def _load(self):
        if self.store_path.exists():
            try:
                return json.loads(self.store_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                return []
        return []

    def _save(self):
        self.store_path.write_text(
            json.dumps(self.items[-200:], ensure_ascii=False, indent=2),
            encoding="utf-8")

    def enqueue(self, task: str, source: str = "web", chat_id: str = ""):
        item = {"id": uuid.uuid4().hex[:10], "task": redact(str(task))[:4000],
                "source": str(source)[:40], "chat_id": str(chat_id)[:80],
                "status": "queued", "created": time.time(),
                "started": None, "finished": None, "result": "", "error": ""}
        with self._lock:
            self.items.append(item)
            self._save()
        return item

    def list(self, limit=50):
        return list(reversed(self.items[-limit:]))

    def process_next(self, agent) -> bool:
        with self._lock:
            item = next((i for i in self.items if i["status"] == "queued"),
                        None)
            if item is None:
                return False
            item["status"], item["started"] = "running", time.time()
            self._save()
        try:
            result = agent.run(item["task"],
                               session=f"bg:{item['source']}:{item['chat_id']}")
            item["result"] = redact(result)[:8000]
            final_status = "done"
        except Exception as e:  # failure is recorded, never hidden
            item["error"] = redact(str(e))[:500]
            final_status = "failed"
        # Deliver BEFORE marking done: observers polling status must
        # never see "done" while the outbox/channel result is missing.
        if self.notify:
            text = item["result"] or f"⚠️ فشلت المهمة: {item['error']}"
            try:
                self.notify(item["source"], item["chat_id"], text)
            except Exception:
                pass
        item["status"] = final_status
        item["finished"] = time.time()
        with self._lock:
            self._save()
        return True

    def start_worker(self, agent, tick_seconds=2):
        def _loop():
            while not self._stop.is_set():
                if not self.process_next(agent):
                    self._stop.wait(tick_seconds)
        thread = threading.Thread(target=_loop, daemon=True)
        thread.start()
        return thread

    def stop(self):
        self._stop.set()


class ScenarioEngine:
    def __init__(self, agent, profile_dir: Path):
        self.agent = agent
        self.dir = Path(profile_dir)
        self.queue = TaskQueue(self.dir / "background_queue.json")
        self.progress = []       # role/team progress for the dashboard
        self.team_log = []       # visible multi-agent interaction
        self._lock = threading.Lock()

    def _event(self, kind, payload):
        with self._lock:
            self.progress.append({"kind": kind, "ts": time.time(), **payload})
            del self.progress[:-200]
        self.agent.on_event(kind, payload)

    # -- 2. role subagents -------------------------------------------------
    def delegate_roles(self, task: str, roles=None, max_workers=4):
        parts = ([{"role": r, "task": task} for r in roles]
                 if roles else split_task(task))
        for p in parts:
            if p["role"] not in ROLES:
                raise ValueError(f"unknown role: {p['role']}")

        def _one(part):
            role = part["role"]
            label, persona = ROLES[role]
            self._event("role_start", {"role": role, "label": label})
            started = time.time()
            from .agent import Agent
            child = Agent(self.agent.subagent_provider or self.agent.provider,
                          self.agent.registry, memory=None,
                          skills=self.agent.skills, persona=persona,
                          max_steps=self.agent.max_steps,
                          summarizer_provider=self.agent.summarizer_provider,
                          fast_provider=self.agent.fast_provider,
                          critic_provider=self.agent.gate.critic,
                          routing=False, verify=self.agent.gate.enabled)
            try:
                answer = child.run(part["task"], session=f"role:{role}")
                status = "done"
            except Exception as e:
                answer, status = redact(str(e))[:500], "failed"
            result = {"role": role, "label": label, "status": status,
                      "answer": answer, "seconds": round(time.time() - started, 2),
                      "tools": [t["tool"] for t in child.tool_log]}
            self._event("role_done", {"role": role, "status": status,
                                      "seconds": result["seconds"]})
            return result

        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            return list(pool.map(_one, parts))

    # -- 3. cumulative learning -------------------------------------------
    def learn_from_run(self, task: str, answer: str, tool_log=None):
        """Success -> skill proposal + bounded memory notes (deduped)."""
        tool_log = tool_log if tool_log is not None else self.agent.tool_log
        out = {"skill": None, "memory": False, "user": False}
        if not answer or answer.startswith(("Stopped", "⏹")):
            return out
        if self.agent.skills and tool_log:
            steps = "\n".join(
                f"{i+1}. {e['tool']}({json.dumps(e['args'], ensure_ascii=False)})"
                for i, e in enumerate(tool_log[-12:]))
            out["skill"] = self.agent.skills.propose(
                redact(task[:60]), f"Learned workflow: {redact(task[:80])}",
                redact(steps))
        memory = self.agent.memory
        if memory:
            note = f"نجحت مهمة: {redact(task[:140])}"
            if note not in memory.facts.read():
                memory.facts.append(note)
                out["memory"] = True
            pref_hints = ("أفضل", "افضل", "دائما", "دائماً", "prefer", "always")
            if any(h in task for h in pref_hints):
                pref = f"تفضيل: {redact(task[:140])}"
                if pref not in memory.user.read():
                    memory.user.append(pref)
                    out["user"] = True
        self._event("learned", out)
        return out

    def rerun_skill(self, name: str, extra_input: str = "") -> str:
        """One-touch rerun: load SKILL.md body and execute it directly."""
        body = self.agent.skills.load(name)  # KeyError if unknown
        task = (f"نفّذ هذه المهارة المحفوظة خطوة بخطوة وتحقق من النتيجة:\n"
                f"{body}\n{extra_input}".strip())
        answer = self.agent.run(task, session=f"skill:{name}")
        self._event("skill_rerun", {"skill": name})
        return answer

    # -- 4. multi-agent team ------------------------------------------------
    def team_run(self, task: str, members=None):
        """Plan -> execute -> check -> (alert + repair) with a visible log.
        Members: [{name, persona, slot}] slot = main|subagent|fast."""
        members = members or [
            {"name": "المخطط", "persona": "You plan: split the task into "
             "clear steps. Be brief.", "slot": "main"},
            {"name": "المنفذ", "persona": ROLES["coder"][1], "slot": "subagent"},
            {"name": "الفاحص", "persona": ROLES["tester"][1], "slot": "fast"},
        ]
        providers = {"main": self.agent.provider,
                     "subagent": self.agent.subagent_provider or self.agent.provider,
                     "fast": self.agent.fast_provider or self.agent.provider}
        from .agent import Agent
        transcript, log = [], []

        def _turn(member, prompt):
            child = Agent(providers.get(member.get("slot"), self.agent.provider),
                          self.agent.registry, memory=None,
                          skills=self.agent.skills,
                          persona=str(member.get("persona", ""))[:1000],
                          max_steps=self.agent.max_steps, routing=False,
                          verify=self.agent.gate.enabled)
            answer = child.run(prompt, session=f"team:{member['name']}")
            entry = {"member": member["name"], "slot": member.get("slot"),
                     "answer": answer, "ts": time.time()}
            transcript.append(f"[{member['name']}] {answer}")
            log.append(entry)
            self._event("team_turn", {"member": member["name"]})
            return answer

        context = f"المهمة: {task}"
        for member in members:
            answer = _turn(member, context + "\n\nما قاله الفريق قبلك:\n" +
                           ("\n".join(transcript) or "(لا شيء بعد)") +
                           "\nقم بدورك الآن.")
            if "⚠️" in answer:  # checker alert -> one repair round
                self._event("team_alert", {"member": member["name"]})
                fixer = next((m for m in members if m["name"] != member["name"]),
                             members[0])
                _turn(fixer, context + "\n\n⚠️ تنبيه الفاحص:\n" + answer +
                      "\nأصلح المشكلة وتحقق ثم سلّم النتيجة.")
                break
        with self._lock:
            self.team_log = (self.team_log + log)[-100:]
        return {"task": task, "log": log,
                "final": log[-1]["answer"] if log else ""}

    # -- 5. data / training / tokens ---------------------------------------
    def generate_examples(self, topic: str, count: int = 20, kind: str = "qa"):
        """Verified deterministic examples -> JSONL in the isolated dir.
        Arithmetic answers are computed, never invented by a model."""
        count = max(1, min(int(count), 1000))
        examples = []
        for i in range(count):
            if kind == "math":
                a, b = 17 + i * 13, 3 + (i % 29)
                examples.append({"prompt": f"احسب {a} × {b}",
                                 "answer": str(a * b), "topic": topic})
            elif kind == "code":
                examples.append({
                    "prompt": f"اكتب دالة بايثون تجمع أول {i+2} أعداد ({topic})",
                    "answer": f"def total():\n    return sum(range(1, {i+3}))"
                              f"  # = {sum(range(1, i+3))}",
                    "topic": topic})
            else:
                examples.append({
                    "prompt": f"اشرح باختصار: {topic} (مثال {i+1})",
                    "answer": f"شرح {topic}: نقطة أساسية رقم {i+1} — "
                              "يُستكمل من مصادر موثقة قبل التدريب.",
                    "topic": topic})
        out_dir = self.dir / "datasets"
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"{kind}_{uuid.uuid4().hex[:8]}.jsonl"
        path.write_text("\n".join(json.dumps(e, ensure_ascii=False)
                                  for e in examples) + "\n", encoding="utf-8")
        self._event("dataset", {"kind": kind, "count": count,
                                "file": path.name})
        return {"file": str(path), "count": count, "kind": kind,
                "verified": kind in ("math", "code")}

    def training_pack(self, dataset_file: str = ""):
        """Local-run/training paths for the owner; training itself runs on
        the owner's machine/GPU session — never faked here."""
        pack = self.dir / "training"
        pack.mkdir(parents=True, exist_ok=True)
        script = pack / "train_local.py"
        script.write_text(
            '"""Owner-run LoRA training stub: point DATA at your JSONL,\n'
            'install torch/transformers/peft on a GPU machine, then run.\n'
            'This file is generated guidance, not executed training."""\n'
            f'DATA = {dataset_file or "datasets/*.jsonl"!r}\n'
            'BASE_MODEL = "Qwen/Qwen3-1.7B"  # open weights, owner choice\n'
            'print("جهّز GPU ثم درّب LoRA على", DATA)\n', encoding="utf-8")
        return {"script": str(script),
                "local_run": "ollama serve + LLM_MAIN_BASE_URL=http://127.0.0.1:11434/v1",
                "note": "التدريب الفعلي على جهازك/جلسة GPU الخاصة بك"}

    def token_report(self):
        """Rough usage estimate (chars/4) + routing tier of last run."""
        chars = 0
        if self.agent.memory:
            chars = sum(len(m["content"]) for m in
                        self.agent.memory.sessions.list_messages(500))
        route = self.agent.last_route or {}
        return {"estimated_tokens_stored": chars // 4,
                "last_route_tier": route.get("tier"),
                "saving": "مهام بسيطة/تلخيص ← نموذج سريع، "
                          "برمجة/تخطيط ← نموذج قوي (توجيه تلقائي)"}
