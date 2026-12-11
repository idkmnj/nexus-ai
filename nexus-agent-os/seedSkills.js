// Original seed skills (seed_skills.json, shared with Python).
// Seeding is per-user and idempotent: INSERT ... ON CONFLICT
// (user_id,name) DO NOTHING, so re-running never duplicates and
// never overwrites a user's edited skill. Identity from session.
import { readFile } from 'node:fs/promises';
import { redactSecrets } from './policy.js';

let cache;
export async function loadSeedSkills() {
  if (!cache) {
    cache = JSON.parse(await readFile(
      new URL('./seed_skills.json', import.meta.url), 'utf8'));
  }
  return cache;
}

export function verifySeedSkills(skills) {
  const names = new Set();
  const problems = [];
  for (const s of skills) {
    if (!/^[a-z0-9-]+$/.test(s.name || '')) problems.push(`bad name ${s.name}`);
    if (names.has(s.name)) problems.push(`duplicate ${s.name}`);
    names.add(s.name);
    if (!s.description || !s.skill_markdown?.includes(`name: ${s.name}`)) {
      problems.push(`incomplete ${s.name}`);
    }
    if (/tiktok|instagram|تيك\s*توك|انستغرام/i.test(s.skill_markdown)) {
      problems.push(`excluded platform ops ${s.name}`);
    }
    if (redactSecrets(s.skill_markdown) !== s.skill_markdown) {
      problems.push(`secret-like content ${s.name}`);
    }
  }
  return { count: skills.length, unique: names.size,
           ok: problems.length === 0, problems };
}

export async function seedSkillsForUser(query, userId) {
  const skills = await loadSeedSkills();
  const check = verifySeedSkills(skills);
  if (!check.ok) throw new Error(`seed invalid: ${check.problems.join(', ')}`);
  let inserted = 0;
  for (const s of skills) {
    const { rows } = await query(
      `INSERT INTO skills(user_id,name,source_tag,skill_markdown,approved_by_user)
       VALUES($1,$2,'seed',$3,TRUE)
       ON CONFLICT(user_id,name) DO NOTHING RETURNING name`,
      [userId, s.name, s.skill_markdown]);
    if (rows.length) inserted += 1;
  }
  const { rows } = await query(
    `SELECT COUNT(*)::int AS n FROM skills
      WHERE user_id=$1 AND source_tag='seed'`, [userId]);
  return { seeded: inserted, total: check.count,
           present: rows[0]?.n ?? null };
}

export function registerSeedSkillsRoute(app, { pool, requireAuth }) {
  app.post('/api/skills/seed', requireAuth, async (req, res) => {
    try {
      const result = await seedSkillsForUser(
        pool.query.bind(pool), req.user.id);
      return res.json({ ok: true, ...result });
    } catch (err) {
      return res.status(500).json({ ok: false,
        error: redactSecrets(String(err.message || err)).slice(0, 300) });
    }
  });
  app.get('/api/skills/seed', requireAuth, async (req, res) => {
    const skills = await loadSeedSkills();
    const { rows } = await pool.query(
      `SELECT COUNT(*)::int AS n FROM skills
        WHERE user_id=$1 AND source_tag='seed'`, [req.user.id]);
    return res.json({ ok: true, ...verifySeedSkills(skills),
                      present: rows[0]?.n ?? 0 });
  });
}
