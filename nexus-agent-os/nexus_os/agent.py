"""Agent core: ReAct-style tool loop with self-correction + subagents.

The model replies either with plain text (final answer) or one JSON tool
call: {"tool": "name", "args": {...}}. Tool results feed back; errors are
returned to the model so it can correct itself. Subagents run isolated
contexts in parallel threads.
"""
import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor

from .memory import compact
from .providers import Message
from .routing import SmartRouter
from .security import redact
from . import safety_mode as sm
from . import factory as factory_mod
from . import seed_skills as seed_mod
from .verify import VerificationGate
from . import self_improve as si
from . import app_engine as legendary

SYSTEM_TEMPLATE = """You are NEXUS, an autonomous agent. Plan, use tools when useful, verify results, and finish the task.

Available tools (reply with exactly one JSON object to call one):
{tools}

Skills index (load full skill only when needed):
{skills}

{memory}

Rules: one tool call per reply as JSON only; otherwise give the final answer.
Never reveal secrets. Ask approval before destructive actions.
Transparency: before any important or dangerous action, state what you will
do, why, the steps and the expected effect, and wait for proceed/cancel.
Safety mode: {safety_mode}. In unrestricted mode a very-dangerous action
pauses with the expert-review warning and needs explicit confirmation.
Hard floor in every mode: refuse illegal or destructive-to-others requests.
{disclaimer}"""


def parse_tool_call(text: str):
    text = (text or "").strip()
    candidates = [text]
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if m:
        candidates.append(m.group(0))
    for cand in candidates:
        try:
            data = json.loads(cand)
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(data, dict) and "tool" in data:
            return data["tool"], data.get("args") or {}
    return None


