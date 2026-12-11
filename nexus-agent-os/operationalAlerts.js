// Operational alerts: threshold evaluation over secret-free health,
// metrics and RAM. Metadata only — never prompts, replies or keys.
import os from 'node:os';
import { redactSecrets } from './policy.js';

export function ramSnapshot() {
  const totalMB = Math.round(os.totalmem() / 1048576);
  const freeMB = Math.round(os.freemem() / 1048576);
  const usedMB = Math.max(0, totalMB - freeMB);
  return {
    totalMB, freeMB, usedMB,
    usedPercent: totalMB ? Math.round(1000 * usedMB / totalMB) / 10 : 0,
    processRssMB: Math.round(process.memoryUsage().rss / 1048576),
    loadAverage: os.loadavg().map((n) => Math.round(n * 100) / 100),
    cpuCount: os.cpus().length,
  };
}

export function evaluateOperationalAlerts({
  health = {}, metrics = {}, ram = ramSnapshot(), env = process.env,
} = {}) {
  const alerts = [];
  const add = (level, code, message) => alerts.push({
    level, code, message: redactSecrets(String(message)).slice(0, 240),
  });

  if (!health.ok) add('critical', 'health_not_ok',
    'فحص الصحة العام غير سليم.');
  if (health.db === 'disconnected') add('critical', 'db_disconnected',
    'قاعدة البيانات منقطعة.');
  else if (health.db === 'not_configured') add('warning',
    'db_not_configured', 'DATABASE_URL غير مضبوط في هذه البيئة.');
  if (health.pythonJail && !health.pythonJail.available) {
    add('critical', 'python_jail_unavailable',
      'سجن بايثون (bubblewrap) غير متاح؛ التنفيذ يرفض بدل التشغيل الخام.');
  }
  if (health.seedSkills && !health.seedSkills.ok) {
    add('warning', 'seed_skills_invalid', 'مهارات البذرة غير سليمة.');
  }
  if (health.browser?.render && !health.browser.render.available) {
    add('info', 'browser_render_unavailable',
      'تصيير المتصفح غير متاح؛ وضع الجلب الآمن يعمل.');
  }
  if (health.bridge && !health.bridge.configured) {
    add('info', 'bridge_not_configured', 'الجسر الخاص غير مفعّل.');
  }

  const warnPct = Number(env.OPS_RAM_WARN_PERCENT || 85);
  const critPct = Number(env.OPS_RAM_CRITICAL_PERCENT || 95);
  if (ram.usedPercent >= critPct) add('critical', 'ram_critical',
    `استهلاك الرام ${ram.usedPercent}% — أوقف المهام الثقيلة.`);
  else if (ram.usedPercent >= warnPct) add('warning', 'ram_high',
    `استهلاك الرام ${ram.usedPercent}%.`);

  const minRate = Number(env.OPS_MIN_SUCCESS_RATE || 80);
  for (const [name, m] of Object.entries(metrics.metrics || {})) {
    if (m.total >= 5 && m.successRate < minRate) {
      add('warning', 'tool_success_low',
        `نجاح ${name} هو ${m.successRate}% من ${m.total} محاولة.`);
    }
    if (m.latencyMs?.p95 >= 30000) {
      add('warning', 'tool_latency_high',
        `زمن ${name} p95 هو ${m.latencyMs.p95}ms.`);
    }
  }

  const counts = { critical: 0, warning: 0, info: 0 };
  for (const a of alerts) counts[a.level] += 1;
  return {
    ok: counts.critical === 0,
    status: counts.critical ? 'critical'
      : counts.warning ? 'warning' : 'healthy',
    counts, alerts, ram,
    checkedAt: new Date().toISOString(),
  };
}

export function registerOperationalAlertsRoute(app,
  { pool, requireAuth, env = process.env } = {}) {
  app.get('/api/ops/alerts', requireAuth, async (req, res) => {
    const { healthSnapshot } = await import('./healthSnapshot.js');
    const { metricsSnapshot } = await import('./metrics.js');
    const health = await healthSnapshot({ pool, env });
    const report = evaluateOperationalAlerts({
      health, metrics: metricsSnapshot(), env });
    res.status(report.ok ? 200 : 503).json(report);
  });
}
