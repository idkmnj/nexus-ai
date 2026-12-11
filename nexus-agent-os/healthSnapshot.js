// Health snapshot: one aggregate, secret-free status object.
import { jailStatus } from './safePython.js';
import { playwrightStatus } from './safeBrowser.js';
import { loadSeedSkills, verifySeedSkills } from './seedSkills.js';
import { metricsSnapshot } from './metrics.js';
import { telegramConfig } from './telegramBridgeBot.js';
import { mcpAllowlist } from './mcpHttp.js';
import { bridgeConfigured } from './privateBridgeRoute.js';

export async function healthSnapshot({ pool, env = process.env } = {}) {
  let db = 'not_configured';
  if (pool) {
    try { await pool.query('SELECT 1'); db = 'connected'; }
    catch { db = 'disconnected'; }
  }
  const seed = verifySeedSkills(await loadSeedSkills().catch(() => []));
  return {
    ok: db !== 'disconnected',
    service: 'nexus-agent-os',
    db,
    factory: true, miracle: true,
    browser: { fetch: true, render: await playwrightStatus(env),
               ssrf: 'public-only pinned-IP' },
    pythonJail: jailStatus(env),
    seedSkills: seed,
    bridge: { configured: bridgeConfigured(env) },
    telegram: { configured: telegramConfig(env).configured,
                owners: telegramConfig(env).owners.size },
    mcp: { allowlistHosts: mcpAllowlist(env).length },
    metrics: metricsSnapshot(),
    uptimeSec: Math.floor(process.uptime()),
    timestamp: new Date().toISOString(),
  };
}

export function registerHealthSnapshotRoute(app, { pool, requireAuth,
                                                  env = process.env }) {
  app.get('/api/health/snapshot', requireAuth, async (req, res) => {
    const snap = await healthSnapshot({ pool, env });
    res.status(snap.ok ? 200 : 503).json(snap);
  });
}
