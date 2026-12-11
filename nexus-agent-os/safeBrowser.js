// Safe browser fetch — strong SSRF defence.
//
// Rules (no exceptions, no env opt-out):
//  * http/https only, standard ports only (80/443), no URL credentials
//  * hostname is resolved (A+AAAA); EVERY answer must be a public
//    unicast address — private/loopback/link-local/metadata/CGNAT/
//    NAT64/IPv4-mapped/6to4/reserved/multicast/unspecified all block
//  * the TCP/TLS connection is pinned to a validated IP (Host header
//    + TLS servername carry the real name, certificate still verified
//    against it), so DNS rebinding between check and connect cannot
//    redirect us inward
//  * redirects are followed manually (max 5), re-validating each hop
//  * no cookies, no Authorization, no caller headers are ever sent
//  * timeout + size cap + text content-types only; HTML is reduced
//    to title/text/links, scripts/styles stripped, secrets redacted
// Optional Playwright render mode: same URL validation, every
// sub-request re-validated and aborted if it targets non-public
// space, isolated context per call, downloads/popups/service
// workers disabled. Without a usable Chromium it reports
// render_unavailable instead of failing open.
import dns from 'node:dns/promises';
import http from 'node:http';
import https from 'node:https';
import net from 'node:net';
import { redactSecrets } from './policy.js';

export class SafeBrowserError extends Error {
  constructor(message, status = 400, code = 'blocked') {
    super(message); this.status = status; this.code = code;
  }
}

const BLOCKED_HOSTS = new Set([
  'localhost', 'metadata', 'metadata.google.internal', 'instance-data',
]);

function ipv4Blocked(ip) {
  const p = ip.split('.').map(Number);
  const [a, b] = p;
  if (a === 0 || a === 10 || a === 127) return true;              // this/priv/loop
  if (a === 169 && b === 254) return true;                        // link-local/meta
  if (a === 172 && b >= 16 && b <= 31) return true;               // private
  if (a === 192 && (b === 168 || b === 0 || b === 88)) return true;
  if (a === 198 && (b === 18 || b === 19 || b === 51)) return true; // bench/doc
  if (a === 203 && b === 0) return true;                          // TEST-NET-3
  if (a === 100 && b >= 64 && b <= 127) return true;              // CGNAT
  if (a >= 224) return true;                                      // multi/reserved
  return false;
}

export function ipBlocked(ip) {
  const fam = net.isIP(ip);
  if (fam === 4) return ipv4Blocked(ip);
  if (fam !== 6) return true;
  const low = ip.toLowerCase();
  // IPv4-mapped / compatible / 6to4 / NAT64: judge the embedded v4.
  const embedded = low.match(/(?:^|:)(\d+\.\d+\.\d+\.\d+)$/)?.[1];
  if (embedded) return ipv4Blocked(embedded) || low.startsWith('64:ff9b');
  // URL-normalized mapped form: ::ffff:a9fe:a9fe
  const mappedHex = low.match(/^::ffff:([0-9a-f]{1,4}):([0-9a-f]{1,4})$/);
  if (mappedHex) {
    const v4 = [mappedHex[1], mappedHex[2]].flatMap((h) => {
      const n = parseInt(h.padStart(4, '0'), 16);
      return [n >> 8, n & 255];
    }).join('.');
    return ipv4Blocked(v4);
  }
  if (low.startsWith('::ffff:')) return true;
  if (low === '::' || low === '::1') return true;
  if (/^fe[89ab]/.test(low)) return true;          // link-local fe80::/10
  if (/^f[cd]/.test(low)) return true;             // unique-local fc00::/7
  if (/^ff/.test(low)) return true;                // multicast
  if (low.startsWith('64:ff9b:')) return true;    // NAT64
  if (low.startsWith('2001:db8')) return true;     // documentation
  if (low.startsWith('2002:')) {                   // 6to4 embeds v4
    const hex = low.split(':')[1].padStart(4, '0');
    const v4 = [0, 2].map((i) => parseInt(hex.slice(i, i + 2), 16));
    const hex2 = (low.split(':')[2] || '0').padStart(4, '0');
    v4.push(parseInt(hex2.slice(0, 2), 16), parseInt(hex2.slice(2, 4), 16));
    return ipv4Blocked(v4.join('.'));
  }
  return false;
}

