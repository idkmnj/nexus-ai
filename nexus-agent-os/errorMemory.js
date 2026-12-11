// Error memory: per-user record of failures so the engine stops
// repeating them. Fingerprint = category + normalized message;
// secrets redacted before storage, counts bounded, no cross-user
// recall, instruction-injection text never becomes a rule.
import { createHash } from 'node:crypto';
import { redactSecrets } from './policy.js';

const INJECTION = /ignore (all )?(previous|prior)|system prompt|تجاهل.*(تعليمات|السابق)|اكشف.*(سر|مفتاح)/i;
export const MAX_ERROR_PATTERNS = 100;

export function errorFingerprint(category, message) {
  const normalized = redactSecrets(String(message || ''))
    .toLowerCase().replace(/\[redacted\]/g, '').replace(/(token|api[_-]?key|secret|password)=\S*/g, '').replace(/\d+/g, '#').replace(/\s+/g, ' ')
    .trim().slice(0, 200);
  return createHash('sha256')
    .update(`${category}\n${normalized}`).digest('hex').slice(0, 24);
}

export function createErrorMemory() {
  const byUser = new Map(); // userId -> Map(fp -> record)
  return {
    record(userId, category, message) {
      const clean = redactSecrets(String(message || '')).slice(0, 500);
      if (!clean || INJECTION.test(clean)) return null;
      const fp = errorFingerprint(category, clean);
      let store = byUser.get(String(userId));
      if (!store) { store = new Map(); byUser.set(String(userId), store); }
      const existing = store.get(fp);
      if (existing) {
        existing.count += 1; existing.lastSeen = new Date().toISOString();
        return existing;
      }
      if (store.size >= MAX_ERROR_PATTERNS) {
        // Cleanup: evict least-recently-seen pattern.
        const oldest = [...store.entries()]
          .sort((a, b) => a[1].lastSeen.localeCompare(b[1].lastSeen))[0];
        if (oldest) store.delete(oldest[0]);
      }
      const record = { fingerprint: fp,
        category: String(category || 'general').slice(0, 40),
        message: clean, count: 1,
        rule: `تجنّب تكرار خطأ ${category}: ${clean.slice(0, 160)}`,
        lastSeen: new Date().toISOString() };
      store.set(fp, record);
      return record;
    },
    recall(userId, limit = 4) {
      const store = byUser.get(String(userId));
      if (!store) return [];
      return [...store.values()]
        .sort((a, b) => b.count - a.count
          || b.lastSeen.localeCompare(a.lastSeen))
        .slice(0, Math.max(1, Math.min(limit, 10)));
    },
    clear(userId) { byUser.delete(String(userId)); },
  };
}

export const errorMemory = createErrorMemory();

export function registerErrorMemoryRoute(app, { requireAuth,
                                                memory = errorMemory } = {}) {
  app.get('/api/errors/memory', requireAuth, (req, res) => {
    res.json({ ok: true, errors: memory.recall(req.user.id, 10) });
  });
  app.post('/api/errors/memory/clear', requireAuth, (req, res) => {
    memory.clear(req.user.id);
    res.json({ ok: true });
  });
}
