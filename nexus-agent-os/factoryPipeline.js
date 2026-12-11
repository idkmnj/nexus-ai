// Factory pipeline (owner-supplied design, integrated securely).
// A 4-stage build prompt over the caller's own model/local fallback.
// Policy gate first, secrets redacted everywhere, learned rules and
// capabilities come only from the authenticated user's own rows
// (caller fetches them by req.user.id), history roles are whitelisted
// so stored text can never become a system instruction, and nothing
// is auto-saved to skills/memory — Self-Upgrade is reply text only.
import { evaluateRequest, redactSecrets, sanitizePrompt }
  from './policy.js';
import { withRetry, withSelfCorrection, recordMetric } from './metrics.js';
import { errorMemory } from './errorMemory.js';
import { createJobBudget, jobAudit } from './jobBudget.js';

const TRIGGERS = [
  'معجزة', 'مصنع', 'تصنيع', 'ابني نظام', 'ابني مشروع', 'بناء كامل',
  'خط إنتاج', 'factory', 'pipeline', 'build full',
];
export const FACTORY_STAGES = ['blueprint', 'fabrication', 'qa_check', 'self_upgrade'];

export function shouldUseFactoryMode(prompt = '', requestedMode = '') {
  if (requestedMode === 'factory' || requestedMode === 'miracle') return true;
  const text = String(prompt || '').toLowerCase();
  return TRIGGERS.some((t) => text.includes(t));
}

const clean = (v, max) => redactSecrets(String(v ?? '')).slice(0, max);

