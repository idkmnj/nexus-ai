// Workspace hands — per-user sandbox tools, NO raw shell.
//
// Every call is scoped to the authenticated user's own directory
// (<root>/<userId>/, userId from the session only, never the body).
// Paths are resolved and must stay inside that directory (symlink
// escapes rejected via realpath on the parent chain). Tools are a
// fixed whitelist — there is no terminal/shell/exec tool at all;
// code runs only through the bubblewrap Python jail, and web access
// only through the SSRF-safe browser.
import { createHash, randomUUID } from 'node:crypto';
import { existsSync } from 'node:fs';
import { mkdir, readdir, readFile, realpath, rm, stat, writeFile }
  from 'node:fs/promises';
import path from 'node:path';
import { redactSecrets } from './policy.js';
import { runSafePython } from './safePython.js';
import { safeBrowse } from './safeBrowser.js';
import { pruneExpired } from './metrics.js';
import { cleanupTempArtifacts, createJobBudget, jobAudit }
  from './jobBudget.js';

export const TOOL_NAMES = [
  'calculator', 'file_list', 'file_read', 'file_write', 'file_delete',
  'code_search', 'python_run', 'browser_fetch',
];

export function workspaceRoot(env = process.env) {
  return path.resolve(env.NEXUS_WORKSPACE_ROOT
    || path.join(process.cwd(), 'workspaces'));
}

// Directory name is a hash of the auth id: no path injection through
// a crafted id, and ids are not enumerable from the filesystem.
export function userWorkspace(userId, env = process.env) {
  const id = String(userId || '');
  if (!id) throw Object.assign(new Error('unauthorized'), { status: 401 });
  const name = createHash('sha256').update(id).digest('hex').slice(0, 32);
  return path.join(workspaceRoot(env), name);
}

async function safeResolve(userId, rel, env) {
  const root = userWorkspace(userId, env);
  await mkdir(root, { recursive: true, mode: 0o700 });
  const rootReal = await realpath(root);
  const target = path.resolve(rootReal, String(rel || '.'));
  if (target !== rootReal && !target.startsWith(rootReal + path.sep)) {
    throw Object.assign(new Error('path escapes workspace'), { status: 403 });
  }
  // Symlink check: nearest existing ancestor must stay inside.
  let probe = target;
  while (!existsSync(probe) && probe !== rootReal) probe = path.dirname(probe);
  const probeReal = await realpath(probe);
  if (probeReal !== rootReal && !probeReal.startsWith(rootReal + path.sep)) {
    throw Object.assign(new Error('path escapes workspace (symlink)'),
                        { status: 403 });
  }
  return { root: rootReal, target };
}

function calculator(expression) {
  const expr = String(expression || '').trim();
  if (!/^[\d\s.+\-*/()x×÷%]+$/.test(expr) || expr.length > 200) {
    throw Object.assign(new Error('unsupported expression'), { status: 400 });
  }
  // Tokenize + shunting-yard: no eval, no Function constructor.
  const tokens = expr.replace(/[x×]/gi, '*').replace(/÷/g, '/')
    .match(/\d+(?:\.\d+)?|[+\-*/()%]/g) || [];
  let pos = 0;
  const peek = () => tokens[pos];
  function parseExpr() {
    let v = parseTerm();
    while (peek() === '+' || peek() === '-') {
      const op = tokens[pos++]; const r = parseTerm();
      v = op === '+' ? v + r : v - r;
    }
    return v;
  }
  function parseTerm() {
    let v = parseFactor();
    while (['*', '/', '%'].includes(peek())) {
      const op = tokens[pos++]; const r = parseFactor();
      if ((op === '/' || op === '%') && r === 0) {
        throw Object.assign(new Error('division by zero'), { status: 400 });
      }
      v = op === '*' ? v * r : op === '/' ? v / r : v % r;
    }
    return v;
  }
  function parseFactor() {
    const t = tokens[pos++];
    if (t === '(') { const v = parseExpr(); if (tokens[pos++] !== ')') {
      throw Object.assign(new Error('bad expression'), { status: 400 }); }
      return v; }
    if (t === '-') return -parseFactor();
    if (t === '+') return parseFactor();
    const n = Number(t);
    if (!Number.isFinite(n)) {
      throw Object.assign(new Error('bad expression'), { status: 400 });
    }
    return n;
  }
  const value = parseExpr();
  if (pos !== tokens.length || !Number.isFinite(value)) {
    throw Object.assign(new Error('bad expression'), { status: 400 });
  }
  return { expression: expr, value };
}

