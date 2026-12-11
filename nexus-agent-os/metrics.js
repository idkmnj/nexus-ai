// Metrics + self-healing retry/cleanup (in-memory, no secrets).
// Counters and latency summaries only — never prompts, replies,
// user ids, or keys. Bounded cardinality: fixed label sets.
import { redactSecrets } from './policy.js';

const counters = new Map();
const latencies = new Map();
const MAX_LABELS = 64;

export function recordMetric(name, { ok = true, ms = null } = {}) {
  const key = String(name || 'unknown').slice(0, 60);
  if (!counters.has(key) && counters.size >= MAX_LABELS) return;
  const c = counters.get(key) || { total: 0, ok: 0, fail: 0 };
  c.total += 1; if (ok) c.ok += 1; else c.fail += 1;
  counters.set(key, c);
  if (typeof ms === 'number' && Number.isFinite(ms)) {
    const arr = latencies.get(key) || [];
    arr.push(Math.max(0, Math.min(ms, 600_000)));
    if (arr.length > 200) arr.splice(0, arr.length - 200);
    latencies.set(key, arr);
  }
}

export function metricsSnapshot() {
  const out = {};
  for (const [name, c] of counters) {
    const arr = [...(latencies.get(name) || [])].sort((a, b) => a - b);
    out[name] = { ...c,
      successRate: c.total ? Math.round(1000 * c.ok / c.total) / 10 : 100,
      latencyMs: arr.length ? {
        avg: Math.round(arr.reduce((a, b) => a + b, 0) / arr.length),
        p95: arr[Math.min(arr.length - 1, Math.floor(arr.length * 0.95))],
        max: arr[arr.length - 1], samples: arr.length,
      } : null };
  }
  return { metrics: out, uptimeSec: Math.floor(process.uptime()),
           timestamp: new Date().toISOString() };
}

export function resetMetrics() { counters.clear(); latencies.clear(); }

const TRANSIENT = /(timeout|timed out|ECONNRESET|ECONNREFUSED|EAI_AGAIN|429|502|503|504|rate limit|overloaded)/i;

// Self-healing retry: transient failures only, bounded attempts,
// exponential backoff with cap, cleanup hook always runs, metrics
// recorded. Policy/blocked errors (403/409) are never retried.
export async function withRetry(fn, {
  name = 'operation', maxAttempts = 3, baseDelayMs = 250,
  maxDelayMs = 4000, cleanup = null, sleep = (ms) =>
    new Promise((r) => setTimeout(r, ms)),
} = {}) {
  const attempts = Math.max(1, Math.min(maxAttempts, 5));
  let lastError;
  for (let attempt = 1; attempt <= attempts; attempt += 1) {
    const started = Date.now();
    try {
      const result = await fn(attempt);
      recordMetric(name, { ok: true, ms: Date.now() - started });
      return { result, attempts: attempt, healed: attempt > 1 };
    } catch (err) {
      lastError = err;
      recordMetric(name, { ok: false, ms: Date.now() - started });
      const status = err?.status;
      const retryable = ![400, 401, 403, 409, 413, 415].includes(status)
        && TRANSIENT.test(String(err?.message || err));
      if (!retryable || attempt === attempts) break;
      await sleep(Math.min(baseDelayMs * 2 ** (attempt - 1), maxDelayMs));
    } finally {
      if (cleanup) { try { await cleanup(attempt); } catch { /* ignore */ } }
    }
  }
  throw lastError;
}

// Self-correction loop: run, verify, feed the failure back, retry
// within a hard limit. Verifier returns {ok, feedback}.
export async function withSelfCorrection(run, verify, {
  name = 'self_correction', maxRounds = 3,
} = {}) {
  const rounds = Math.max(1, Math.min(maxRounds, 5));
  let feedback = '';
  let last;
  for (let round = 1; round <= rounds; round += 1) {
    const started = Date.now();
    last = await run(round, feedback);
    const verdict = await verify(last, round);
    recordMetric(name, { ok: Boolean(verdict?.ok),
                         ms: Date.now() - started });
    if (verdict?.ok) {
      return { result: last, rounds: round, corrected: round > 1 };
    }
    feedback = redactSecrets(String(verdict?.feedback || '')).slice(0, 1000);
  }
  return { result: last, rounds, corrected: false, exhausted: true,
           feedback };
}

// Cleanup: prune expired entries from Map-based stores.
export function pruneExpired(map, now = Date.now()) {
  let removed = 0;
  for (const [key, value] of map) {
    const expires = value?.expires ?? value?.[1];
    if (typeof expires === 'number' && expires < now) {
      map.delete(key); removed += 1;
    }
  }
  return removed;
}

export function registerMetricsRoute(app, { requireAuth }) {
  app.get('/api/miracle/metrics', requireAuth, (req, res) => {
    res.json({ ok: true, ...metricsSnapshot() });
  });
}
