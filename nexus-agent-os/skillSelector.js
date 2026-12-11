// Skill selector: pick the approved skills most relevant to a
// prompt by deterministic keyword overlap (Arabic + English,
// diacritic-insensitive). No model call, no cross-user data — the
// caller passes only the authenticated user's approved skills.
import { redactSecrets } from './policy.js';

const STOP = new Set(('the a an and or to of in for with on is are be '
  + 'في من إلى على أن إن ما لا هو هي كان هذا هذه ذلك مع عند بعد قبل أو ثم '
  + 'ابغي اريد أريد سوي اعمل اجعل خلي please make do').split(/\s+/));

export function normalizeText(text = '') {
  return String(text).toLowerCase()
    .replace(/[ً-ٰٟ]/g, '')              // Arabic diacritics
    .replace(/[إأآ]/g, 'ا').replace(/ى/g, 'ي').replace(/ة/g, 'ه')
    .replace(/[^\p{L}\p{N}\s]+/gu, ' ');
}

function tokens(text) {
  return new Set(normalizeText(text).split(/\s+/)
    .filter((t) => t.length > 2 && !STOP.has(t)));
}

const CATEGORY_HINTS = [
  [/كود|برمج|خطأ|debug|code|python|javascript|sql|api/i,
   ['coding-helper', 'debugging', 'code-review', 'api-design']],
  [/قاعدة|نيون|postgres|neon|جدول|schema/i, ['sql-neon', 'api-design']],
  [/واجهة|تصميم|ui|ux|html|css/i, ['frontend-ui']],
  [/اختبار|فحص|test|qa|تحقق/i, ['testing-qa', 'code-review']],
  [/أمان|ثغرة|security|ssrf|اختراق/i, ['security-audit']],
  [/مصنع|معجزة|factory|بناء كامل/i, ['factory-build']],
  [/متصفح|رابط|browser|fetch|ابحث/i, ['safe-browser-research']],
  [/بايثون|python|سجن|jail/i, ['python-sandbox', 'coding-helper']],
  [/بيانات|تحليل|data|ارقام|أرقام/i, ['data-analysis']],
  [/اكتب|صياغة|رسالة|نص/i, ['arabic-writing']],
  [/خطة|plan|استراتيجية/i, ['planning']],
  [/نشر|deploy|git|اصدار|إصدار/i, ['git-release', 'testing-qa']],
  [/سرعة|اداء|أداء|performance|بطيء/i, ['performance']],
  [/توثيق|وثائق|docs|readme/i, ['documentation']],
];

export function selectSkills(prompt, skills = [], { limit = 4 } = {}) {
  const promptTokens = tokens(prompt);
  const hinted = new Map(); // name -> earliest hint rank
  CATEGORY_HINTS.forEach(([re, names], rank) => {
    if (re.test(String(prompt || ''))) {
      names.forEach((n, i) => {
        if (!hinted.has(n)) hinted.set(n, rank * 10 + i);
      });
    }
  });
  const scored = (skills || []).map((s) => {
    const name = String(s.name || '');
    const hay = tokens(`${name.replace(/-/g, ' ')} ${s.description || ''} `
      + String(s.skill_markdown || s.body || '').slice(0, 1500));
    let score = 0;
    for (const t of promptTokens) if (hay.has(t)) score += 1;
    if (hinted.has(name)) score += 5;
    const hintRank = hinted.get(name) ?? 999;
    if (normalizeText(prompt).includes(normalizeText(name.replace(/-/g, ' ')))) {
      score += 5;
    }
    return { skill: s, name, score, hintRank };
  }).filter((x) => x.score > 0)
    .sort((a, b) => b.score - a.score || a.hintRank - b.hintRank
      || a.name.localeCompare(b.name));
  return scored.slice(0, Math.max(1, Math.min(limit, 8))).map((x) => ({
    name: x.name, score: x.score,
    description: redactSecrets(String(x.skill.description || '')).slice(0, 200),
    skill: x.skill,
  }));
}

export function registerSkillSelectorRoute(app, { pool, requireAuth }) {
  app.post('/api/skills/select', requireAuth, async (req, res) => {
    const prompt = String(req.body?.prompt || '').slice(0, 4000);
    const { rows } = await pool.query(
      `SELECT name,source_tag,skill_markdown FROM skills
        WHERE user_id=$1 AND approved_by_user=TRUE LIMIT 100`,
      [req.user.id]);
    const selected = selectSkills(prompt, rows,
      { limit: Number(req.body?.limit) || 4 });
    return res.json({ ok: true, selected: selected.map(
      ({ name, score, description }) => ({ name, score, description })) });
  });
}