export async function callWorkspaceTool(userId, tool, args = {}, {
  env = process.env, browseImpl = safeBrowse, pythonImpl = runSafePython,
} = {}) {
  if (!TOOL_NAMES.includes(tool)) {
    // Includes terminal/shell/exec: refused by design, no raw shell.
    throw Object.assign(
      new Error(`unknown tool: ${redactSecrets(String(tool)).slice(0, 60)}`),
      { status: 400 });
  }
  switch (tool) {
    case 'calculator':
      return calculator(args.expression);
    case 'file_list': {
      const { root, target } = await safeResolve(userId, args.path, env);
      const entries = await readdir(target, { withFileTypes: true });
      return { path: path.relative(root, target) || '.',
               entries: entries.slice(0, 200).map((e) => ({
                 name: e.name, type: e.isDirectory() ? 'dir' : 'file' })) };
    }
    case 'file_read': {
      const { target } = await safeResolve(userId, args.path, env);
      const info = await stat(target);
      if (!info.isFile() || info.size > 200_000) {
        throw Object.assign(new Error('not a readable file (<=200KB)'),
                            { status: 400 });
      }
      return { path: String(args.path),
               content: redactSecrets(await readFile(target, 'utf8')) };
    }
    case 'file_write': {
      const content = String(args.content ?? '');
      if (content.length > 200_000) {
        throw Object.assign(new Error('content too large'), { status: 413 });
      }
      const { target } = await safeResolve(userId, args.path, env);
      await mkdir(path.dirname(target), { recursive: true });
      await writeFile(target, content, { mode: 0o600 });
      return { ok: true, path: String(args.path), bytes: content.length };
    }
    case 'file_delete': {
      const { root, target } = await safeResolve(userId, args.path, env);
      if (target === root) {
        throw Object.assign(new Error('refusing to delete workspace root'),
                            { status: 400 });
      }
      const info = await stat(target);
      if (!info.isFile()) {
        throw Object.assign(new Error('files only'), { status: 400 });
      }
      await rm(target);
      return { ok: true, deleted: String(args.path) };
    }
    case 'code_search': {
      const pattern = String(args.pattern || '').slice(0, 200);
      if (!pattern) {
        throw Object.assign(new Error('pattern required'), { status: 400 });
      }
      const { root } = await safeResolve(userId, '.', env);
      const hits = [];
      async function walk(dir, depth) {
        if (depth > 6 || hits.length >= 100) return;
        for (const e of await readdir(dir, { withFileTypes: true })) {
          if (hits.length >= 100) return;
          const full = path.join(dir, e.name);
          if (e.isDirectory()) await walk(full, depth + 1);
          else if (e.isFile()) {
            const info = await stat(full).catch(() => null);
            if (!info || info.size > 200_000) continue;
            const text = await readFile(full, 'utf8').catch(() => '');
            text.split('\n').forEach((line, i) => {
              if (line.includes(pattern) && hits.length < 100) {
                hits.push({ file: path.relative(root, full), line: i + 1,
                            text: redactSecrets(line.trim()).slice(0, 200) });
              }
            });
          }
        }
      }
      await walk(root, 0);
      return { pattern, hits };
    }
    case 'python_run': {
      const { root } = await safeResolve(userId, '.', env);
      return pythonImpl({ code: args.code, workDir: root,
                          timeoutMs: args.timeoutMs, env });
    }
    case 'browser_fetch':
      return browseImpl(String(args.url || ''),
                        { mode: args.mode === 'render' ? 'render' : 'fetch',
                          env });
    default:
      throw Object.assign(new Error('unknown tool'), { status: 400 });
  }
}