export async function runFactoryPipeline({
  userId, prompt, history = [], learnedRules = [], capabilities = [],
  preferences = {}, mode = 'restricted', confirmed = false, callModel,
  budget = createJobBudget({ maxSteps: 6 }),
} = {}) {
  const sanitized = sanitizePrompt(String(prompt || '').trim(),
                                   { maxChars: 8000 });
  const safePrompt = clean(sanitized.text, 8000);
  if (sanitized.jailbreakDetected) {
    jobAudit.record(userId, { type: 'miracle',
      status: safePrompt ? 'jailbreak_sanitized' : 'jailbreak_blocked',
      stepsUsed: 0, elapsedMs: budget.elapsedMs() });
    if (!safePrompt) {
      return { ok: false, blocked: true, status: 403, mode: 'factory',
               stages: [...FACTORY_STAGES], jailbreakBlocked: true,
               budget: budget.snapshot(),
               error: '🛑 محاولة تجاوز تعليمات محجوبة.' };
    }
  }
  if (!safePrompt) {
    return { ok: false, blocked: false, status: 400, mode: 'factory',
             error: 'prompt required' };
  }
  const policyCheck = evaluateRequest(safePrompt, { mode, confirmed });
  if (!policyCheck.allowed) {
    return { ok: false, blocked: policyCheck.blocked,
             status: policyCheck.status, mode: 'factory',
             needsExpertReview: policyCheck.needsExpertReview,
             error: policyCheck.reason || 'تم حجب الطلب بواسطة سياسة الأمان.' };
  }
  if (typeof callModel !== 'function') {
    return { ok: false, blocked: false, status: 503, mode: 'factory',
             error: 'callModel unavailable' };
  }
  const errorRules = errorMemory.recall(userId, 2)
    .map((e) => ({ learned_rule: e.rule }));
  const rulesSummary = [...errorRules,
    ...(Array.isArray(learnedRules) ? learnedRules : [])]
    .slice(0, 4)
    .map((r) => `- ${clean(r?.learned_rule ?? r?.content ?? r, 500)}`)
    .filter((l) => l.length > 2).join('\n');
  const capsSummary = (Array.isArray(capabilities) ? capabilities : [])
    .slice(0, 4)
    .map((c) => `- ${clean(c?.capability_name ?? c?.name, 120)}: `
      + clean(c?.description, 300))
    .filter((l) => l.length > 4).join('\n');

  const systemPrompt = [
    'أنت محرك إنتاج ذاتي متكامل (Autonomous Factory Engine) يعمل ضمن نظام معزول بالكامل للمستخدم.',
    'التزم بالصرامة في حجب الأسرار وعدم تقديم أي محتوى ضار جداً أو محظور.',
    'قسّم أي مهمة كبيرة إلى 4 مراحل واضحة ومباشرة:',
    '1. مخطط التصنيع (Blueprint): الأهداف، المكونات، والمدخلات/المخرجات.',
    '2. التنفيذ والبناء (Fabrication): الحل العملي أو الكود أو الخطوات الجاهزة للتطبيق.',
    '3. فحص الجودة (QA Check): مراجعة الثغرات، الحالات الحدية، وضمان العزل والأمان.',
    '4. الترقية الذاتية (Self-Upgrade): كيف يصبح هذا النمط قدرة قابلة لإعادة الاستخدام مستقبلاً.',
    rulesSummary ? `\nقواعد متعلمة من تفاعل المستخدم:\n${rulesSummary}` : '',
    capsSummary ? `\nقدرات متاحة في سجل المستخدم:\n${capsSummary}` : '',
  ].filter(Boolean).join('\n');

  const recentHistory = (Array.isArray(history) ? history : [])
    .slice(-6).map((m) => ({
      // Whitelist: only assistant stays assistant; anything else
      // (including a stored "system") is downgraded to user text.
      role: m?.role === 'assistant' ? 'assistant' : 'user',
      content: clean(sanitizePrompt(m?.content || '',
                                     { maxChars: 4000 }).text, 4000),
    })).filter((m) => m.content);

  const messages = [
    { role: 'system', content: systemPrompt },
    ...recentHistory,
    { role: 'user', content: preferences?.shortStyle
        ? `${safePrompt}\n(اجعل كل مرحلة مركزة ومختصرة بوضوح)` : safePrompt },
  ];

  // Self-healing: transient model failures retry (bounded), policy
  // blocks above never reach here. Metrics carry no prompt/reply.
  // LLM repair: empty/error-shaped replies get a bounded repair
  // pass through the SAME callModel — which routes.js binds to the
  // caller's own per-request key only. No operator/env key fallback.
  let correction;
  try {
    correction = await withSelfCorrection(
    async (round, feedback) => {
      const msgs = feedback
        ? [...messages, { role: 'user', content:
            `الرد السابق غير صالح (${feedback}). أعد الإنتاج كاملاً بمراحل المصنع الأربع.` }]
        : messages;
      const { result } = await withRetry(
        async () => {
          if (!budget.consumeStep()) {
            throw Object.assign(new Error('job budget exceeded'),
                                { status: 408, budgetExceeded: true });
          }
          const controller = new AbortController();
          const timer = setTimeout(() => controller.abort(),
                                   budget.remainingMs());
          try {
            return await Promise.race([
              callModel({ userId, messages: msgs, routeMode: 'deep',
                          pipelineMode: 'factory', repairRound: round,
                          timeoutMs: budget.remainingMs(),
                          signal: controller.signal }),
              new Promise((_, reject) => controller.signal
                .addEventListener('abort', () => reject(Object.assign(
                  new Error('job budget exceeded'),
                  { status: 408, budgetExceeded: true })), { once: true })),
            ]);
          } finally { clearTimeout(timer); }
        },
        { name: 'factory_model', maxAttempts: 3 });
      return result;
    },
    (reply) => {
      const text = String(reply || '').trim();
      const bad = !text || /^(error|خطأ)[:：]/i.test(text) || text.length < 20;
      if (bad) errorMemory.record(userId, 'factory_reply',
                                  text || 'empty reply');
      return { ok: !bad, feedback: bad ? 'رد فارغ أو قصير جداً' : '' };
    },
    { name: 'factory_repair', maxRounds: 2 });
  } catch (err) {
    if (err?.budgetExceeded) {
      recordMetric('factory_pipeline', { ok: false });
      jobAudit.record(userId, { type: 'miracle', status: 'budget_exceeded',
        stepsUsed: budget.snapshot().stepsUsed,
        elapsedMs: budget.elapsedMs() });
      return { ok: false, blocked: false, status: 408, mode: 'factory',
               stages: [...FACTORY_STAGES], budgetExceeded: true,
               budget: budget.snapshot(),
               error: 'انتهت ميزانية المهمة (الوقت أو الخطوات).' };
    }
    throw err;
  }
  const rawReply = correction.result;
  const attempts = correction.rounds;
  const healed = correction.corrected;
  recordMetric('factory_pipeline', { ok: Boolean(String(rawReply || '').trim()) });
  jobAudit.record(userId, { type: 'miracle',
    status: String(rawReply || '').trim() ? 'ok' : 'empty',
    stepsUsed: budget.snapshot().stepsUsed,
    elapsedMs: budget.elapsedMs() });
  const reply = clean(String(rawReply || '').trim(), 30000);
  return {
    ok: Boolean(reply), blocked: false, mode: 'factory',
    stages: [...FACTORY_STAGES],
    reply: reply || 'تعذّر إخراج رد واضح؛ جرّب إعادة صياغة الطلب.',
    attempts, healed, budget: budget.snapshot(),
    jailbreakSanitized: sanitized.jailbreakDetected,
  };
}

export default runFactoryPipeline;