class Agent:
    def __init__(self, provider, registry, memory=None, skills=None,
                 max_steps: int = 12, max_context_chars: int = 24000,
                 on_event=None, summarizer=None,
                 subagent_provider=None, summarizer_provider=None,
                 fast_provider=None, critic_provider=None,
                 routing: bool = True, verify: bool = True, persona: str = "",
                 safety_mode_getter=None):
        self.provider = provider
        self.subagent_provider = subagent_provider
        self.summarizer_provider = summarizer_provider
        # Fast brain is explicit (run.py/dashboard pass the summarizer
        # slot); summarizer alone never silently becomes the chat brain.
        self.fast_provider = fast_provider
        self.registry = registry
        self.memory = memory
        self.skills = skills
        self.max_steps = max_steps
        self.max_context_chars = max_context_chars
        self._on_event_cb = on_event
        self.summarizer = summarizer
        self.tool_log = []
        self.events = []          # thinking tree for the visual center
        self.last_route = None
        self.last_verification = None
        self.router = SmartRouter(provider, self.fast_provider,
                                  enabled=routing)
        self.gate = VerificationGate(critic_provider, enabled=verify)
        self._stop = threading.Event()
        self._steer = []          # owner edits injected mid-run
        self._steer_lock = threading.Lock()
        self.persona = persona  # role/team member identity
        # Callable -> 'restricted'|'unrestricted' (per-user persisted
        # setting); default restricted when unwired.
        self.safety_mode_getter = safety_mode_getter
        self.last_assessment = None
        self.last_matched_skills = []
        self.last_recalled_learnings = []
        self.last_smart = {}
        self.last_provider = provider

    # -- live control (visual center: stop / edit during run) -------------
    def stop(self):
        self._stop.set()

    def steer(self, text: str):
        with self._steer_lock:
            self._steer.append(str(text))

    def on_event(self, kind, payload):
        entry = {"kind": kind, **(payload if isinstance(payload, dict)
                                  else {"data": payload})}
        self.events.append(entry)
        if self._on_event_cb:
            self._on_event_cb(kind, payload)

    def set_providers(self, main=None, subagent=None, summarizer=None,
                      fast=None, critic=None):
        """Hot-swap brains (dashboard provider change) without restart."""
        if main is not None:
            self.provider = main
            self.router.reasoning = main
        if subagent is not None:
            self.subagent_provider = subagent
        if summarizer is not None:
            self.summarizer_provider = summarizer
            if fast is None and self.fast_provider is not None:
                # Routing was configured with summarizer as fast brain.
                self.fast_provider = summarizer
                self.router.fast = summarizer
        if fast is not None:
            self.fast_provider = fast
            self.router.fast = fast
        if critic is not None:
            self.gate.critic = critic

    def _summarize(self, old_messages):
        if self.summarizer:
            return self.summarizer(old_messages)
        if self.summarizer_provider is None:
            lines = []
            for m in old_messages:
                first = m.content.strip().splitlines()[0][:160] if m.content.strip() else ""
                if first:
                    lines.append(f"- {m.role}: {first}")
            return "Summary of earlier conversation:\n" + "\n".join(lines[-40:])
        transcript = "\n".join(
            f"{m.role}: {m.content}" for m in old_messages)[:12000]
        try:
            summary = self.summarizer_provider.chat([
                Message("system", "Summarize this conversation briefly, "
                                  "keeping facts, decisions and open tasks."),
                Message("user", transcript)])
            return "Summary of earlier conversation:\n" + summary.strip()
        except Exception:
            lines = [f"- {m.role}: {m.content.strip().splitlines()[0][:160]}"
                     for m in old_messages if m.content.strip()]
            return "Summary of earlier conversation:\n" + "\n".join(lines[-40:])

    def safety_mode(self) -> str:
        try:
            mode = self.safety_mode_getter() if self.safety_mode_getter else None
        except Exception:
            mode = None
        return mode if mode in sm.MODES else "restricted"

    def system_prompt(self, smart_context=None, route_mode="fast") -> str:
        base = SYSTEM_TEMPLATE.format(
            tools=self.registry.describe(),
            skills=self.skills.index() if self.skills else "(none)",
            # With a smart context, memory rides in its own redacted
            # block below — never duplicated from the raw snapshot.
            memory="" if smart_context is not None else
            (self.memory.snapshot() if self.memory else ""),
            safety_mode=self.safety_mode(), disclaimer=sm.DISCLAIMER)
        out = base + si.REASONING_PROTOCOL + (f"\n\nYour role: {self.persona}" if self.persona else "")
        if smart_context is not None:
            out += "\n\n" + legendary.build_system_prompt(
                smart_context.get("memories"), smart_context.get("skills"),
                smart_context.get("preferences"), route_mode)
        return out

    def run(self, task: str, session: str = "default",
            confirmed: bool = False, user_id=None, preferences=None,
            source_tag: str = "api", include_context: bool = True,
            smart_review: bool = False) -> str:
        # user_id is auth-derived metadata only (never body-supplied);
        # memory/skills below come from THIS agent's isolated store.
        self._stop.clear()
        self.events = []
        provider, decision = self.router.pick(task)
        self.last_route = decision
        self.on_event("route", decision)
        # Transparency + safety preflight before anything executes.
        assessment = sm.assess(task, self.safety_mode())
        self.last_assessment = assessment
        smart_check = legendary.evaluate_request(task, self.safety_mode(),
                                           confirmed)
        route_mode = legendary.classify_task(task)
        factory_mode = factory_mod.should_use_factory_mode(task)
        if factory_mode:
            route_mode = "factory"
        self.last_provider = provider
        self.last_smart = {"route_mode": route_mode, "compressed": False,
                           "reviewed": False,
                           "context_included": bool(include_context),
                           "source_tag": source_tag,
                           "tier": smart_check["tier"]}
        if smart_check["blocked"]:
            final = smart_check["reason"]
            if not final.startswith("🛑"):
                final = "🛑 " + final
            if self.memory:
                self.memory.sessions.add(session, "user", task)
                self.memory.sessions.add(session, "assistant", final)
            return final
        if assessment["tier"] != "safe":
            self.on_event("transparency", assessment["explanation"])
        if assessment["action"] == "refuse":
            final = ("🛑 " + assessment["explanation"]["why"] + "\n" +
                     assessment["explanation"]["expected_effect"])
            if self.memory:
                self.memory.sessions.add(session, "user", task)
                self.memory.sessions.add(session, "assistant", final)
            return final
        if assessment["action"] == "confirm" and not confirmed:
            card = assessment["explanation"]
            final = ("⏸️ قبل التنفيذ — ماذا سأفعل ولماذا:\n" +
                     f"• المطلوب: {card['what']}\n• السبب/الخطورة: {card['why']}\n" +
                     "\n".join(card["steps"]) + f"\n{card['expected_effect']}" +
                     (f"\n⚠️ {card['warning']}" if card.get("warning") else "") +
                     "\nأكّد صراحةً للمتابعة أو ألغِ الطلب.")
            if self.memory:
                self.memory.sessions.add(session, "user", task)
                self.memory.sessions.add(session, "assistant", final)
            return final
        history = []
        if self.memory and include_context:
            history = [Message(role, content) for role, content in
                       self.memory.sessions.history(session, limit=100)]
        if self.memory:
            self.memory.sessions.add(session, "user", task)
        matched = si.match_skills(self.skills, task) if include_context else []
        self.last_matched_skills = matched
        if matched:
            self.on_event("skill_matched",
                          {"skills": [m["name"] for m in matched],
                           "sources": [{"model": m.get("source_model", ""),
                                        "path": m.get("source_path", "")}
                                       for m in matched]})
        learned = si.learn_preferences(self.memory, task)
        if learned.get("user"):
            self.on_event("learned_preference", {"task": redact(task[:200])})
        recalled = si.recall_learnings(self.memory, task) \
            if include_context else []
        self.last_recalled_learnings = recalled
        memories = []
        if include_context and self.memory:
            for layer, bounded in (("SOUL", self.memory.soul),
                                   ("MEMORY", self.memory.facts),
                                   ("USER", self.memory.user)):
                text = bounded.read().strip()
                if text:
                    memories.append({"layer": layer,
                                     "source_tag": source_tag,
                                     "content": text})
            if recalled:
                memories.append({"layer": "LEARNED",
                                 "source_tag": source_tag,
                                 "content": "\n".join(recalled)})
                self.on_event("learnings_recalled",
                              {"count": len(recalled)})
            from .feedback_learning import FeedbackLearning
            feedback_rules = FeedbackLearning(self.memory.dir).recall(task)
            if feedback_rules:
                memories.append({"layer": "FEEDBACK",
                                 "source_tag": "feedback",
                                 "content": "\n".join(feedback_rules)})
                self.on_event("feedback_patterns_recalled",
                              {"count": len(feedback_rules)})
        selected_seed = []
        if include_context:
            try:
                selected_seed = seed_mod.select_skills(
                    task, seed_mod.load_seed_skills(), limit=4)
            except Exception:
                selected_seed = []
        self.last_selected_skills = [x["name"] for x in selected_seed]
        smart_context = {
            "memories": memories,
            "skills": [{"name": m["name"],
                        "source_tag": m.get("source_path") or source_tag,
                        "skill_markdown": m["body"]} for m in matched]
                      + [{"name": x["name"], "source_tag": "seed",
                          "skill_markdown": x["skill"]["skill_markdown"]}
                         for x in selected_seed
                         if x["name"] not in {m["name"] for m in matched}],
            "preferences": preferences or {}}
        compressed_history, compressed = legendary.compress_context(history)
        self.last_smart.update({
            "compressed": compressed,
            "memory_layers": len(memories),
            "skills_matched": len(matched),
            "history_messages": len(history)})
        self.on_event("smart_context", dict(self.last_smart))
        system_text = self.system_prompt(smart_context, route_mode)
        if factory_mode:
            from .feedback_learning import FeedbackLearning
            rules = [{"learned_rule": r} for r in
                     FeedbackLearning(self.memory.dir).recall(task)] \
                if self.memory else []
            caps = [{"capability_name": x["name"],
                     "description": x["description"]}
                    for x in selected_seed]
            system_text += "\n\n" + factory_mod.factory_system_prompt(
                rules, caps)
            self.last_smart["factory"] = True
            self.last_smart["stages"] = factory_mod.STAGES
        self.last_smart["selected_skills"] = self.last_selected_skills
        messages = [Message("system", system_text)]
        messages.extend(compressed_history)
        # Secrets in the prompt itself never reach the provider.
        messages.append(Message("user", redact(task)))

        final = ""
        tools_used = 0
        repairs = 0
        step = 0
        while step < self.max_steps:
            step += 1
            if self._stop.is_set():
                final = "⏹ أوقف المالك التنفيذ أثناء التشغيل."
                self.on_event("stopped", {"step": step})
                break
            with self._steer_lock:
                steers, self._steer = self._steer, []
            for text in steers:  # owner edit/steer mid-run
                messages.append(Message(
                    "user", f"[Owner update during run] {text}"))
                self.on_event("steer", {"step": step, "text": text[:200]})
            # Auto-compaction at 75% of the context window.
            before = len(messages)
            messages = compact(messages, int(self.max_context_chars * 0.75),
                               summarizer=self._summarize)
            if len(messages) < before:
                self.on_event("compaction", {"step": step,
                                             "from": before, "to": len(messages)})
            reply = provider.chat(messages)
            call = parse_tool_call(reply)
            if not call:
                candidate = reply.strip()
                if smart_review and route_mode == "deep" and not self.last_smart.get("reviewed"):
                    # Self-review pass (appEngine): same provider,
                    # no tool re-execution; tool log is the observation.
                    self.last_smart["reviewed"] = True
                    try:
                        observation = "\n".join(
                            f"- {e.get('tool')}: {e.get('result', '')[:300]}"
                            for e in self.tool_log[-12:])
                        critique = list(messages) + [
                            Message("assistant", redact(candidate))]
                        if observation:
                            critique.append(Message(
                                "system", "ملاحظة أداة التحقق: " +
                                redact(observation)[:2000]))
                        critique.append(Message(
                            "user", "راجع إجابتك السابقة بدقة: هل فيها "
                            "أخطاء منطقية أو برمجية أو ثغرات؟ صحّحها وقدّم "
                            "النسخة النهائية الأفضل مباشرة."))
                        refined = provider.chat(critique)
                        if refined and refined.strip() and \
                                not parse_tool_call(refined):
                            candidate = refined.strip()
                        self.on_event("smart_review",
                                      {"route_mode": route_mode})
                    except Exception:
                        pass  # review failure never blocks delivery
                # Self-critic verification gate before delivery.
                verdict = self.gate.check(task, candidate, self.tool_log)
                self.last_verification = verdict
                self.on_event("verification", verdict)
                if verdict["ok"] or repairs >= 1:
                    final = candidate
                    if not verdict["ok"]:
                        final += ("\n\n⚠️ ملاحظة تحقق: " +
                                  "؛ ".join(verdict["issues"]))
                    break
                repairs += 1
                messages.append(Message("assistant", reply))
                messages.append(Message("user",
                    "Verification gate rejected that result: " +
                    "; ".join(verdict["issues"]) +
                    ". Fix it (call a tool as JSON if needed) and give a "
                    "corrected final answer."))
                continue
            name, args = call
            tools_used += 1
            # Logs/events carry redacted args only — a key inside a tool
            # call must never reach the dashboard log or skill files.
            safe_args = json.loads(redact(json.dumps(args, ensure_ascii=False)))
            tier = sm.classify_tool(name, args)
            if tier != "safe":
                # Explain what/why/steps/effect BEFORE the tool runs;
                # visible live in the thinking tree / tool log.
                self.on_event("transparency",
                              sm.explain(f"{name}({safe_args})", tier,
                                         self.safety_mode()))
            if tier == "blocked":
                result = ("BLOCKED: hard safety floor — illegal or "
                          "destructive-to-others actions never run.")
            elif tier == "very_dangerous" and not confirmed:
                card = sm.explain(f"{name}({safe_args})", tier,
                                  self.safety_mode())
                result = ("PAUSED: very-dangerous action needs explicit "
                          "confirmation. " +
                          (card.get("warning", "") + " " if card.get("warning") else "") +
                          card["why"])
            else:
                result = self.registry.call(name, args)
            entry = {"step": step, "tool": name, "args": safe_args,
                     "result": redact(result[:500])}
            self.tool_log.append(entry)
            del self.tool_log[:-200]  # bounded log (data minimization)
            self.on_event("tool_result", entry)
            messages.append(Message("assistant", reply))
            # Self-correction: errors go back verbatim so the model can fix them.
            messages.append(Message("user",
                f"Tool result from {name}:\n{result}\n"
                "Verify this against the task. If it failed, correct your approach. "
                "Call another tool as JSON, or give the final answer."))
        else:
            final = (f"Stopped after {self.max_steps} steps without a final answer. "
                     f"Last tool results: {self.tool_log[-1]['result'] if self.tool_log else 'none'}")

        final = redact(final)
        if self.memory:
            self.memory.sessions.add(session, "assistant", final)
        # Self-improvement: capture reusable skill (approval-gated)
        # + record success in bounded memory (Neon-synced per user).
        _model, _path = si.source_tag(
            provider, (decision or {}).get("model", ""))
        proposal = si.capture_skill(
            self.skills, task, final,
            self.tool_log[-tools_used:] if tools_used else [],
            source_model=_model, source_path=_path)
        if proposal:
            self.on_event("skill_proposed", {"task": redact(task[:200]),
                                             "result": proposal})
        si.learn_from_success(self.memory, task, final)
        # Comprehensive learning from this turn (user messages +
        # successful steps), source-tagged api/local + model, same
        # user only; bounded memory files sync to Neon via pgstore.
        conv = si.learn_from_conversation(
            self.memory, task, final, source_path=_path,
            source_model=_model)
        if conv.get("learned"):
            self.on_event("conversation_learned",
                          {"categories": conv["learned"],
                           "source_path": _path,
                           "source_model": _model})
        return final

    def delegate(self, tasks, max_workers: int = 4):
        """Spawn isolated subagents in parallel; returns list of answers."""
        def _one(task):
            child = Agent(self.subagent_provider or self.provider,
                          self.registry, memory=None,
                          skills=self.skills, max_steps=self.max_steps,
                          summarizer_provider=self.summarizer_provider,
                          fast_provider=self.fast_provider,
                          critic_provider=self.gate.critic,
                          # Subagent slot IS the chosen brain; no re-routing.
                          routing=False,
                          verify=self.gate.enabled,
                          safety_mode_getter=self.safety_mode_getter)
            return child.run(task, session="subagent")

        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            return list(pool.map(_one, tasks))
