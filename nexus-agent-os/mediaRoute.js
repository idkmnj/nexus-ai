// Media generation routes — authenticated user only, own media only.
// Steps: policy check -> generate via SSRF-safe binary fetch ->
// sniff magic bytes -> save in caller's workspace/media -> list/get
// scoped to that user. Provider URL is operator-configured template
// (MEDIA_IMAGE_URL_TEMPLATE with {prompt}) or the free Pollinations
// image endpoint; every fetch passes public-only pinned-IP SSRF
// validation. No operator API key is used.
import { randomUUID } from 'node:crypto';
import { mkdir, readdir, readFile, stat, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { evaluateRequest, redactSecrets } from './policy.js';
import { safeFetchBinary } from './safeBrowser.js';
import { userWorkspace } from './workspaceTools.js';
import { recordMetric } from './metrics.js';

const MAGIC = [
  [Buffer.from([0x89, 0x50, 0x4e, 0x47]), 'png', 'image/png'],
  [Buffer.from([0xff, 0xd8, 0xff]), 'jpg', 'image/jpeg'],
  [Buffer.from('GIF8'), 'gif', 'image/gif'],
  [Buffer.from('RIFF'), 'webp', 'image/webp'],
];
export function sniffImage(body) {
  for (const [magic, ext, type] of MAGIC) {
    if (body.subarray(0, magic.length).equals(magic)
        && (ext !== 'webp' || body.subarray(8, 12).toString() === 'WEBP')) {
      return { ext, type };
    }
  }
  return null;
}

export function registerMediaRoute(app, { requireAuth, env = process.env,
                                          fetchBinaryImpl = safeFetchBinary } = {}) {
  const hits = new Map();
  const limited = (key) => {
    const now = Date.now();
    const recent = (hits.get(key) || []).filter((t) => now - t < 60_000);
    if (recent.length >= 10) return true;
    recent.push(now); hits.set(key, recent); return false;
  };
  const mediaDir = async (userId) => {
    const dir = path.join(userWorkspace(userId, env), 'media');
    await mkdir(dir, { recursive: true, mode: 0o700 });
    return dir;
  };

  app.post('/api/media/generate', requireAuth, async (req, res) => {
    if (limited(String(req.user.id))) {
      return res.status(429).json({ ok: false, error: 'rate limited' });
    }
    const prompt = redactSecrets(String(req.body?.prompt || '')).trim()
      .slice(0, 1000);
    if (!prompt) return res.status(400).json({ ok: false, error: 'prompt required' });
    const check = evaluateRequest(prompt);
    if (!check.allowed) {
      return res.status(check.status).json({ ok: false, blocked: true,
                                             error: check.reason });
    }
    const template = env.MEDIA_IMAGE_URL_TEMPLATE
      || 'https://image.pollinations.ai/prompt/{prompt}?width=1024&height=1024&nologo=true';
    const url = template.replace('{prompt}', encodeURIComponent(prompt));
    const started = Date.now();
    try {
      const { body } = await fetchBinaryImpl(url, { env });
      const sniffed = sniffImage(body);
      if (!sniffed) {
        recordMetric('media_generate', { ok: false, ms: Date.now() - started });
        return res.status(502).json({ ok: false,
          error: 'provider did not return a valid image' });
      }
      const id = `img_${randomUUID().replace(/-/g, '').slice(0, 20)}`;
      const dir = await mediaDir(req.user.id);
      await writeFile(path.join(dir, `${id}.${sniffed.ext}`), body,
                      { mode: 0o600 });
      await writeFile(path.join(dir, `${id}.json`), JSON.stringify({
        id, prompt, contentType: sniffed.type, bytes: body.length,
        created: new Date().toISOString() }), { mode: 0o600 });
      recordMetric('media_generate', { ok: true, ms: Date.now() - started });
      return res.json({ ok: true, id, url: `/api/media/${id}`,
                        contentType: sniffed.type, bytes: body.length });
    } catch (err) {
      recordMetric('media_generate', { ok: false, ms: Date.now() - started });
      return res.status(err.status || 502).json({ ok: false,
        code: err.code || 'media',
        error: redactSecrets(String(err.message || err)).slice(0, 400) });
    }
  });

  app.get('/api/media', requireAuth, async (req, res) => {
    const dir = await mediaDir(req.user.id);
    const files = (await readdir(dir)).filter((f) => f.endsWith('.json'));
    const items = [];
    for (const f of files.slice(-50)) {
      try { items.push(JSON.parse(await readFile(path.join(dir, f), 'utf8'))); }
      catch { /* skip */ }
    }
    res.json({ ok: true, media: items.reverse() });
  });

  app.get('/api/media/:id', requireAuth, async (req, res) => {
    const id = String(req.params.id || '');
    if (!/^img_[0-9a-f]{20}$/.test(id)) {
      return res.status(404).json({ ok: false, error: 'not found' });
    }
    const dir = await mediaDir(req.user.id); // own dir only
    for (const ext of ['png', 'jpg', 'gif', 'webp']) {
      const file = path.join(dir, `${id}.${ext}`);
      try {
        const info = await stat(file);
        if (info.isFile()) {
          res.setHeader('Content-Type',
            ext === 'jpg' ? 'image/jpeg' : `image/${ext}`);
          res.setHeader('Cache-Control', 'private, no-store');
          return res.send(await readFile(file));
        }
      } catch { /* try next */ }
    }
    return res.status(404).json({ ok: false, error: 'not found' });
  });
}
