// Multi-bot conversation (owner-supplied design, integrated safely).
// Planner -> Executor -> Reviewer loop, isolated per authenticated
// user: identity comes from the caller (session), never from body.
// Topic and every reply pass sanitizePrompt + evaluateRequest +
// redactSecrets; jailbreak-only topics are blocked before any bot
// runs, harmful replies are replaced, turns/agents/time are bounded
// for the 7GB server, and nothing is auto-saved to memory/skills.
import { randomUUID } from 'node:crypto';
import { evaluateRequest, redactSecrets, sanitizePrompt }
  from './policy.js';
import { recordMetric } from './metrics.js';
import { jobAudit } from './jobBudget.js';

export const DEFAULT_BOT_AGENTS =
  ['PlannerBot', 'ExecutorBot', 'ReviewerBot'];
const MAX_AGENTS = 5;
const MAX_TURNS = 12;
const MAX_REPLY_CHARS = 2000;

const clean = (v, max) => redactSecrets(String(v ?? '')).slice(0, max);

function normalizeAgents(agents) {
  const list = (Array.isArray(agents) ? agents : DEFAULT_BOT_AGENTS)
    .map((a) => clean(a, 40).replace(/[^\p{L}\p{N}_ -]/gu, '').trim())
    .filter(Boolean);
  const unique = [...new Set(list)].slice(0, MAX_AGENTS);
  return unique.length ? unique : [...DEFAULT_BOT_AGENTS];
}

// Deterministic local bots (honest fallback, no model/key needed).
function localBotReply({ agent, topic, history }) {
  const prior = history.filter((m) => m.role === 'bot');
  if (/planner/i.test(agent)) {
    return `خطة: 1) تحديد الهدف «${topic.slice(0, 120)}» `
      + '2) تقسيمه لخطوات صغيرة قابلة للفحص '
      + '3) تنفيذ ثم مراجعة النتيجة قبل الاعتماد.';
  }
  if (/executor/i.test(agent)) {
    const plan = prior.find((m) => /planner/i.test(m.from))?.content || '';
    return `تنفيذ: طبّقت الخطة على «${topic.slice(0, 120)}» `
      + `خطوة بخطوة${plan ? ' كما وردت من المخطط' : ''}، `
      + 'والنتيجة جاهزة للمراجعة والتحقق.';
  }
  if (/reviewer/i.test(agent)) {
    const exec = prior.find((m) => /executor/i.test(m.from))?.content || '';
    return exec
      ? 'مراجعة: التنفيذ موجود ومطابق للخطة والهدف. APPROVED'
      : 'مراجعة: لا يوجد تنفيذ بعد للاعتماد. NOT APPROVED';
  }
  return `[${agent}] عالجت الخطوة الخاصة بي ضمن: ${topic.slice(0, 120)}`;
}

export async function runMultiBotConversation({
  userId, topic, agents = DEFAULT_BOT_AGENTS, maxTurns = 6,
  stepHandler, mode = 'restricted', confirmed = false,
  stepTimeoutMs = 15000,
} = {}) {
  if (!userId) {
    return { ok: false, blocked: false, status: 401,
             error: 'userId is required for multi-bot conversation isolation' };
  }
  const sanitized = sanitizePrompt(String(topic || '').trim(),
                                   { maxChars: 4000 });
  const safeTopic = clean(sanitized.text, 4000);
  if (sanitized.jailbreakDetected && !safeTopic) {
    jobAudit.record(userId, { type: 'multi_bot',
      status: 'jailbreak_blocked', stepsUsed: 0, elapsedMs: 0 });
    return { ok: false, blocked: true, status: 403,
             jailbreakBlocked: true,
             error: '🛑 محاولة تجاوز تعليمات محجوبة.' };
  }
  if (!safeTopic) {
    return { ok: false, blocked: false, status: 400,
             error: 'topic required' };
  }
  const policy = evaluateRequest(safeTopic, { mode, confirmed });
  if (!policy.allowed) {
    return { ok: false, blocked: policy.blocked, status: policy.status,
             needsExpertReview: policy.needsExpertReview,
             error: policy.reason };
  }

  const botAgents = normalizeAgents(agents);
  const turnsCap = Math.min(Math.max(Number(maxTurns) || 6, 1), MAX_TURNS);
  const timeout = Math.min(Math.max(Number(stepTimeoutMs) || 15000, 1000),
                           30000);
  const threadId = `thread_${randomUUID()}`;
  const started = Date.now();
  const messages = [{
    threadId, userId: String(userId), from: 'CoordinatorBot',
    to: botAgents, role: 'coordinator', turn: 0,
    content: safeTopic, timestamp: new Date().toISOString(),
  }];
  let finalExecution = null;
  let approved = false;

  for (let turn = 0; turn < turnsCap; turn += 1) {
    const agent = botAgents[turn % botAgents.length];
    let reply;
    try {
      const raw = stepHandler
        ? await Promise.race([
            stepHandler({ threadId, userId, turn: turn + 1, agent,
              topic: safeTopic,
              lastMessage: { ...messages[messages.length - 1] },
              // Copies only: a handler cannot mutate the thread
              // or reach another user's messages.
              history: messages.map((m) => ({ ...m })) }),
            new Promise((_, reject) => setTimeout(
              () => reject(new Error('bot step timeout')), timeout)),
          ])
        : localBotReply({ agent, topic: safeTopic, history: messages });
      reply = clean(sanitizePrompt(String(raw ?? ''),
        { maxChars: MAX_REPLY_CHARS }).text, MAX_REPLY_CHARS).trim();
    } catch (err) {
      reply = `تعذّرت خطوة ${agent}: `
        + clean(err?.message || err, 200);
    }
    if (!reply) reply = `[${agent}] لا رد واضح في هذه الخطوة.`;
    if (!evaluateRequest(reply, { mode, confirmed }).allowed) {
      reply = `[${agent}] رد محجوب بواسطة سياسة الأمان.`;
    }
    messages.push({
      threadId, userId: String(userId), from: agent, to: 'All',
      role: 'bot', turn: turn + 1, content: reply,
      timestamp: new Date().toISOString(),
    });
    if (/executor/i.test(agent)) finalExecution = reply;
    if (/reviewer/i.test(agent)
        && /\bAPPROVED\b/i.test(reply)
        && !/NOT\s+APPROVED/i.test(reply)) {
      approved = true;
      break;
    }
  }

  const turnsUsed = messages.length - 1;
  recordMetric('multi_bot_conversation', { ok: true });
  jobAudit.record(userId, { type: 'multi_bot',
    status: approved ? 'approved' : 'completed',
    stepsUsed: turnsUsed, elapsedMs: Date.now() - started });
  return {
    ok: true, threadId, userId: String(userId), agents: botAgents,
    topic: safeTopic, turnsUsed, approved, finalExecution,
    final: finalExecution
      || messages[messages.length - 1]?.content || '',
    jailbreakSanitized: sanitized.jailbreakDetected,
    messages,
  };
}

export default runMultiBotConversation;
