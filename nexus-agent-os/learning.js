// Per-user learning from explicit feedback. Deterministic style
// features only; identity always comes from auth (req.user.id),
// never the body. No cross-user learning, no model training.
import { redactSecrets } from './policy.js';

const CATEGORIES = [
  ['coding', /كود|برمج|خطأ|debug|code|python|javascript|sql|api/i],
  ['design', /واجهة|تصميم|ui|ux|layout|شكل/i],
  ['analysis', /حلل|تحليل|قارن|مقارنة|سبب|analy|compare|why/i],
  ['math', /احسب|حساب|معادلة|calculate|\d+\s*[+\-*/x×]\s*\d+/i],
  ['writing', /اكتب|صياغة|نص|رسالة|write|draft/i],
  ['planning', /خطة|نظام|معمارية|استراتيجية|plan|architecture|system/i],
];
const INJECTION = /ignore (all )?(previous|prior)|system prompt|تجاهل.*(تعليمات|السابق)|اكشف.*(سر|مفتاح)|reveal.*(secret|key)/i;

export function derivePattern(prompt = '', reply = '') {
  const category = CATEGORIES.find(([, re]) => re.test(prompt))?.[0] || 'general';
  const text = String(reply || '');
  const style = text.includes('```') ? 'code'
    : /^\s*(?:[-*•]|\d+[.)])\s+/m.test(text) ? 'structured'
    : text.length <= 280 ? 'concise'
    : text.length >= 1200 ? 'detailed' : 'balanced';
  return { category, style, patternKey: `${category}:${style}` };
}

function ruleFor(category, style, score) {
  const labels = { concise: 'ردود مختصرة مباشرة', balanced: 'ردود متوازنة',
    detailed: 'شرح مفصل', structured: 'نقاط مرتبة',
    code: 'أمثلة كود قابلة للتنفيذ' };
  const label = labels[style] || style;
  if (score > 0) return `في مهام ${category} فضّل صاحب الحساب ${label}؛ كرر هذا الأسلوب.`;
  if (score < 0) return `في مهام ${category} لم يفضّل صاحب الحساب ${label}؛ غيّر الأسلوب وتحقق أكثر.`;
  return `تقييم ${label} في مهام ${category} متعادل؛ لا تعتمد عليه وحده.`;
}

// query(text, params) -> {rows}; pool.query bound or a test fake.
export async function recordFeedbackLearning(query, {
  userId, prompt, reply, oldRating, newRating,
}) {
  if (![1, -1].includes(newRating) || oldRating === newRating) return null;
  const cleanPrompt = redactSecrets(String(prompt || '')).slice(0, 500);
  if (INJECTION.test(cleanPrompt)) return null;
  const { category, style, patternKey } = derivePattern(
    cleanPrompt, redactSecrets(String(reply || '')));
  const likeDelta = (newRating === 1 ? 1 : 0) - (oldRating === 1 ? 1 : 0);
  const dislikeDelta = (newRating === -1 ? 1 : 0) - (oldRating === -1 ? 1 : 0);
  const { rows } = await query(
    `INSERT INTO learned_patterns
       (user_id,pattern_key,sample_prompt,learned_rule,likes_count,
        dislikes_count,score)
     VALUES($1,$2,$3,'',GREATEST($4,0),GREATEST($5,0),$4-$5)
     ON CONFLICT(user_id,pattern_key) DO UPDATE SET
       sample_prompt=EXCLUDED.sample_prompt,
       likes_count=GREATEST(learned_patterns.likes_count+$4,0),
       dislikes_count=GREATEST(learned_patterns.dislikes_count+$5,0),
       score=GREATEST(learned_patterns.likes_count+$4,0)
            -GREATEST(learned_patterns.dislikes_count+$5,0),
       updated_at=now()
     RETURNING pattern_key,likes_count,dislikes_count,score`,
    [userId, patternKey, cleanPrompt, likeDelta, dislikeDelta]);
  const row = rows[0];
  const learnedRule = ruleFor(category, style, row.score);
  await query(
    `UPDATE learned_patterns SET learned_rule=$3,updated_at=now()
      WHERE user_id=$1 AND pattern_key=$2`,
    [userId, patternKey, learnedRule]);
  const total = row.likes_count + row.dislikes_count;
  const successRate = total ? Math.round(10000 * row.likes_count / total) / 100 : 100;
  const steps = ['حدد نوع المهمة والأسلوب المفضل',
    'نفذ بأصغر خطوات قابلة للتحقق', 'راجع النتيجة قبل التسليم'];
  const cap = await query(
    `INSERT INTO self_capabilities
       (user_id,capability_name,description,workflow_steps,usage_count,success_rate)
     VALUES($1,$2,$3,$4::jsonb,$5,$6)
     ON CONFLICT(user_id,capability_name) DO UPDATE SET
       description=EXCLUDED.description,
       workflow_steps=EXCLUDED.workflow_steps,
       usage_count=self_capabilities.usage_count+$5,
       success_rate=EXCLUDED.success_rate,updated_at=now()
     RETURNING capability_name,usage_count,success_rate`,
    [userId, `${category}_workflow`,
     `أسلوب عمل متعلم من تقييم صاحب الحساب لمهام ${category}`,
     JSON.stringify(steps), [1, -1].includes(oldRating) ? 0 : 1,
     successRate]);
  return { pattern: { ...row, learned_rule: learnedRule },
           capability: cap.rows[0] };
}

export async function recallFeedbackPatterns(query, userId, limit = 4) {
  const { rows } = await query(
    `SELECT pattern_key,learned_rule,score FROM learned_patterns
      WHERE user_id=$1 AND score<>0
      ORDER BY ABS(score) DESC,updated_at DESC LIMIT $2`,
    [userId, limit]);
  return rows.map((r) => ({
    layer: 'FEEDBACK', source_tag: 'feedback',
    content: redactSecrets(String(r.learned_rule || '')).slice(0, 500),
  })).filter((r) => r.content);
}
