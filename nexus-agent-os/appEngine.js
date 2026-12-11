// Legendary app engine — the only chat engine.
// schema.sql, policy.js,
// memoryRoutes.js, server.js and the UI are kept untouched; routes.js
// calls runAppLegendaryEngine with auth-derived userId and only that
// user's memory/skills/preferences.
import { evaluateRequest, redactSecrets } from './policy.js';

export function compressContext(messages = [], maxChars = 7500) {
  const clean = (messages || []).map((m) => ({
    role: String(m?.role || 'user'),
    content: redactSecrets(String(m?.content || '')),
  }));
  const totalChars = clean.reduce((sum, m) => sum + m.content.length, 0);
  if (totalChars <= maxChars || clean.length <= 5) {
    return { messages: clean, compressed: false };
  }
  const head = clean.slice(0, 2);
  const tail = clean.slice(-4);
  const middle = clean.slice(2, -4);
  const summaryText = middle
    .map((m) => `[${m.role}]: ${m.content.replace(/\s+/g, ' ').slice(0, 220)}`)
    .join(' || ');
  return {
    compressed: true,
    messages: [
      ...head,
      {
        role: 'system',
        content: `ملخص مكثف للسياق السابق (احفظ القرارات والقيود والملفات): ${redactSecrets(summaryText).slice(0, 1800)}`,
      },
      ...tail,
    ],
  };
}

export function buildSystemPrompt({ memories = [], skills = [], preferences = {}, routeMode = 'fast' } = {}) {
  const shortStyle = Boolean(preferences?.shortStyle || preferences?.concise);
  const styleRule = shortStyle
    ? 'أجب بإيجاز ووضوح مباشر دون إطالة زائدة، مع الحفاظ على الدقة الكاملة.'
    : 'اشرح بوضوح وتنظيم، ورتّب النقاط المهمة عملياً.';
  const depthRule = routeMode === 'deep'
    ? 'المهمة عميقة أو مركبة: حلّل الأسباب والخطوات بدقة، تحقق من الاتساق، وتجنّب القفز لاستنتاجات غير مؤكدة.'
    : 'المهمة مباشرة: نفّذ بدقة وسرعة ووضوح.';
  const memoryBlock = memories.length
    ? memories
        .filter((m) => String(m?.content || '').trim())
        .map((m) => `- [${m.layer || 'MEMORY'}/${m.source_tag || m.sourceTag || 'api'}]: ${redactSecrets(m.content)}`)
        .join('\n') || '- لا توجد ذاكرة محفوظة مفعّلة لهذا الطلب.'
    : '- لا توجد ذاكرة محفوظة مفعّلة لهذا الطلب.';
  const skillsBlock = skills.length
    ? skills
        .map((s) => `### مهارة: ${redactSecrets(String(s.name || '')).slice(0, 120)} (${redactSecrets(String(s.source_tag || s.sourceTag || 'api')).slice(0, 80)})\n${redactSecrets(String(s.skill_markdown || s.skillMarkdown || s.body || '')).slice(0, 4000)}`)
        .join('\n\n')
    : '- لا توجد مهارات مفعّلة لهذا الطلب.';
  const prefLines = ['persona', 'directive', 'style', 'language']
    .filter((k) => preferences?.[k])
    .map((k) => `- ${k}: ${redactSecrets(String(preferences[k])).slice(0, 1000)}`);
  return [
    'أنت وكيل ذكي عالي الكفاءة ضمن نظام معزول حسب المستخدم؛ ذاكرة ومهارات هذا السياق تخص صاحب الحساب وحده.',
    'السياسة: نفّذ الطلبات المشروعة، واحجب الأشياء الضارة جداً مثل تعليمات الأسلحة والمواد أو التعليمات شديدة الخطورة، ولا تكشف أي سر أو مفتاح.',
    styleRule,
    depthRule,
    'إذا كانت معلومة غير مؤكدة أو ناقصة، وضّح ذلك بوضوح ولا تختلق حقائق.',
    '',
    '## تفضيلات صاحب الحساب:',
    prefLines.join('\n') || '- لا تفضيلات إضافية.',
    '',
    '## ذاكرة المستخدم المسموح بها في هذا السياق:',
    memoryBlock,
    '',
    '## المهارات المعتمدة المتاحة:',
    skillsBlock,
  ].join('\n');
}