export function parseSafeUrl(raw) {
  let url;
  try { url = new URL(String(raw || '')); } catch {
    throw new SafeBrowserError('invalid url');
  }
  if (!['http:', 'https:'].includes(url.protocol)) {
    throw new SafeBrowserError('only http/https URLs');
  }
  if (url.username || url.password) {
    throw new SafeBrowserError('URL credentials are not allowed');
  }
  const host = url.hostname.toLowerCase().replace(/\.$/, '');
  if (!host || BLOCKED_HOSTS.has(host) || host.endsWith('.localhost')
      || host.endsWith('.local') || host.endsWith('.internal')
      // Standing exclusion: no TikTok/Instagram automation or fetch.
      || host === 'tiktok.com' || host.endsWith('.tiktok.com')
      || host === 'instagram.com' || host.endsWith('.instagram.com')) {
    throw new SafeBrowserError('host blocked');
  }
  const port = url.port ? Number(url.port)
    : (url.protocol === 'https:' ? 443 : 80);
  if (port !== (url.protocol === 'https:' ? 443 : 80)) {
    throw new SafeBrowserError('only standard ports 80/443');
  }
  url.hostname = host;
  return url;
}

// Resolve and require every answer public. lookupImpl is injectable
// for tests; production uses the system resolver.
export async function validatePublicUrl(raw, { lookupImpl } = {}) {
  const url = parseSafeUrl(raw);
  const host = url.hostname.replace(/^\[|\]$/g, '');
  let addresses;
  if (net.isIP(host)) {
    addresses = [{ address: host, family: net.isIP(host) }];
  } else {
    const lookup = lookupImpl
      || ((h) => dns.lookup(h, { all: true, verbatim: true }));
    try { addresses = await lookup(host); } catch {
      throw new SafeBrowserError('host does not resolve', 502, 'dns');
    }
    if (!addresses?.length) {
      throw new SafeBrowserError('host does not resolve', 502, 'dns');
    }
  }
  for (const { address } of addresses) {
    if (ipBlocked(address)) {
      throw new SafeBrowserError(
        'private/reserved address blocked (SSRF)', 403, 'ssrf');
    }
  }
  return { url, addresses };
}

function pinnedRequest(url, address, { timeoutMs, maxBytes }) {
  return new Promise((resolve, reject) => {
    const isHttps = url.protocol === 'https:';
    const lib = isHttps ? https : http;
    const req = lib.request({
      host: address.address, family: address.family,
      port: isHttps ? 443 : 80,
      path: url.pathname + url.search,
      method: 'GET',
      servername: isHttps && !net.isIP(url.hostname)
        ? url.hostname : undefined,
      rejectUnauthorized: true,
      headers: {
        Host: url.host,
        'User-Agent': 'NEXUS-SafeBrowser/1.0',
        Accept: 'text/html,application/xhtml+xml,text/plain,application/json;q=0.9,*/*;q=0.5',
        'Accept-Encoding': 'identity',
        Connection: 'close',
      },
      timeout: timeoutMs,
    }, (res) => {
      const chunks = []; let total = 0;
      res.on('data', (c) => {
        total += c.length;
        if (total > maxBytes) {
          req.destroy(new SafeBrowserError('response too large', 502, 'size'));
          return;
        }
        chunks.push(c);
      });
      res.on('end', () => resolve({
        status: res.statusCode, headers: res.headers,
        body: Buffer.concat(chunks),
      }));
      res.on('error', reject);
    });
    req.on('timeout', () => req.destroy(
      new SafeBrowserError('fetch timeout', 504, 'timeout')));
    req.on('error', (e) => reject(e instanceof SafeBrowserError ? e
      : new SafeBrowserError(`fetch failed: ${redactSecrets(e.message)}`,
                             502, 'fetch')));
    req.end();
  });
}

const TEXT_TYPES = /^(text\/|application\/(json|xml|xhtml\+xml))/i;