// POST /api/tools/call {tool,args} + GET /api/tools — session auth,
// per-user rate limit, identity from req.user.id only.
// Miracle-execution approvals: sensitive tools (write/delete/python)
// need a one-time approval bound to user+tool+args-hash, 10 minutes,
// isolated per user — another user's approval never works, and the
// same approval cannot be replayed or reused for different args.
export const APPROVAL_TOOLS = new Set(['file_write', 'file_delete', 'python_run']);
export function createApprovalStore(ttlMs = 600_000) {
  const pending = new Map();
  const fingerprint = (userId, tool, args) => createHash('sha256')
    .update(`${userId}\n${tool}\n${JSON.stringify(args || {})}`).digest('hex');
  return {
    issue(userId, tool, args) {
      pruneExpired(pending); // cleanup: expired approvals never linger
      const id = randomUUID();
      pending.set(id, { fp: fingerprint(userId, tool, args),
                        expires: Date.now() + ttlMs });
      return id;
    },
    consume(id, userId, tool, args) {
      const entry = pending.get(String(id || ''));
      if (!entry) return false;
      pending.delete(String(id)); // one-time, win or lose
      return entry.expires > Date.now()
        && entry.fp === fingerprint(userId, tool, args);
    },
  };
}

export function registerToolsRoute(app, { requireAuth, env = process.env,
                                           toolImpl = callWorkspaceTool,
                                           approvals = createApprovalStore() } = {}) {
  const hits = new Map();
  const limited = (key) => {
    const now = Date.now();
    const recent = (hits.get(key) || []).filter((t) => now - t < 60_000);
    if (recent.length >= 60) return true;
    recent.push(now); hits.set(key, recent); return false;
  };
  app.get('/api/tools', requireAuth, (req, res) => res.json({
    ok: true, tools: TOOL_NAMES, shell: false,
    note: 'per-user sandbox; no raw shell',
  }));
  // Temp cleanup: only the session user's own workspace, only
  // allowlisted temp prefixes, one-time approval (bulk delete).
  // Body userId/user_id/prefixes are never read.
  app.post('/api/tools/cleanup', requireAuth, async (req, res) => {
    if (limited(String(req.user.id))) {
      return res.status(429).json({ ok: false, error: 'rate limited' });
    }
    const args = { path: String(req.body?.path || '.').slice(0, 200) };
    if (!approvals.consume(req.body?.approval_id, req.user.id,
                           'cleanup_temp', args)) {
      return res.status(409).json({
        ok: false, approval_required: true,
        approval_id: approvals.issue(req.user.id, 'cleanup_temp', args),
        tool: 'cleanup_temp', expires_in_sec: 600,
        message: 'راجع شخص خبير رجاءً قبل تنفيذ هذا الأمر — أعد الإرسال بنفس approval_id للتأكيد' });
    }
    const result = await cleanupTempArtifacts(
      userWorkspace(req.user.id, env),
      { subPath: args.path, budget: createJobBudget() });
    jobAudit.record(req.user.id, { type: 'cleanup_temp',
      status: result.ok ? 'ok' : 'error',
      removedCount: result.removedCount || 0,
      elapsedMs: result.budget?.elapsedMs || 0 });
    return res.status(result.ok ? 200 : 400).json(result);
  });
  app.get('/api/tools/audit', requireAuth, (req, res) => res.json({
    ok: true, audit: jobAudit.list(req.user.id, 50) }));
  app.post('/api/tools/audit/clear', requireAuth, (req, res) => {
    jobAudit.clear(req.user.id);
    return res.json({ ok: true });
  });
  app.post('/api/tools/call', requireAuth, async (req, res) => {
    if (limited(String(req.user.id))) {
      return res.status(429).json({ ok: false, error: 'rate limited' });
    }
    const tool = String(req.body?.tool || '');
    const args = req.body?.args || {};
    if (APPROVAL_TOOLS.has(tool)
        && !approvals.consume(req.body?.approval_id, req.user.id, tool, args)) {
      return res.status(409).json({
        ok: false, approval_required: true,
        approval_id: approvals.issue(req.user.id, tool, args),
        tool, expires_in_sec: 600,
        message: 'راجع شخص خبير رجاءً قبل تنفيذ هذا الأمر — أعد الإرسال بنفس approval_id للتأكيد' });
    }
    try {
      const result = await toolImpl(req.user.id, tool, args, { env });
      return res.json({ ok: true, tool: req.body.tool, result });
    } catch (err) {
      return res.status(err.status || 500).json({
        ok: false,
        error: redactSecrets(String(err.message || err)).slice(0, 400) });
    }
  });
}
