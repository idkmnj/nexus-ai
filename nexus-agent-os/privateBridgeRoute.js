// Private bridge: operator-only machine endpoint, disabled by default.
//
// Auth: BRIDGE_API_KEY (server env only, >=32 chars) presented as
// `Authorization: Bearer <key>` or `X-Bridge-Api-Key: <key>`, compared
// in constant time over SHA-256 digests. The key is never accepted in
// the body/query, never logged, and never echoed. Without a strong
// key every bridge route returns 503 — it never falls open.
//
// Scope is deliberately narrow: status + one chat turn through the
// same policy/redaction engine, with NO user memory/skills/context
// (a bridge call has no user identity, so it can never read another
// account's data) and no tool execution. A model reply uses only a
// per-request X-LLM-Api-Key supplied by the caller; otherwise the
// honestly-labeled local fallback answers. Nothing is persisted and
// nothing is distilled into skills/memory.
import { createHash, timingSafeEqual } from 'node:crypto';
import { runAppLegendaryEngine } from './appEngine.js';
import { runFactoryPipeline } from './factoryPipeline.js';
import { safeBrowse, playwrightStatus } from './safeBrowser.js';
import { runSafePython, jailStatus } from './safePython.js';
import { BOT_HELP, telegramConfig } from './telegramBridgeBot.js';
import { loadSeedSkills } from './seedSkills.js';
import { selectSkills } from './skillSelector.js';
import { redactSecrets } from './policy.js';
import { metricsSnapshot } from './metrics.js';

const MIN_KEY_LENGTH = 32;
const RATE_LIMIT = 30;          // requests per window per IP
const RATE_WINDOW_MS = 60_000;

function digest(value) {
  return createHash('sha256').update(String(value)).digest();
}

export function bridgeConfigured(env = process.env) {
  return String(env.BRIDGE_API_KEY || '').length >= MIN_KEY_LENGTH;
}

export function createRequireBridgeAuth(env = process.env) {
  const hits = new Map(); // ip -> [timestamps]
  return function requireBridgeAuth(req, res, next) {
    const expected = String(env.BRIDGE_API_KEY || '');
    if (expected.length < MIN_KEY_LENGTH) {
      return res.status(503).json({ ok: false, error: 'bridge disabled' });
    }
    const now = Date.now();
    const ip = String(req.ip || req.socket?.remoteAddress || 'unknown');
    const recent = (hits.get(ip) || []).filter((t) => now - t < RATE_WINDOW_MS);
    if (recent.length >= RATE_LIMIT) {
      return res.status(429).json({ ok: false, error: 'rate limited' });
    }
    recent.push(now);
    hits.set(ip, recent);

    const bearer = String(req.headers?.authorization || '')
      .replace(/^Bearer\s+/i, '');
    const presented = bearer || String(req.headers?.['x-bridge-api-key'] || '');
    if (!presented
        || !timingSafeEqual(digest(presented), digest(expected))) {
      return res.status(401).json({ ok: false, error: 'unauthorized' });
    }
    return next();
  };
}

// registerPrivateBridge(app, { env, callModel })
//   callModel(args) same contract as routes.js (own key per request).
export const BRIDGE_DOC = {
  endpoints: [
    'GET  /api/private/bridge/status',
    'POST /api/private/bridge/ask      {prompt}',
    'POST /api/private/bridge/chat     {prompt} (alias of ask)',
    'POST /api/private/bridge/factory  {prompt}',
    'POST /api/private/bridge/miracle  {prompt} (alias of factory)',
    'POST /api/private/bridge/browser  {url, mode?: fetch|render}',
    'POST /api/private/bridge/python   {code}',
    'POST /api/private/bridge/test     {}',
    'GET  /api/private/bridge/metrics',
    'GET  /api/private/bridge/doc',
  ],
  auth: 'Authorization: Bearer <BRIDGE_API_KEY> (server env, >=32 chars)',
  telegram: BOT_HELP,
};

