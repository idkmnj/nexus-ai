// Job budget + temp-artifact cleanup.
//
// Cleanup is deliberately NOT cwd-based (the supplied draft deleted
// from the project root): the caller must pass the authenticated
// user's own workspace directory, and every deletion is confined to
// it — sub-path escape and symlinks are rejected/skipped, only
// regular files with an allowlisted temp prefix are removed, and
// the count is bounded. Identity never comes from a request body.
import { existsSync } from 'node:fs';
import { lstat, mkdir, readdir, realpath, unlink } from 'node:fs/promises';
import path from 'node:path';
import { redactSecrets } from './policy.js';

export const DEFAULT_JOB_TIMEOUT_MS = 45_000;
export const DEFAULT_TEMP_PREFIXES = ['tmp_', 'test_',
                                      'workspace_summary_'];
const PREFIX_RE = /^[A-Za-z0-9][A-Za-z0-9_-]{0,39}_$/;

export function createJobBudget({ maxDurationMs = DEFAULT_JOB_TIMEOUT_MS,
                                  maxSteps = 12, now = Date.now } = {}) {
  const startedAt = now();
  const duration = Math.min(
    Math.max(Number(maxDurationMs) || DEFAULT_JOB_TIMEOUT_MS, 5_000),
    120_000);
  const deadline = startedAt + duration;
  const safeMaxSteps = Math.min(Math.max(Number(maxSteps) || 12, 1), 20);
  let stepsUsed = 0;
  return {
    startedAt,
    deadline,
    maxDurationMs: duration,
    maxSteps: safeMaxSteps,
    remainingMs() { return Math.max(0, deadline - now()); },
    isExpired() { return now() >= deadline; },
    elapsedMs() { return Math.max(0, now() - startedAt); },
    stepsUsed() { return stepsUsed; },
    // Consume one step; false when the step or time budget is spent.
    consumeStep() {
      if (stepsUsed >= safeMaxSteps || now() >= deadline) return false;
      stepsUsed += 1;
      return true;
    },
    snapshot() {
      return { elapsedMs: this.elapsedMs(),
               remainingMs: this.remainingMs(),
               maxDurationMs: duration, stepsUsed,
               maxSteps: safeMaxSteps, expired: this.isExpired() };
    },
  };
}

function safePrefixes(prefixes) {
  const list = Array.isArray(prefixes) && prefixes.length
    ? prefixes : DEFAULT_TEMP_PREFIXES;
  // A prefix must end in "_" and contain no path/dot characters, so
  // it can never match ".env", "..", or a whole directory name.
  return [...new Set(list.map(String).filter((p) => PREFIX_RE.test(p)))];
}

// root: the authenticated user's workspace dir (from userWorkspace()).
// subPath: optional folder inside it. Top level only, bounded.
export async function cleanupTempArtifacts(root, {
  subPath = '.', prefixes = DEFAULT_TEMP_PREFIXES,
  maxRemove = 200, budget = createJobBudget(),
} = {}) {
  if (!root || !path.isAbsolute(String(root))) {
    return { ok: false, error: 'workspace root required' };
  }
  const allowed = safePrefixes(prefixes);
  if (!allowed.length) return { ok: false, error: 'no valid prefixes' };
  const cap = Math.min(Math.max(Number(maxRemove) || 200, 1), 500);
  try {
    await mkdir(root, { recursive: true, mode: 0o700 });
    const rootReal = await realpath(root);
    const target = path.resolve(rootReal, String(subPath || '.'));
    if (target !== rootReal && !target.startsWith(rootReal + path.sep)) {
      return { ok: false, error: 'مسار التنظيف خارج مساحة المستخدم.' };
    }
    let probe = target;
    while (!existsSync(probe) && probe !== rootReal) {
      probe = path.dirname(probe);
    }
    const probeReal = await realpath(probe);
    if (probeReal !== rootReal
        && !probeReal.startsWith(rootReal + path.sep)) {
      return { ok: false, error: 'مسار التنظيف خارج مساحة المستخدم.' };
    }
    if (!existsSync(target)) {
      return { ok: true, removedCount: 0, removedItems: [],
               skipped: 0, truncated: false, budget: budget.snapshot() };
    }
    const dirReal = await realpath(target);
    if (dirReal !== rootReal && !dirReal.startsWith(rootReal + path.sep)) {
      return { ok: false, error: 'مسار التنظيف خارج مساحة المستخدم.' };
    }
    const removedItems = [];
    let skipped = 0;
    let truncated = false;
    for (const entry of await readdir(dirReal, { withFileTypes: true })) {
      if (!allowed.some((p) => entry.name.startsWith(p))) continue;
      if (removedItems.length >= cap || budget.isExpired()) {
        truncated = true;
        break;
      }
      // Symlinks and directories are never followed or removed.
      if (entry.isSymbolicLink() || !entry.isFile()) { skipped += 1; continue; }
      const full = path.join(dirReal, entry.name);
      const info = await lstat(full).catch(() => null);
      if (!info || !info.isFile() || info.isSymbolicLink()) {
        skipped += 1;
        continue;
      }
      await unlink(full);
      removedItems.push(redactSecrets(
        path.relative(rootReal, full).replace(/\\/g, '/')));
    }
    return { ok: true, removedCount: removedItems.length, removedItems,
             skipped, truncated, budget: budget.snapshot() };
  } catch (err) {
    return { ok: false,
             error: redactSecrets(String(err?.message || err)).slice(0, 300) };
  }
}

// Per-user job audit: bounded ring, metadata only — never prompts,
// replies, file contents, or secrets. Keyed by authenticated id.
export const MAX_AUDIT_PER_USER = 100;
export function createJobAudit() {
  const byUser = new Map();
  return {
    record(userId, entry = {}) {
      const id = String(userId || '');
      if (!id) return null;
      const clean = {
        type: String(entry.type || 'job').slice(0, 40),
        status: String(entry.status || 'ok').slice(0, 40),
        stepsUsed: Number(entry.stepsUsed) || 0,
        elapsedMs: Number(entry.elapsedMs) || 0,
        removedCount: Number(entry.removedCount) || 0,
        at: new Date().toISOString(),
      };
      const list = byUser.get(id) || [];
      list.push(clean);
      if (list.length > MAX_AUDIT_PER_USER) {
        list.splice(0, list.length - MAX_AUDIT_PER_USER);
      }
      byUser.set(id, list);
      return clean;
    },
    list(userId, limit = 50) {
      const list = byUser.get(String(userId || '')) || [];
      return list.slice(-Math.max(1, Math.min(limit, MAX_AUDIT_PER_USER)))
        .reverse();
    },
    clear(userId) { byUser.delete(String(userId || '')); },
  };
}
export const jobAudit = createJobAudit();
