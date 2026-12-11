// Node/Express entry (supplied server.js, integrated securely).
// Live deployment runs the Python Agent OS (run.py); this mirrors the
// same secure surface for the JS stack: auth (scrypt + HttpOnly
// session cookie), chatAndDataRoutes, and the private bridge.
// Identity always comes from the session — never body userId.
// No operator LLM key: a model reply uses only the caller's own
// per-request X-LLM-Api-Key; without it the labeled local fallback
// answers. DATABASE_URL / BRIDGE_API_KEY stay server-side only.
import 'dotenv/config';
import { readFile } from 'node:fs/promises';
import { pathToFileURL } from 'node:url';
import express from 'express';
import { Pool } from 'pg';
import { createRequireAuth, hashPassword, verifyPassword,
         hashSessionToken, newSessionToken } from './auth.js';
import { chatAndDataRoutes } from './routes.js';
import { registerPrivateBridge, bridgeConfigured }
  from './privateBridgeRoute.js';
import { callDirectModel } from './appEngine.js';
import { registerBrowserRoute, registerPythonRoute } from './browserRoute.js';
import { registerToolsRoute } from './workspaceTools.js';
import { startTelegramBridgeBot } from './telegramBridgeBot.js';
import { registerSeedSkillsRoute } from './seedSkills.js';
import { registerSkillSelectorRoute } from './skillSelector.js';
import { registerMetricsRoute } from './metrics.js';
import { registerErrorMemoryRoute } from './errorMemory.js';
import { registerHealthSnapshotRoute } from './healthSnapshot.js';
import { registerMediaRoute } from './mediaRoute.js';
import { recallFeedbackPatterns } from './learning.js';
import { redactSecrets } from './policy.js';

const DUMMY_HASH = 'scrypt$32768$8$1$b1c2813994faaa73db9ac1f588e404d0$'
  + 'd3f39372aa1c0a4ff9e57b55eb65856c3395264005ec0701395a41deb105c40c';

export function createPool(env = process.env) {
  const pool = new Pool({
    connectionString: env.DATABASE_URL,
    ssl: env.DATABASE_SSL === 'false'
      ? false : { rejectUnauthorized: true },
    max: Number(env.PG_POOL_MAX || 15),
    idleTimeoutMillis: 30000,
    connectionTimeoutMillis: 8000,
    keepAlive: true,
  });
  pool.on('error', (err) => {
    console.error('[PG POOL ERROR]', redactSecrets(err.message));
  });
  return pool;
}