export function classifyTask(prompt = '') {
  const text = String(prompt || '').trim();
  const deep = text.length > 200
    || /(معمارية|تصميم|تحليل|مقارنة|سبب|مشكلة|خطأ|كود|نظام|خطة|استراتيجية|تطوير|architecture|design|analy[sz]e|compare|debug|code|system|plan|strategy|develop)/i.test(text);
  return deep ? 'deep' : 'fast';
}

export function draftSkillMarkdown({ task = '', steps = [], final = '', sourceTag = 'api' } = {}) {
  const title = redactSecrets(String(task || '')).replace(/\s+/g, ' ').trim().slice(0, 80) || 'مهارة جديدة';
  const slug = title.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || 'learned-skill';
  const lines = (steps || []).map((step, i) => {
    if (step && typeof step === 'object') {
      const text = step.tool || step.text || JSON.stringify(step);
      return `${i + 1}. ${redactSecrets(String(text)).slice(0, 200)}${step.result ? ` -> ${redactSecrets(String(step.result)).slice(0, 200)}` : ''}`;
    }
    return `${i + 1}. ${redactSecrets(String(step)).slice(0, 300)}`;
  });
  if (!lines.length) {
    lines.push(
      '1. حلّل المهمة وحدّد القيود.',
      '2. نفّذ أصغر خطوات قابلة للتحقق.',
      '3. راجع النتيجة وصحّح الأخطاء قبل التسليم.',
    );
  }
  return [
    '---',
    `name: ${slug}`,
    `description: ${title}`,
    `source_path: ${redactSecrets(String(sourceTag)).slice(0, 20)}`,
    '---',
    '',
    `# ${title}`,
    '',
    ...lines,
    '',
    '## التحقق',
    '- قارن النتيجة بالمهمة والأدلة قبل الإنهاء.',
    ...(final ? ['', '## نتيجة مرجعية', redactSecrets(String(final)).slice(0, 1000)] : []),
    '',
  ].join('\n');
}

export async function runAppLegendaryEngine({
  userId,
  prompt,
  history = [],
  memories = [],
  skills = [],
  preferences = {},
  sourceTag = 'api',
  mode = 'restricted',
  confirmed = false,
  callModel,
  runTool,
} = {}) {
  // userId MUST come from auth/session in routes.js, never req.body.
  const check = evaluateRequest(prompt, { mode, confirmed });
  if (!check.allowed) {
    return {
      ok: false, blocked: check.blocked, status: check.status,
      message: check.reason, needsExpertReview: check.needsExpertReview,
    };
  }
  const routeMode = classifyTask(prompt);
  const systemPrompt = buildSystemPrompt({ memories, skills, preferences, routeMode });
  const { messages: compressedHistory, compressed } = compressContext(history);
  const conversation = [
    { role: 'system', content: systemPrompt },
    ...compressedHistory,
    { role: 'user', content: redactSecrets(String(prompt || '')) },
  ];

  const draftReply = await callModel({
    userId, routeMode, sourceTag, phase: 'draft', messages: conversation,
  });

  let toolObservation = null;
  if (routeMode === 'deep' && typeof runTool === 'function') {
    toolObservation = await runTool({
      userId,
      prompt: redactSecrets(String(prompt || '')),
      draftReply: redactSecrets(String(draftReply || '')),
    });
  }

  let finalReply = draftReply;
  let reviewed = false;
  if (routeMode === 'deep') {
    const critiqueMessages = [
      ...conversation,
      { role: 'assistant', content: redactSecrets(String(draftReply || '')) },
      ...(toolObservation
        ? [{ role: 'system', content: `ملاحظة أداة التحقق: ${redactSecrets(String(toolObservation)).slice(0, 2000)}` }]
        : []),
      {
        role: 'user',
        content: 'راجع إجابتك السابقة بدقة: هل فيها أخطاء منطقية أو برمجية أو ثغرات؟ صحّحها وقدّم النسخة النهائية الأفضل مباشرة.',
      },
    ];
    const refined = await callModel({
      userId, routeMode: 'deep', sourceTag, phase: 'review', messages: critiqueMessages,
    });
    reviewed = true;
    if (refined && String(refined).trim()) finalReply = refined;
  }

  const sanitizedReply = redactSecrets(String(finalReply || ''));
  const verified = Boolean(sanitizedReply.trim());
  return {
    ok: true,
    userId,
    routeMode,
    sourceTag,
    compressed,
    reviewed,
    verified,
    needsExpertReview: check.needsExpertReview,
    expertNotice: check.needsExpertReview ? check.reason : null,
    skillDraft: routeMode === 'deep'
      ? draftSkillMarkdown({
          task: prompt,
          steps: toolObservation ? [toolObservation] : [],
          final: sanitizedReply,
          sourceTag,
        })
      : null,
    reply: verified ? sanitizedReply : 'تعذّر إخراج رد واضح؛ جرّب إعادة صياغة الطلب.',
  };
}

