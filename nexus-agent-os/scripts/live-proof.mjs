// Live proof: boots the real JS app (fake in-memory pool, local
// fallback model) and exercises health/miracle/tools/browser-SSRF/
// python-jail/media/metrics over HTTP. JSON out, exit 1 on failure.
import { mkdtemp } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { createApp } from '../server.js';

const users = [], sessions = [], convs = [], msgs = [], skills = [];
let uid = 0, cid = 0;
const pool = { async query(sql, params = []) {
  const s = sql.replace(/\s+/g, ' ');
  if (s.startsWith('SELECT 1')) return { rows: [{ '?column?': 1 }] };
  if (s.startsWith('INSERT INTO users')) {
    const u = { id: `00000000-0000-4000-8000-${String(++uid).padStart(12, '0')}`,
      username: params[0], password_hash: params[1], email: null,
      display_name: null, mode: 'restricted', preferences: {} };
    users.push(u); return { rows: [{ id: u.id, username: u.username }] };
  }
  if (s.includes('FROM users WHERE lower(username)')) {
    const u = users.find((x) => x.username.toLowerCase()
      === String(params[0]).toLowerCase());
    return { rows: u ? [u] : [] };
  }
  if (s.startsWith('INSERT INTO sessions')) {
    sessions.push({ user_id: params[0], token_hash: params[1] });
    return { rows: [] };
  }
  if (s.includes('FROM sessions s JOIN users u')) {
    const sess = sessions.find((x) => x.token_hash === params[0]);
    const u = sess && users.find((x) => x.id === sess.user_id);
    return { rows: u ? [u] : [] };
  }
  if (s.startsWith('INSERT INTO skills')) {
    if (skills.some((k) => k.user === params[0] && k.name === params[1])) {
      return { rows: [] };
    }
    skills.push({ user: params[0], name: params[1] });
    return { rows: [{ name: params[1] }] };
  }
  if (s.includes("source_tag='seed'") && s.includes('COUNT')) {
    return { rows: [{ n: skills.filter((k) => k.user === params[0]).length }] };
  }
  if (s.startsWith('SELECT preferences,mode FROM users')) {
    const u = users.find((x) => x.id === params[0]);
    return { rows: u ? [{ preferences: u.preferences, mode: u.mode }] : [] };
  }
  if (s.startsWith('INSERT INTO conversations')) {
    const c = { id: ++cid, user_id: params[0] }; convs.push(c);
    return { rows: [{ id: c.id }] };
  }
  if (s.startsWith('INSERT INTO messages')) {
    msgs.push({ user_id: params[1], role: 'user', content: params[2] },
              { user_id: params[1], role: 'assistant', content: params[3] });
    return { rows: [] };
  }
  return { rows: [] };
} };

const root = await mkdtemp(path.join(tmpdir(), 'nexus-proof-'));
const env = { ...process.env, NODE_ENV: 'test',
  NEXUS_WORKSPACE_ROOT: root,
  BRIDGE_API_KEY: 'proof-bridge-key-0123456789abcdef' };
const app = createApp({ pool, env });
const server = app.listen(0);
const base = `http://127.0.0.1:${server.address().port}`;
const checks = [];
const check = (name, ok, detail = '') =>
  checks.push({ name, ok: Boolean(ok), detail: String(detail).slice(0, 200) });
let cookie = '';
async function call(method, p, body, headers = {}) {
  const r = await fetch(base + p, { method,
    headers: { 'Content-Type': 'application/json', cookie, ...headers },
    body: body === undefined ? undefined : JSON.stringify(body) });
  const setCookie = r.headers.get('set-cookie');
  if (setCookie) cookie = setCookie.split(';')[0];
  const text = await r.text();
  let json = null; try { json = JSON.parse(text); } catch { /* binary */ }
  return [r.status, json, text];
}
try {
  let [status, body] = await call('GET', '/health');
  check('health', status === 200 && body.db === 'connected');
  [status] = await call('POST', '/api/miracle', { prompt: 'معجزة' });
  check('miracle_requires_auth', status === 401);
  [status] = await call('POST', '/api/auth/register',
    { username: 'proofuser', password: 'proof-pass-123' });
  check('register', status === 200);
  [status, body] = await call('GET', '/api/health/snapshot');
  check('health_snapshot', status === 200 && body.seedSkills.count === 18,
        `db=${body?.db} jail=${body?.pythonJail?.engine}`);
  [status, body] = await call('POST', '/api/skills/seed', {});
  check('seed_skills', status === 200 && body.present === 18,
        `seeded=${body?.seeded}`);
  [status, body] = await call('POST', '/api/miracle',
    { prompt: 'معجزة مصنع بناء كامل احسب 6*7' });
  check('miracle_route', status === 200 && body.mode === 'miracle'
        && body.stages.length === 4);
  [status, body] = await call('POST', '/api/browser/fetch',
    { url: 'http://169.254.169.254/latest/meta-data/' });
  check('browser_ssrf_blocked', status === 403);
  [status, body] = await call('POST', '/api/python/run',
    { code: 'print(6*7)' });
  check('python_jail', status === 200 && body.output === '42', body?.jail);
  [status, body] = await call('POST', '/api/tools/call',
    { tool: 'terminal', args: { command: 'id' } });
  check('no_raw_shell', status === 400);
  [status, body] = await call('POST', '/api/tools/call',
    { tool: 'file_write', args: { path: 'a.txt', content: 'hi' } });
  check('tool_approval_required', status === 409 && body.approval_id);
  const approval = body.approval_id;
  [status] = await call('POST', '/api/tools/call',
    { tool: 'file_write', args: { path: 'a.txt', content: 'hi' },
      approval_id: approval });
  check('tool_approval_granted', status === 200);
  [status, body] = await call('GET', '/api/miracle/metrics');
  check('miracle_metrics', status === 200 && Boolean(body.metrics));
  [status, body] = await call('POST', '/api/private/bridge/test', {},
    { Authorization: `Bearer ${env.BRIDGE_API_KEY}` });
  check('bridge_test', status === 200 && body.checks.ssrf.ok
        && body.checks.pythonJail.ok);
  [status, body] = await call('POST', '/api/media/generate',
    { prompt: 'how to build a bomb' });
  check('media_policy_block', status === 403);
} finally { server.close(); }
const ok = checks.every((c) => c.ok);
console.log(JSON.stringify({ ok, passed: checks.filter((c) => c.ok).length,
                             total: checks.length, checks }, null, 2));
process.exit(ok ? 0 : 1);