export function createApp({ pool, env = process.env } = {}) {
  if (!pool) throw new Error('createApp requires a pool');
  const NODE_ENV = env.NODE_ENV || 'production';
  const app = express();
  app.disable('x-powered-by');
  if (NODE_ENV === 'production') app.set('trust proxy', 1);
  app.use(express.json({ limit: '1mb' }));
  app.use(express.urlencoded({ extended: true, limit: '1mb' }));
  app.use((req, res, next) => {
    res.setHeader('X-Content-Type-Options', 'nosniff');
    res.setHeader('X-Frame-Options', 'DENY');
    res.setHeader('Referrer-Policy', 'no-referrer');
    res.setHeader('Cache-Control', 'no-store');
    next();
  });

  const requireAuth = createRequireAuth(pool);
  const callModel = ({ messages, routeMode, apiKey }) => callDirectModel({
    apiKey, messages, routeMode,
    baseUrl: env.LLM_BASE_URL || 'https://api.openai.com/v1',
    model: env.LLM_MODEL || 'gpt-4o-mini',
  });

  app.get('/health', async (req, res) => {
    try {
      await pool.query('SELECT 1');
      return res.status(200).json({
        ok: true, service: 'autonomous-engine-server', env: NODE_ENV,
        db: 'connected', localFallbackReady: true,
        bridgeConfigured: bridgeConfigured(env),
        uptimeSec: Math.floor(process.uptime()),
        timestamp: new Date().toISOString(),
      });
    } catch (err) {
      return res.status(503).json({
        ok: false, service: 'autonomous-engine-server',
        db: 'disconnected',
        error: redactSecrets(err.message).slice(0, 200),
        timestamp: new Date().toISOString(),
      });
    }
  });
  app.get('/healthz', (req, res) => res.json({ status: 'ok' }));
  // Readiness: DB reachable + jail + seed skills; no secrets.
  app.get('/readyz', async (req, res) => {
    const { healthSnapshot } = await import('./healthSnapshot.js');
    const snap = await healthSnapshot({ pool, env });
    const ready = snap.db === 'connected' && snap.seedSkills.ok;
    return res.status(ready ? 200 : 503).json({
      status: ready ? 'ready' : 'not_ready', db: snap.db,
      pythonJail: snap.pythonJail.available,
      seedSkills: snap.seedSkills.count,
      render: snap.browser.render.available });
  });

  const serveChat = async (req, res) => {
    res.type('html').send(
      await readFile(new URL('./chat.html', import.meta.url)));
  };
  app.get('/', serveChat);
  app.get('/chat', serveChat);

  async function issueSession(res, user) {
    const raw = newSessionToken();
    await pool.query(
      `INSERT INTO sessions(user_id,token_hash,source_channel,expires_at)
       VALUES($1,$2,'web',now()+interval '7 days')`,
      [user.id, hashSessionToken(raw)]);
    const secure = NODE_ENV === 'production' ? '; Secure' : '';
    res.setHeader('Set-Cookie',
      `nexus_session=${encodeURIComponent(raw)}; HttpOnly; SameSite=Lax; `
      + `Path=/; Max-Age=604800${secure}`);
    return res.json({ ok: true });
  }

  app.post('/api/auth/register', async (req, res) => {
    const username = String(req.body?.username || '').trim();
    const password = String(req.body?.password || '');
    if (!/^[A-Za-z0-9_.-]{3,32}$/.test(username)
        || password.length < 8 || password.length > 256) {
      return res.status(400).json({ ok: false, error: 'invalid credentials' });
    }
    try {
      const { rows } = await pool.query(
        `INSERT INTO users(username,password_hash) VALUES($1,$2)
         RETURNING id,username`, [username, await hashPassword(password)]);
      return issueSession(res, rows[0]);
    } catch {
      return res.status(400).json({ ok: false, error: 'username unavailable' });
    }
  });

  app.post('/api/auth/login', async (req, res) => {
    const username = String(req.body?.username || '').trim();
    const password = String(req.body?.password || '').slice(0, 256);
    try {
      const { rows } = await pool.query(
        'SELECT id,username,password_hash FROM users WHERE lower(username)=lower($1)',
        [username]);
      const user = rows[0];
      const ok = await verifyPassword(password, user?.password_hash || DUMMY_HASH);
      if (!user || !ok) {
        return res.status(401).json({ ok: false, error: 'invalid credentials' });
      }
      return issueSession(res, user);
    } catch (err) {
      console.error('[LOGIN ERROR]', redactSecrets(err.message));
      return res.status(500).json({ ok: false, error: 'login unavailable' });
    }
  });

  app.post('/api/auth/logout', requireAuth, async (req, res) => {
    const cookie = String(req.headers.cookie || '').split(';')
      .map((s) => s.trim()).find((s) => s.startsWith('nexus_session='));
    if (cookie) {
      await pool.query('DELETE FROM sessions WHERE token_hash=$1',
                       [hashSessionToken(decodeURIComponent(cookie.slice(14)))]);
    }
    res.setHeader('Set-Cookie',
      'nexus_session=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0');
    return res.json({ ok: true });
  });

  chatAndDataRoutes(app, {
    pool, requireAuth,
    getContext: async (userId) => {
      const [mem, skills, user, history, feedback, rules, caps] = await Promise.all([
        pool.query(`SELECT layer,source_tag,content FROM memory
                     WHERE user_id=$1 ORDER BY created_at DESC LIMIT 12`, [userId]),
        pool.query(`SELECT name,source_tag,skill_markdown FROM skills
                     WHERE user_id=$1 AND approved_by_user=TRUE
                     ORDER BY updated_at DESC LIMIT 100`, [userId]),
        pool.query('SELECT preferences,mode FROM users WHERE id=$1', [userId]),
        pool.query(`SELECT role,content FROM messages WHERE user_id=$1
                     ORDER BY created_at DESC LIMIT 20`, [userId]),
        recallFeedbackPatterns(pool.query.bind(pool), userId),
        pool.query(`SELECT learned_rule,score FROM learned_patterns
                     WHERE user_id=$1 AND score<>0
                     ORDER BY ABS(score) DESC LIMIT 4`, [userId])
          .catch(() => ({ rows: [] })),
        pool.query(`SELECT capability_name,description FROM self_capabilities
                     WHERE user_id=$1 ORDER BY usage_count DESC LIMIT 4`, [userId])
          .catch(() => ({ rows: [] })),
      ]);
      return {
        memories: [...mem.rows, ...feedback], skills: skills.rows,
        preferences: user.rows[0]?.preferences || {},
        mode: user.rows[0]?.mode || 'restricted',
        learnedRules: rules.rows, capabilities: caps.rows,
        history: history.rows.reverse(),
      };
    },
    callModel,
  });

  registerPrivateBridge(app, { env, callModel });
  registerBrowserRoute(app, { requireAuth, env });
  registerPythonRoute(app, { requireAuth, env });
  registerToolsRoute(app, { requireAuth, env });
  registerSeedSkillsRoute(app, { pool, requireAuth });
  registerSkillSelectorRoute(app, { pool, requireAuth });
  registerMetricsRoute(app, { requireAuth });
  registerErrorMemoryRoute(app, { requireAuth });
  registerHealthSnapshotRoute(app, { pool, requireAuth, env });
  registerMediaRoute(app, { requireAuth, env });

  app.use('/api', (req, res) => res.status(404).json({
    ok: false, error: 'المسار غير موجود.' }));
  app.use((req, res) => res.status(404).json({ ok: false, error: 'not found' }));

  app.use((err, req, res, next) => {
    const safeMsg = redactSecrets(err?.message || 'internal error');
    console.error('[EXPRESS ERROR]', safeMsg);
    if (res.headersSent) return next(err);
    const status = Number.isInteger(err?.status) ? err.status : 500;
    return res.status(status).json({
      ok: false,
      error: status === 500 ? 'حدث خطأ داخلي في الخادم.' : safeMsg,
    });
  });
  return app;
}

