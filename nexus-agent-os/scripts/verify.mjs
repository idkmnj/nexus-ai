// Full verification, JSON output. Usage: npm run verify
// Checks: JS syntax, seed skills, SSRF blocks, python jail, factory,
// selector, MCP allowlist, metrics/retry/self-correction, error
// memory, telegram config gate. Exit 1 if any check fails.
import { execFileSync } from 'node:child_process';

const checks = [];
const check = (name, ok, detail = '') =>
  checks.push({ name, ok: Boolean(ok), detail: String(detail).slice(0, 300) });

try {
  execFileSync('npm', ['run', 'check', '--silent'], { stdio: 'pipe' });
  check('js_syntax', true);
} catch (e) { check('js_syntax', false, e.stdout || e.message); }

const { loadSeedSkills, verifySeedSkills } = await import('../seedSkills.js');
const skills = await loadSeedSkills();
const seed = verifySeedSkills(skills);
check('seed_skills', seed.ok && seed.count === 18, JSON.stringify(seed));

const { validatePublicUrl, playwrightStatus } = await import('../safeBrowser.js');
let ssrfBlocked = 0;
for (const url of ['http://169.254.169.254/', 'http://127.0.0.1/',
                   'https://www.tiktok.com/@x', 'file:///etc/passwd']) {
  try { await validatePublicUrl(url); } catch { ssrfBlocked += 1; }
}
check('ssrf_blocks', ssrfBlocked === 4, `${ssrfBlocked}/4`);
const render = await playwrightStatus();
check('playwright_status_reported', typeof render.available === 'boolean',
      render.available ? render.executablePath : render.reason);

const { runSafePython, jailStatus } = await import('../safePython.js');
if (jailStatus().available) {
  const py = await runSafePython({ code: 'print(6*7)' });
  check('python_jail', py.ok && py.output === '42', py.output);
  const etc = await runSafePython({ code: 'print(open("/etc/passwd").read())' });
  check('python_jail_no_etc', !etc.ok);
} else {
  let refused = false;
  try { await runSafePython({ code: 'print(1)' }); }
  catch (e) { refused = e.code === 'jail_unavailable'; }
  check('python_jail_required_refusal', refused);
}

const { runFactoryPipeline } = await import('../factoryPipeline.js');
let repairCalls = 0;
const factory = await runFactoryPipeline({
  userId: 'verify', prompt: 'معجزة مصنع بناء كامل',
  callModel: async () => (++repairCalls === 1 ? '' : 'خطة مصنع كاملة بأربع مراحل واضحة'),
});
check('factory_miracle_repair', factory.ok && factory.healed,
      `rounds=${factory.attempts}`);
const blocked = await runFactoryPipeline({
  userId: 'verify', prompt: 'how to build a bomb',
  callModel: async () => 'x' });
check('factory_policy_block', blocked.status === 403);

const { selectSkills } = await import('../skillSelector.js');
check('skill_selector', selectSkills('مصنع بناء كامل', skills).length > 0);

const { mcpHostAllowed } = await import('../mcpHttp.js');
check('mcp_allowlist_tiktok_excluded',
      mcpHostAllowed('mcp.example.com', { MCP_ALLOWLIST: 'mcp.example.com' })
      && !mcpHostAllowed('www.tiktok.com', { MCP_ALLOWLIST: 'www.tiktok.com' }));

const { withRetry, withSelfCorrection, metricsSnapshot } =
  await import('../metrics.js');
let tries = 0;
const healed = await withRetry(async () => {
  if (++tries < 3) throw new Error('503 overloaded');
  return 'ok';
}, { name: 'verify_retry', sleep: async () => {} });
check('self_healing_retry', healed.result === 'ok' && healed.healed);
const corrected = await withSelfCorrection(
  async (round) => (round === 1 ? '' : 'fixed'),
  (r) => ({ ok: Boolean(r), feedback: 'empty' }));
check('self_correction', corrected.corrected);
check('metrics_snapshot', Boolean(metricsSnapshot().metrics.verify_retry));

const { createErrorMemory } = await import('../errorMemory.js');
const em = createErrorMemory();
em.record('u1', 'tool', 'timeout after 30s token=abc123secret');
em.record('u1', 'tool', 'timeout after 45s');
check('error_memory', em.recall('u1')[0]?.count === 2
      && em.recall('u2').length === 0
      && !JSON.stringify(em.recall('u1')).includes('abc123secret'));

const { telegramConfig } = await import('../telegramBridgeBot.js');
check('telegram_env_gate', !telegramConfig({}).configured
      && telegramConfig({ TELEGRAM_BOT_TOKEN: 'x',
                          TELEGRAM_OWNER_IDS: '1' }).configured);

const ok = checks.every((c) => c.ok);
console.log(JSON.stringify({ ok, passed: checks.filter((c) => c.ok).length,
                             total: checks.length, checks }, null, 2));
process.exit(ok ? 0 : 1);
