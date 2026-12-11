// Authenticated browser + python routes (session identity only).
// Browser: SSRF-safe fetch/render (safeBrowser.js), per-user rate
// limit, no cookies/headers forwarded, body userId never read.
// Python: bubblewrap jail required (safePython.js) inside the
// caller's own workspace; refused when the jail is unavailable.
import { redactSecrets } from './policy.js';
import { safeBrowse, playwrightStatus } from './safeBrowser.js';
import { runSafePython, jailStatus } from './safePython.js';
import { userWorkspace } from './workspaceTools.js';
import { mkdir } from 'node:fs/promises';

function rateLimiter(max = 30) {
  const hits = new Map();
  return (key) => {
    const now = Date.now();
    const recent = (hits.get(key) || []).filter((t) => now - t < 60_000);
    if (recent.length >= max) return true;
    recent.push(now); hits.set(key, recent); return false;
  };
}

export function registerBrowserRoute(app, { requireAuth, env = process.env,
                                            browseImpl = safeBrowse } = {}) {
  const limited = rateLimiter(30);
  app.get('/api/browser/status', requireAuth, async (req, res) => {
    res.json({ ok: true, fetch: true,
               render: await playwrightStatus(env),
               ssrf: 'public-only, pinned-IP, standard ports' });
  });
  app.post('/api/browser/fetch', requireAuth, async (req, res) => {
    if (limited(String(req.user.id))) {
      return res.status(429).json({ ok: false, error: 'rate limited' });
    }
    try {
      const result = await browseImpl(String(req.body?.url || ''), {
        mode: req.body?.mode === 'render' ? 'render' : 'fetch', env });
      return res.json(result);
    } catch (err) {
      return res.status(err.status || 502).json({
        ok: false, code: err.code || 'fetch',
        error: redactSecrets(String(err.message || err)).slice(0, 400) });
    }
  });
}

export function registerPythonRoute(app, { requireAuth, env = process.env,
                                           pythonImpl = runSafePython } = {}) {
  const limited = rateLimiter(30);
  app.get('/api/python/status', requireAuth, (req, res) => {
    res.json({ ok: true, jail: jailStatus(env) });
  });
  app.post('/api/python/run', requireAuth, async (req, res) => {
    if (limited(String(req.user.id))) {
      return res.status(429).json({ ok: false, error: 'rate limited' });
    }
    try {
      const workDir = userWorkspace(req.user.id, env);
      await mkdir(workDir, { recursive: true, mode: 0o700 });
      const result = await pythonImpl({
        code: req.body?.code, workDir,
        timeoutMs: req.body?.timeoutMs, env });
      return res.json({ ok: result.ok, ...result });
    } catch (err) {
      return res.status(err.status || 500).json({
        ok: false, code: err.code || 'python',
        error: redactSecrets(String(err.message || err)).slice(0, 400) });
    }
  });
}