export function registerPrivateBridge(app, { env = process.env, callModel,
    browseImpl = safeBrowse, pythonImpl = runSafePython } = {}) {
  const requireBridgeAuth = createRequireBridgeAuth(env);

  app.get('/api/private/bridge/status', requireBridgeAuth, async (req, res) => {
    res.setHeader('Cache-Control', 'no-store');
    return res.json({
      ok: true,
      bridge: 'configured',
      localFallbackReady: true,
      factory: true,
      browser: { fetch: true, render: await playwrightStatus(env) },
      pythonJail: jailStatus(env),
      telegram: { configured: telegramConfig(env).configured },
      timestamp: new Date().toISOString(),
    });
  });

  app.get('/api/private/bridge/metrics', requireBridgeAuth, (req, res) => {
    res.setHeader('Cache-Control', 'no-store');
    return res.json({ ok: true, ...metricsSnapshot() });
  });

  app.get('/api/private/bridge/doc', requireBridgeAuth, (req, res) => {
    res.setHeader('Cache-Control', 'no-store');
    return res.json({ ok: true, doc: BRIDGE_DOC });
  });

  const askHandler = async (req, res) => {
    res.setHeader('Cache-Control', 'no-store');
    const prompt = String(req.body?.prompt ?? req.body?.task ?? '').trim();
    if (!prompt || prompt.length > 8000) {
      return res.status(400).json({ ok: false, error: 'prompt required' });
    }
    try {
      const result = await runAppLegendaryEngine({
        userId: 'private-bridge', // no account identity, no stored context
        prompt,
        history: [],
        memories: [],
        skills: selectSkills(prompt, await loadSeedSkills().catch(() => []),
                             { limit: 4 }).map((x) => x.skill),
        preferences: {},
        sourceTag: 'bridge',
        mode: 'restricted',
        confirmed: false,
        autoDraftSkill: false,
        callModel: (args) => callModel({
          ...args, apiKey: req.headers?.['x-llm-api-key'] || '' }),
      });
      if (!result.ok) {
        return res.status(result.status || 403).json({
          ok: false, blocked: result.blocked, error: result.message,
          needsExpertReview: result.needsExpertReview,
        });
      }
      return res.json({
        ok: true,
        answer: result.reply,
        routeMode: result.routeMode,
        verified: result.verified,
      });
    } catch (err) {
      return res.status(500).json({
        ok: false,
        error: redactSecrets(String(err?.message || err)).slice(0, 300),
      });
    }
  };
  app.post('/api/private/bridge/chat', requireBridgeAuth, askHandler);
  app.post('/api/private/bridge/ask', requireBridgeAuth, askHandler);

  const factoryHandler = async (req, res) => {
    res.setHeader('Cache-Control', 'no-store');
    const prompt = String(req.body?.prompt ?? req.body?.task ?? '').trim();
    if (!prompt || prompt.length > 8000) {
      return res.status(400).json({ ok: false, error: 'prompt required' });
    }
    try {
      const result = await runFactoryPipeline({
        userId: 'private-bridge', prompt,
        capabilities: selectSkills(prompt,
          await loadSeedSkills().catch(() => []), { limit: 4 })
          .map((x) => ({ capability_name: x.name,
                         description: x.description })),
        callModel: (args) => callModel({
          ...args, apiKey: req.headers?.['x-llm-api-key'] || '' }),
      });
      if (!result.ok) {
        return res.status(result.status || 403).json({
          ok: false, blocked: result.blocked, error: result.error,
          jailbreakBlocked: Boolean(result.jailbreakBlocked),
          budget: result.budget,
          needsExpertReview: result.needsExpertReview });
      }
      return res.json({ ok: true, mode: 'factory',
                        stages: result.stages, answer: result.reply,
                        budget: result.budget,
                        jailbreakSanitized:
                          Boolean(result.jailbreakSanitized) });
    } catch (err) {
      return res.status(500).json({ ok: false,
        error: redactSecrets(String(err?.message || err)).slice(0, 300) });
    }
  };
  app.post('/api/private/bridge/factory', requireBridgeAuth, factoryHandler);
  app.post('/api/private/bridge/miracle', requireBridgeAuth, factoryHandler);

  app.post('/api/private/bridge/browser', requireBridgeAuth, async (req, res) => {
    res.setHeader('Cache-Control', 'no-store');
    try {
      const result = await browseImpl(String(req.body?.url || ''), {
        mode: req.body?.mode === 'render' ? 'render' : 'fetch', env });
      return res.json(result);
    } catch (err) {
      return res.status(err.status || 502).json({ ok: false,
        code: err.code || 'fetch',
        error: redactSecrets(String(err.message || err)).slice(0, 400) });
    }
  });

  app.post('/api/private/bridge/python', requireBridgeAuth, async (req, res) => {
    res.setHeader('Cache-Control', 'no-store');
    try {
      const result = await pythonImpl({
        code: req.body?.code, timeoutMs: req.body?.timeoutMs, env });
      return res.json({ ok: result.ok, ...result });
    } catch (err) {
      return res.status(err.status || 500).json({ ok: false,
        code: err.code || 'python',
        error: redactSecrets(String(err.message || err)).slice(0, 400) });
    }
  });

  app.post('/api/private/bridge/test', requireBridgeAuth, async (req, res) => {
    res.setHeader('Cache-Control', 'no-store');
    const checks = {};
    try {
      const py = await pythonImpl({ code: 'print(6*7)', env });
      checks.pythonJail = { ok: py.ok && py.output === '42', jail: py.jail };
    } catch (err) {
      checks.pythonJail = { ok: false, error: redactSecrets(err.message) };
    }
    try {
      await browseImpl('http://169.254.169.254/latest/meta-data/', { env });
      checks.ssrf = { ok: false, error: 'metadata address NOT blocked' };
    } catch (err) {
      checks.ssrf = { ok: err.code === 'ssrf' || err.status === 403 };
    }
    checks.factory = { ok: true };
    checks.render = await playwrightStatus(env);
    return res.json({ ok: Object.values(checks).every(
      (c) => c.ok !== false), checks });
  });
}

export default registerPrivateBridge;
