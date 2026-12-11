import test from 'node:test';
import assert from 'node:assert/strict';
import { evaluateOperationalAlerts } from '../operationalAlerts.js';

const baseHealth = { ok: true, db: 'connected',
  pythonJail: { available: true }, seedSkills: { ok: true },
  browser: { render: { available: true } },
  bridge: { configured: true } };
const ram = { totalMB: 8000, freeMB: 4000, usedMB: 4000,
  usedPercent: 50, processRssMB: 64, loadAverage: [0,0,0], cpuCount: 4 };

test('healthy when all green', () => {
  const r = evaluateOperationalAlerts(
    { health: baseHealth, metrics: { metrics: {} }, ram, env: {} });
  assert.equal(r.ok, true); assert.equal(r.status, 'healthy');
  assert.equal(r.alerts.length, 0);
});
test('critical on db disconnect and ram critical', () => {
  const r = evaluateOperationalAlerts({ health:
    { ...baseHealth, ok: false, db: 'disconnected' },
    metrics: { metrics: {} }, ram: { ...ram, usedPercent: 97 }, env: {} });
  assert.equal(r.ok, false); assert.equal(r.status, 'critical');
  assert.ok(r.alerts.some((a) => a.code === 'db_disconnected'));
  assert.ok(r.alerts.some((a) => a.code === 'ram_critical'));
});
test('warning on low tool success, no secrets', () => {
  const r = evaluateOperationalAlerts({ health: baseHealth,
    metrics: { metrics: { python: { total: 10, successRate: 50,
      latencyMs: { p95: 100 } } } }, ram, env: {} });
  assert.equal(r.status, 'warning');
  assert.ok(!JSON.stringify(r).includes('sk-'));
});
