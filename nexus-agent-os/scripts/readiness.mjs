// Readiness report JSON, no secrets: booleans/counts only.
import { healthSnapshot } from '../healthSnapshot.js';
const snap = await healthSnapshot({ env: process.env });
const report = {
  ok: snap.ok && snap.seedSkills.ok,
  ready: snap.seedSkills.ok && snap.pythonJail.available,
  db: snap.db,
  factory: snap.factory, miracle: snap.miracle,
  browserFetch: snap.browser.fetch,
  browserRender: snap.browser.render.available,
  pythonJail: snap.pythonJail,
  seedSkills: { count: snap.seedSkills.count, ok: snap.seedSkills.ok },
  bridgeConfigured: snap.bridge.configured,
  telegramConfigured: snap.telegram.configured,
  mcpAllowlistHosts: snap.mcp.allowlistHosts,
  uptimeSec: snap.uptimeSec,
  timestamp: snap.timestamp,
};
console.log(JSON.stringify(report, null, 2));
process.exit(report.ok ? 0 : 1);