export async function startServer(env = process.env) {
  if (!env.DATABASE_URL) {
    console.error('[FATAL] DATABASE_URL is required to start the server.');
    process.exit(1);
  }
  const pool = createPool(env);
  const app = createApp({ pool, env });
  const port = Number(env.PORT || 3000);
  try {
    await pool.query('SELECT 1');
  } catch (err) {
    console.error('[STARTUP FAILED]', redactSecrets(err.message));
    await pool.end().catch(() => {});
    process.exit(1);
  }
  const server = app.listen(port, '0.0.0.0', () => {
    console.log(`[SERVER READY] Listening on port ${port} (${env.NODE_ENV || 'production'})`);
  });
  server.keepAliveTimeout = 65000;
  server.headersTimeout = 66000;
  let closing = false;
  const shutdown = async (signal) => {
    if (closing) return;
    closing = true;
    console.warn(`[SHUTDOWN] Received ${signal}. Closing server and DB pool...`);
    try {
      await new Promise((resolve) => server.close(resolve));
      await pool.end();
      console.log('[SHUTDOWN COMPLETE] Clean exit.');
      process.exit(0);
    } catch (err) {
      console.error('[SHUTDOWN ERROR]', redactSecrets(err.message));
      process.exit(1);
    }
  };
  if (env.TELEGRAM_BRIDGE_ENABLED === '1') {
    const callModel = ({ messages, routeMode }) => callDirectModel({
      apiKey: '', messages, routeMode,
      baseUrl: env.LLM_BASE_URL || 'https://api.openai.com/v1',
      model: env.LLM_MODEL || 'gpt-4o-mini' });
    startTelegramBridgeBot({ env, callModel })
      .catch((e) => console.warn('[telegram-bridge]',
        redactSecrets(String(e.message || e)).slice(0, 200)));
  }
  process.on('SIGTERM', () => shutdown('SIGTERM'));
  process.on('SIGINT', () => shutdown('SIGINT'));
  return { server, pool };
}

const isMain = process.argv[1]
  && import.meta.url === pathToFileURL(process.argv[1]).href;
if (isMain) {
  process.on('uncaughtException', (err) => {
    console.error('[UNCAUGHT EXCEPTION]',
      redactSecrets(err?.stack || err?.message || String(err)));
  });
  process.on('unhandledRejection', (reason) => {
    console.error('[UNHANDLED REJECTION]', redactSecrets(String(reason)));
  });
  startServer();
}
