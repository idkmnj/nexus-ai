// Password hashing (scrypt, memory-hard) + session-token hashing.
// Store only the returned record / token hash in the DB (schema.sql
// password_hash / session token_hash columns) — never plaintext.
import { randomBytes, scrypt, createHash, timingSafeEqual } from 'node:crypto';
import { promisify } from 'node:util';

const scryptAsync = promisify(scrypt);
const PARAMS = { N: 32768, r: 8, p: 1, maxmem: 64 * 1024 * 1024 };
const KEYLEN = 32;

export async function hashPassword(password) {
  const salt = randomBytes(16);
  const digest = await scryptAsync(String(password), salt, KEYLEN, PARAMS);
  return ['scrypt', PARAMS.N, PARAMS.r, PARAMS.p,
    salt.toString('hex'), digest.toString('hex')].join('$');
}

export async function verifyPassword(password, stored) {
  const parts = String(stored || '').split('$');
  if (parts.length !== 6 || parts[0] !== 'scrypt') return false;
  const [, nRaw, rRaw, pRaw, saltHex, hashHex] = parts;
  const N = Number(nRaw); const r = Number(rRaw); const p = Number(pRaw);
  // Bound parsed work factors so a tampered record cannot DoS login.
  if (!(N >= 1024 && N <= 262144 && (N & (N - 1)) === 0
    && r >= 1 && r <= 16 && p >= 1 && p <= 4)) return false;
  try {
    const expected = Buffer.from(hashHex, 'hex');
    const digest = await scryptAsync(
      String(password), Buffer.from(saltHex, 'hex'), expected.length,
      { N, r, p, maxmem: 256 * 1024 * 1024 });
    return digest.length === expected.length
      && timingSafeEqual(digest, expected);
  } catch {
    return false;
  }
}

export function hashSessionToken(token) {
  return createHash('sha256').update(String(token)).digest('hex');
}

export function newSessionToken() {
  return randomBytes(32).toString('base64url');
}

// requireAuth(pool): session cookie (preferred, HttpOnly) or Bearer.
// Only the SHA-256 hash is looked up; identity comes from the session
// row, never from body/query userId.
export function createRequireAuth(pool) {
  return async function requireAuth(req, res, next) {
    try {
      const cookie = String(req.headers?.cookie || '')
        .split(';').map((s) => s.trim())
        .find((s) => s.startsWith('nexus_session='));
      const bearer = String(req.headers?.authorization || '')
        .replace(/^Bearer\s+/i, '');
      const raw = cookie ? decodeURIComponent(cookie.slice(14)) : bearer;
      if (!raw) return res.status(401).json({ ok: false, error: 'login required' });
      const { rows } = await pool.query(
        `SELECT u.id, u.username, u.email, u.display_name, u.mode,
                u.preferences
           FROM sessions s JOIN users u ON u.id = s.user_id
          WHERE s.token_hash = $1 AND s.expires_at > now() LIMIT 1`,
        [hashSessionToken(raw)]);
      if (!rows.length) {
        return res.status(401).json({ ok: false, error: 'session expired' });
      }
      req.user = rows[0];
      return next();
    } catch {
      return res.status(500).json({ ok: false, error: 'auth unavailable' });
    }
  };
}
