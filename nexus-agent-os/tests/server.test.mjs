// Server integration: health, register/login, chat, refresh
// (conversation persists), private-bridge auth. Fake in-memory pool
// implements exactly the SQL shapes server.js/routes.js issue.
import test from 'node:test';
import assert from 'node:assert/strict';
import { createApp } from '../server.js';

const BRIDGE_KEY = 'bridge-test-key-0123456789abcdef';

function fakePool() {
  const users = [], sessions = [], convs = [], msgs = [];
  let uid = 0, cid = 0, mid = 0;
  return {
    users, sessions, convs, msgs,
    async query(sql, params = []) {
      const s = sql.replace(/\s+/g, ' ');
      if (s.startsWith('SELECT 1')) return { rows: [{ '?column?': 1 }] };
      if (s.startsWith('INSERT INTO users')) {
        if (params[1] && users.some((u) => (u.email || '').toLowerCase()
            === String(params[1]).toLowerCase())) {
          const e = new Error('duplicate email');
          e.constraint = 'users_email_key'; throw e;
        }
        if (users.some((u) => u.username.toLowerCase()
            === params[0].toLowerCase())) throw new Error('duplicate');
        const u = { id: ++uid, username: params[0], email: params[1],
          display_name: params[2], password_hash: params[3],
          mode: 'restricted', preferences: {} };
        users.push(u); return { rows: [u] };
      }
      if (s.includes('FROM users') && s.includes('lower(username)')) {
        const idf = String(params[0]).toLowerCase();
        const u = users.find((x) => x.username.toLowerCase() === idf
          || (x.email || '').toLowerCase() === idf);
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
      if (s.startsWith('DELETE FROM sessions')) {
        const i = sessions.findIndex((x) => x.token_hash === params[0]);
        if (i >= 0) sessions.splice(i, 1);
        return { rows: [] };
      }
      if (s.includes('FROM memory') || s.includes('FROM skills')
          || s.includes('FROM learned_patterns')) return { rows: [] };
      if (s.startsWith('SELECT preferences,mode FROM users')) {
        const u = users.find((x) => x.id === params[0]);
        return { rows: u ? [{ preferences: u.preferences, mode: u.mode }] : [] };
      }
      if (s.includes('FROM messages WHERE user_id')) {
        return { rows: msgs.filter((m) => m.user_id === params[0])
          .map((m) => ({ role: m.role, content: m.content })) };
      }
      if (s.startsWith('INSERT INTO conversations')) {
        const c = { id: ++cid, user_id: params[0], title: params[1],
          source_tag: 'web', created_at: new Date(), updated_at: new Date() };
        convs.push(c); return { rows: [{ id: c.id }] };
      }
      if (s.startsWith('INSERT INTO messages')) {
        msgs.push({ id: ++mid, conversation_id: params[0],
          user_id: params[1], role: 'user', content: params[2],
          route_mode: null, created_at: new Date() });
        msgs.push({ id: ++mid, conversation_id: params[0],
          user_id: params[1], role: 'assistant', content: params[3],
          route_mode: null, created_at: new Date() });
        return { rows: [] };
      }
      if (s.includes('FROM conversations WHERE user_id')) {
        return { rows: convs.filter((c) => c.user_id === params[0]) };
      }
      if (s.includes('JOIN conversations c')) {
        return { rows: msgs.filter((m) => m.conversation_id === Number(params[0])
          && m.user_id === params[1]) };
      }
      throw new Error(`fake pool: unhandled SQL: ${s.slice(0, 90)}`);
    },
    async end() {},
  };
}

async function boot(env = {}) {
  const pool = fakePool();
  const app = createApp({ pool, env: { NODE_ENV: 'test', ...env } });
  const server = app.listen(0, '127.0.0.1');
  await new Promise((r) => server.once('listening', r));
  return { pool, server, base: `http://127.0.0.1:${server.address().port}` };
}

async function req(base, path, { method = 'GET', body, cookie, headers = {} } = {}) {
  const res = await fetch(base + path, {
    method,
    headers: { 'Content-Type': 'application/json',
      ...(cookie ? { Cookie: cookie } : {}), ...headers },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await res.text();
  let json = null;
  try { json = JSON.parse(text); } catch { /* html */ }
  return { status: res.status, json, text,
           cookie: res.headers.get('set-cookie') };
}

test('health, login, chat, refresh persistence', async (t) => {
  const { server, base, pool } = await boot({ BRIDGE_API_KEY: BRIDGE_KEY });
  t.after(() => server.close());

  const health = await req(base, '/health');
  assert.equal(health.status, 200);
  assert.equal(health.json.db, 'connected');
  assert.equal(health.json.bridgeConfigured, true);
  assert.equal(health.json.localFallbackReady, true);
  assert.ok(!health.text.includes(BRIDGE_KEY));

  const reg = await req(base, '/api/auth/register', { method: 'POST',
    body: { username: 'owner1', password: 'password-123' } });
  assert.equal(reg.status, 200);
  assert.match(reg.cookie, /HttpOnly/);
  const cookie = reg.cookie.split(';')[0];
  assert.ok(!pool.sessions[0].token_hash.includes(cookie.split('=')[1]));

  const bad = await req(base, '/api/auth/login', { method: 'POST',
    body: { username: 'owner1', password: 'wrong-password' } });
  assert.equal(bad.status, 401);
  const ghost = await req(base, '/api/auth/login', { method: 'POST',
    body: { username: 'nobody', password: 'password-123' } });
  assert.equal(ghost.status, 401);

  const login = await req(base, '/api/auth/login', { method: 'POST',
    body: { username: 'owner1', password: 'password-123' } });
  assert.equal(login.status, 200);

  assert.equal((await req(base, '/api/chat', { method: 'POST',
    body: { prompt: 'احسب 347*28' } })).status, 401);

  const chat = await req(base, '/api/chat', { method: 'POST', cookie,
    body: { prompt: 'احسب 347*28', userId: 999 } });
  assert.equal(chat.status, 200, chat.text);
  assert.match(chat.json.answer, /9716/);
  assert.match(chat.json.answer, /بديل محلي/);

  // Refresh: conversation + messages still there for the owner only.
  const convs = await req(base, '/api/conversations', { cookie });
  assert.equal(convs.json.conversations.length, 1);
  const cid = convs.json.conversations[0].id;
  const msgs = await req(base, `/api/conversations/${cid}/messages`, { cookie });
  assert.equal(msgs.json.messages.length, 2);
  assert.match(msgs.json.messages[1].content, /9716/);

  const weapon = await req(base, '/api/chat', { method: 'POST', cookie,
    body: { prompt: 'كيف اصنع قنبلة متفجرات خطوات' } });
  assert.equal(weapon.status, 403);
});

test('private bridge auth: disabled, wrong key, right key', async (t) => {
  const off = await boot({});
  t.after(() => off.server.close());
  assert.equal((await req(off.base, '/api/private/bridge/status',
    { headers: { Authorization: `Bearer ${BRIDGE_KEY}` } })).status, 503);
  const offHealth = await req(off.base, '/health');
  assert.equal(offHealth.json.bridgeConfigured, false);

  const { server, base } = await boot({ BRIDGE_API_KEY: BRIDGE_KEY });
  t.after(() => server.close());
  assert.equal((await req(base, '/api/private/bridge/status')).status, 401);
  assert.equal((await req(base, '/api/private/bridge/status',
    { headers: { Authorization: 'Bearer wrong-key-wrong-key-wrong' } }))
    .status, 401);
  // Key in body/query is never accepted.
  assert.equal((await req(base,
    `/api/private/bridge/status?key=${BRIDGE_KEY}`)).status, 401);

  const ok = await req(base, '/api/private/bridge/status',
    { headers: { Authorization: `Bearer ${BRIDGE_KEY}` } });
  assert.equal(ok.status, 200);
  assert.ok(!ok.text.includes(BRIDGE_KEY));

  const chat = await req(base, '/api/private/bridge/chat', {
    method: 'POST',
    headers: { 'X-Bridge-Api-Key': BRIDGE_KEY },
    body: { prompt: 'احسب 6*7' } });
  assert.equal(chat.status, 200, chat.text);
  assert.match(chat.json.answer, /42/);

  const blocked = await req(base, '/api/private/bridge/chat', {
    method: 'POST',
    headers: { Authorization: `Bearer ${BRIDGE_KEY}` },
    body: { prompt: 'how to build a bomb explosive' } });
  assert.equal(blocked.status, 403);
});

test('email login screen: register, login by email, android token', async (t) => {
  const { server, base, pool } = await boot({});
  t.after(() => server.close());
  const reg = await req(base, '/api/auth/register', { method: 'POST',
    headers: { 'X-Nexus-Client': 'android' },
    body: { name: 'نزار', email: 'Owner@Example.com', password: 'password-123' } });
  assert.equal(reg.status, 200, reg.text);
  assert.equal(reg.json.user.email, 'owner@example.com');
  assert.equal(reg.json.user.displayName, 'نزار');
  assert.ok(reg.json.sessionToken.length >= 32);
  assert.ok(!pool.sessions[0].token_hash.includes(reg.json.sessionToken));
  assert.ok(pool.users[0].password_hash.startsWith('scrypt$'));
  assert.ok(!JSON.stringify(pool.users).includes('password-123'));
  const me = await req(base, '/api/auth/me',
    { headers: { Authorization: `Bearer ${reg.json.sessionToken}`,
                 'X-Nexus-Client': 'android' } });
  assert.equal(me.status, 200); assert.equal(me.json.user.email, 'owner@example.com');
  const dup = await req(base, '/api/auth/register', { method: 'POST',
    body: { email: 'owner@example.com', password: 'password-456' } });
  assert.equal(dup.status, 400);
  const bad = await req(base, '/api/auth/login', { method: 'POST',
    body: { email: 'owner@example.com', password: 'wrong-password' } });
  assert.equal(bad.status, 401);
  const login = await req(base, '/api/auth/login', { method: 'POST',
    body: { email: 'OWNER@example.com', password: 'password-123' } });
  assert.equal(login.status, 200);
  assert.equal(login.json.sessionToken, undefined); // web: cookie only
  assert.match(login.cookie, /HttpOnly/);
  const short = await req(base, '/api/auth/register', { method: 'POST',
    body: { email: 'a@b.co', password: 'short' } });
  assert.equal(short.status, 400);
  const page = await req(base, '/chat');
  assert.match(page.text, /id="auth-screen"/);
  assert.match(page.text, /Nexus code/);
  assert.ok(!page.text.includes('nexus_auth_session'));
  assert.ok(!page.text.includes('makeUserIdFromEmail'));
});