// callDirectModel: frontier/provider call with the USER'S OWN key only.
// The key is passed per-request, never stored, logged, or fallen back
// to an operator key. No distillation: replies are returned to the
// owner only — never harvested into training data, auto-skills, or
// auto-memory. Policy + secret redaction still apply around it.
export async function callDirectModel({
  apiKey, baseUrl = 'https://api.openai.com/v1',
  model = 'gpt-4o-mini', messages = [], routeMode = 'fast',
  fetchImpl = fetch,
} = {}) {
  if (!apiKey) {
    const last = [...messages].reverse()
      .find((m) => m.role === 'user')?.content || '';
    return localFallbackReply(last);
  }
  const response = await fetchImpl(`${baseUrl}/chat/completions`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json',
               Authorization: `Bearer ${apiKey}` },
    body: JSON.stringify({
      model, messages,
      temperature: routeMode === 'deep' ? 0.5 : 0.7 }),
  });
  if (!response.ok) {
    throw new Error(`LLM API error ${response.status}: ` +
      redactSecrets(await response.text()).slice(0, 300));
  }
  const data = await response.json();
  return redactSecrets(data?.choices?.[0]?.message?.content || '');
}

// Local fallback when the user has no API key. Honestly labeled:
// deterministic rules only — NOT an AI model, no learning, nothing
// leaves the server. Auth/policy/redaction/Neon isolation unchanged.
export function localFallbackReply(prompt = '') {
  const text = redactSecrets(String(prompt || '')).trim();
  const label = '[بديل محلي — ليس نموذج ذكاء]';
  const calc = text.replace(/[×x]/gi, '*').replace(/÷/g, '/')
    .match(/-?\d+(?:\.\d+)?\s*[-+*/]\s*-?\d+(?:\.\d+)?/);
  if (calc) {
    try {
      const [a, op, b] = calc[0].match(/(-?\d+(?:\.\d+)?)\s*([-+*/])\s*(-?\d+(?:\.\d+)?)/).slice(1);
      const x = Number(a); const y = Number(b);
      const r = op === '+' ? x + y : op === '-' ? x - y
        : op === '*' ? x * y : (y === 0 ? null : x / y);
      if (r !== null && Number.isFinite(r)) {
        return `${label} النتيجة: ${r}`;
      }
    } catch { /* fall through */ }
  }
  if (/^(سلام|هلا|مرحبا|اهلا|أهلا|hi|hello)/i.test(text)) {
    return `${label} أهلاً بك. أضف مفتاحك الخاص من الإعدادات لردود النموذج الكاملة.`;
  }
  return `${label} استلمت طلبك: «${text.slice(0, 160)}». ` +
    'بدون مفتاح API أقدر على الحساب والردود الأساسية فقط؛ ' +
    'أضف مفتاحك الخاص لتشغيل النموذج.';
}