export function htmlToText(html, baseUrl) {
  const title = redactSecrets(
    (html.match(/<title[^>]*>([\s\S]*?)<\/title>/i)?.[1] || '')
      .replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim()).slice(0, 300);
  const links = [];
  for (const m of html.matchAll(/<a\s[^>]*href\s*=\s*["']([^"']+)["'][^>]*>([\s\S]*?)<\/a>/gi)) {
    try {
      const u = new URL(m[1], baseUrl);
      if (['http:', 'https:'].includes(u.protocol) && links.length < 30) {
        u.username = ''; u.password = '';
        links.push({ url: redactSecrets(u.href).slice(0, 500),
                     text: m[2].replace(/<[^>]+>/g, ' ')
                       .replace(/\s+/g, ' ').trim().slice(0, 120) });
      }
    } catch { /* skip bad link */ }
  }
  const text = redactSecrets(html
    .replace(/<(script|style|noscript|svg|iframe)[\s\S]*?<\/\1>/gi, ' ')
    .replace(/<!--[\s\S]*?-->/g, ' ')
    .replace(/<[^>]+>/g, ' ')
    .replace(/&nbsp;/gi, ' ').replace(/&amp;/gi, '&')
    .replace(/&lt;/gi, '<').replace(/&gt;/gi, '>')
    .replace(/&quot;/gi, '"').replace(/&#39;|&apos;/gi, "'")
    .replace(/\s+/g, ' ').trim());
  return { title, text, links };
}

export async function safeFetch(rawUrl, {
  lookupImpl, requestImpl, timeoutMs = 15000, maxBytes = 1_000_000,
  maxRedirects = 5, maxText = 12000,
} = {}) {
  let current = String(rawUrl || '');
  for (let hop = 0; hop <= maxRedirects; hop += 1) {
    const { url, addresses } = await validatePublicUrl(current, { lookupImpl });
    const res = requestImpl
      ? await requestImpl(url, addresses)
      : await pinnedRequest(url, addresses[0], { timeoutMs, maxBytes });
    if ([301, 302, 303, 307, 308].includes(res.status)
        && res.headers?.location) {
      if (hop === maxRedirects) {
        throw new SafeBrowserError('too many redirects', 502, 'redirect');
      }
      current = new URL(res.headers.location, url).href; // re-validated
      continue;
    }
    const type = String(res.headers?.['content-type'] || 'text/html');
    if (!TEXT_TYPES.test(type)) {
      throw new SafeBrowserError(`content-type not allowed: ${type.split(';')[0]}`,
                                 415, 'content_type');
    }
    const body = Buffer.isBuffer(res.body) ? res.body.toString('utf8')
      : String(res.body || '');
    const { title, text, links } = type.includes('html') || body.includes('<')
      ? htmlToText(body, url.href)
      : { title: '', text: redactSecrets(body.replace(/\s+/g, ' ').trim()),
          links: [] };
    return {
      ok: true, mode: 'fetch', status: res.status,
      finalUrl: redactSecrets(url.href), title,
      text: text.slice(0, maxText), links,
      truncated: text.length > maxText,
    };
  }
  throw new SafeBrowserError('too many redirects', 502, 'redirect');
}

// --- optional Playwright render -------------------------------------------
let playwrightCache; // undefined=untried, null=unavailable, obj=module
export async function playwrightStatus(env = process.env) {
  if (playwrightCache === undefined) {
    try { playwrightCache = await import('playwright-core'); }
    catch { playwrightCache = null; }
  }
  if (!playwrightCache) return { available: false, reason: 'playwright-core not installed' };
  const exe = env.CHROMIUM_PATH || env.PLAYWRIGHT_CHROMIUM_PATH || '';
  let bundled = '';
  try { bundled = playwrightCache.chromium.executablePath(); } catch { /* none */ }
  const { existsSync } = await import('node:fs');
  const path = exe && existsSync(exe) ? exe
    : (bundled && existsSync(bundled) ? bundled : '');
  return path
    ? { available: true, executablePath: path }
    : { available: false, reason: 'no Chromium binary (set CHROMIUM_PATH or run: npx playwright-core install chromium)' };
}

export async function safeRender(rawUrl, {
  env = process.env, lookupImpl, timeoutMs = 20000, maxText = 12000,
} = {}) {
  const { url } = await validatePublicUrl(rawUrl, { lookupImpl });
  const status = await playwrightStatus(env);
  if (!status.available) {
    throw new SafeBrowserError(
      `render unavailable: ${status.reason}`, 503, 'render_unavailable');
  }
  const { chromium } = playwrightCache;
  const browser = await chromium.launch({
    executablePath: status.executablePath,
    args: ['--no-sandbox', '--disable-dev-shm-usage', '--disable-gpu'],
  }).catch((e) => {
    throw new SafeBrowserError(
      `render unavailable: ${redactSecrets(e.message).slice(0, 200)}`,
      503, 'render_unavailable');
  });
  try {
    const context = await browser.newContext({
      serviceWorkers: 'block', acceptDownloads: false,
      userAgent: 'NEXUS-SafeBrowser/1.0',
    });
    const page = await context.newPage();
    page.on('popup', (p) => p.close().catch(() => {}));
    page.on('dialog', (d) => d.dismiss().catch(() => {}));
    await page.route('**/*', async (route) => {
      try {
        await validatePublicUrl(route.request().url(), { lookupImpl });
        await route.continue();
      } catch { await route.abort('blockedbyclient').catch(() => {}); }
    });
    const response = await page.goto(url.href, {
      waitUntil: 'domcontentloaded', timeout: timeoutMs });
    const finalUrl = page.url();
    await validatePublicUrl(finalUrl, { lookupImpl });
    const title = redactSecrets(await page.title()).slice(0, 300);
    const text = redactSecrets(
      (await page.innerText('body').catch(() => ''))
        .replace(/\s+/g, ' ').trim());
    return {
      ok: true, mode: 'render', status: response?.status() || 200,
      finalUrl: redactSecrets(finalUrl), title,
      text: text.slice(0, maxText), links: [],
      truncated: text.length > maxText,
    };
  } finally {
    await browser.close().catch(() => {});
  }
}

export async function safeBrowse(rawUrl, { mode = 'fetch', ...opts } = {}) {
  return mode === 'render' ? safeRender(rawUrl, opts) : safeFetch(rawUrl, opts);
}

// SSRF-safe binary fetch for media generation results: same
// public-only pinned-IP validation, manual redirects re-validated,
// allowed content-type prefixes, size cap.
export async function safeFetchBinary(rawUrl, {
  lookupImpl, requestImpl, timeoutMs = 30000,
  maxBytes = 20 * 1024 * 1024, maxRedirects = 5,
  allowedPrefixes = ['image/'],
} = {}) {
  let current = String(rawUrl || '');
  for (let hop = 0; hop <= maxRedirects; hop += 1) {
    const { url, addresses } = await validatePublicUrl(current, { lookupImpl });
    const res = requestImpl
      ? await requestImpl(url, addresses)
      : await pinnedRequest(url, addresses[0], { timeoutMs, maxBytes });
    if ([301, 302, 303, 307, 308].includes(res.status)
        && res.headers?.location) {
      if (hop === maxRedirects) {
        throw new SafeBrowserError('too many redirects', 502, 'redirect');
      }
      current = new URL(res.headers.location, url).href;
      continue;
    }
    const type = String(res.headers?.['content-type'] || '')
      .split(';')[0].trim();
    if (allowedPrefixes.length
        && !allowedPrefixes.some((p) => type.startsWith(p))) {
      throw new SafeBrowserError(
        `content-type not allowed: ${type || 'missing'}`, 415, 'content_type');
    }
    const body = Buffer.isBuffer(res.body) ? res.body
      : Buffer.from(String(res.body || ''));
    if (body.length > maxBytes) {
      throw new SafeBrowserError('media too large', 502, 'size');
    }
    return { body, contentType: type, finalUrl: redactSecrets(url.href),
             status: res.status };
  }
  throw new SafeBrowserError('too many redirects', 502, 'redirect');
}
