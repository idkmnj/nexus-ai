// Ops pulse: secret-free health + per-user audit + metrics JSON.
// Safe adaptation of the supplied draft (its modules do not exist
// here): healthSnapshot, jobAudit (jobBudget), metricsSnapshot,
// redactSecrets. No publish, no secrets, metadata only.
// Usage: node scripts/ops-pulse.mjs
import 'dotenv/config';
import { redactSecrets } from '../policy.js';
import { jobAudit } from '../jobBudget.js';
import { metricsSnapshot } from '../metrics.js';
import { healthSnapshot } from '../healthSnapshot.js';
import { evaluateOperationalAlerts }
  from '../operationalAlerts.js';

async function main() {
  const userId = String(process.env.BRIDGE_USER_ID || '1');
  const health = await healthSnapshot({ env: process.env });
  const summary = {
    ok: Boolean(health.ok),
    userId,
    health,
    recentAudit: jobAudit.list(userId, 5),
    metrics: metricsSnapshot(),
    alerts: evaluateOperationalAlerts({
      health, metrics: metricsSnapshot(), env: process.env }),
    published: false,
  };
  console.log(JSON.stringify(
    JSON.parse(redactSecrets(JSON.stringify(summary))), null, 2));
  process.exit(summary.ok ? 0 : 1);
}

main().catch((err) => {
  console.error('[OPS PULSE FAILED]',
    redactSecrets(err?.message || String(err)));
  process.exit(1);
});
