// MCP over HTTP with SSRF allowlist (mirror of nexus_os/mcp_http.py).
// Only MCP_ALLOWLIST hosts (exact or *.suffix) may be contacted and
// every address must pass strong SSRF validation (public, pinned IP,
// standard ports, no credentials, no redirects). TikTok/Instagram
// always excluded. MCP_AUTH_TOKEN from server env only, never logged.
import http from 'node:http';
import https from 'node:https';
import net from 'node:net';
import { validatePublicUrl, SafeBrowserError } from './safeBrowser.js';
import { redactSecrets } from './policy.js';

const EXCLUDED = ['tiktok.com', 'instagram.com'];

export function mcpAllowlist(env = process.env) {
  return String(env.MCP_ALLOWLIST || '').split(',')
    .map((h) => h.trim().toLowerCase()).filter(Boolean);
}

export function mcpHostAllowed(host, env = process.env) {
  const h = String(host || '').toLowerCase().replace(/\.$/, '');
  if (EXCLUDED.some((d) => h === d || h.endsWith(`.${d}`))) return false;
  return mcpAllowlist(env).some((entry) => entry.startsWith('*.')
    ? h.endsWith(entry.slice(1)) && h !== entry.slice(2)
    : h === entry);
}

export async function validateMcpUrl(url, { env = process.env, lookupImpl } = {}) {
  const { url: parsed, addresses } = await validatePublicUrl(url, { lookupImpl });
  if (!mcpHostAllowed(parsed.hostname, env)) {
    throw new SafeBrowserError(
      'MCP host not on allowlist (MCP_ALLOWLIST)', 403, 'allowlist');
  }
  return { url: parsed, addresses };
}

export class McpHttpClient {
  constructor(url, { env = process.env, lookupImpl, requestImpl,
                     timeoutMs = 20000 } = {}) {
    this.rawUrl = url; this.env = env; this.lookupImpl = lookupImpl;
    this.requestImpl = requestImpl; this.timeoutMs = timeoutMs; this.id = 0;
  }

  async #post(payload) {
    if (this.requestImpl) return this.requestImpl(payload);
    const { url, addresses } = await validateMcpUrl(this.rawUrl,
      { env: this.env, lookupImpl: this.lookupImpl });
    const isHttps = url.protocol === 'https:';
    const lib = isHttps ? https : http;
    const body = JSON.stringify(payload);
    return new Promise((resolve, reject) => {
      const req = lib.request({
        host: addresses[0].address, family: addresses[0].family,
        port: isHttps ? 443 : 80, path: url.pathname + url.search,
        method: 'POST',
        servername: isHttps && !net.isIP(url.hostname)
          ? url.hostname : undefined,
        rejectUnauthorized: true, timeout: this.timeoutMs,
        headers: {
          Host: url.host, 'Content-Type': 'application/json',
          Accept: 'application/json', Connection: 'close',
          'Content-Length': Buffer.byteLength(body),
          ...(this.env.MCP_AUTH_TOKEN
            ? { Authorization: `Bearer ${this.env.MCP_AUTH_TOKEN}` } : {}),
        },
      }, (res) => {
        const chunks = []; let total = 0;
        res.on('data', (c) => { total += c.length;
          if (total > 1_000_000) req.destroy(new SafeBrowserError(
            'MCP response too large', 502, 'size')); else chunks.push(c); });
        res.on('end', () => {
          if ([301, 302, 303, 307, 308].includes(res.statusCode)) {
            return reject(new SafeBrowserError(
              'MCP redirects not followed', 502, 'redirect'));
          }
          const text = Buffer.concat(chunks).toString('utf8');
          if (res.statusCode >= 400) {
            return reject(new SafeBrowserError(
              `MCP HTTP ${res.statusCode}: ${redactSecrets(text).slice(0, 200)}`,
              502, 'mcp_http'));
          }
          try { resolve(JSON.parse(text || '{}')); }
          catch { reject(new SafeBrowserError('MCP bad JSON', 502, 'mcp')); }
        });
      });
      req.on('timeout', () => req.destroy(new SafeBrowserError(
        'MCP timeout', 504, 'timeout')));
      req.on('error', (e) => reject(e instanceof SafeBrowserError ? e
        : new SafeBrowserError(`MCP fetch failed: ${redactSecrets(e.message)}`,
                               502, 'fetch')));
      req.end(body);
    });
  }

  async #call(method, params) {
    this.id += 1;
    const data = await this.#post(
      { jsonrpc: '2.0', id: this.id, method, params: params || {} });
    if (data?.error) {
      throw new Error(`MCP error: ${redactSecrets(JSON.stringify(data.error)).slice(0, 300)}`);
    }
    return data?.result || {};
  }

  initialize() {
    return this.#call('initialize', {
      protocolVersion: '2024-11-05', capabilities: {},
      clientInfo: { name: 'nexus-agent-os', version: '1.0' } });
  }

  async listTools() { return (await this.#call('tools/list', {})).tools || []; }

  async callTool(name, arguments_ = {}) {
    const result = await this.#call('tools/call',
      { name, arguments: arguments_ });
    const parts = (result.content || [])
      .filter((c) => c.type === 'text').map((c) => c.text || '');
    return redactSecrets(parts.join('\n')
      || JSON.stringify(result).slice(0, 4000));
  }
}
