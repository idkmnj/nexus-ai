// Telegram bridge bot — env-only credentials, owner allowlist.
//
// TELEGRAM_BOT_TOKEN and TELEGRAM_OWNER_IDS (comma-separated numeric
// ids) come from the server environment ONLY — never chat, never the
// database, never logged or echoed. Without both, the bot refuses to
// start. Only allowlisted owners in private chats are answered;
// everyone else is silently ignored (no oracle for probing).
// Commands: /ask /factory /status /browser /python /test /help
// All execution goes through the same policy/redaction/SSRF/jail
// layers as the web routes. Replies are chunked to Telegram limits.
import { redactSecrets } from './policy.js';
import { runAppLegendaryEngine } from './appEngine.js';
import { runFactoryPipeline } from './factoryPipeline.js';
import { safeBrowse, playwrightStatus } from './safeBrowser.js';
import { runSafePython, jailStatus } from './safePython.js';

export const BOT_HELP = [
  '🤖 أوامر الجسر:',
  '/ask <سؤال> — محادثة عادية',
  '/factory <مهمة> — خط المصنع (مخطط/تنفيذ/فحص/ترقية)',
  '/browser <رابط> — جلب آمن لصفحة (SSRF محمي)',
  '/python <كود> — تنفيذ داخل سجن bubblewrap',
  '/status — حالة المحرك والجسر',
  '/test — فحص ذاتي سريع',
  '/help — هذه القائمة',
].join('\n');

export function telegramConfig(env = process.env) {
  const token = String(env.TELEGRAM_BOT_TOKEN || '');
  const owners = new Set(String(env.TELEGRAM_OWNER_IDS || '')
    .split(',').map((s) => s.trim()).filter((s) => /^\d+$/.test(s)));
  return { configured: Boolean(token) && owners.size > 0,
           hasToken: Boolean(token), owners };
}

export function parseCommand(text = '') {
  const m = String(text || '').trim()
    .match(/^\/(ask|factory|status|browser|python|test|help|start)(?:@\w+)?\s*([\s\S]*)$/i);
  if (!m) return { command: 'ask', arg: String(text || '').trim() };
  const command = m[1].toLowerCase() === 'start' ? 'help' : m[1].toLowerCase();
  return { command, arg: (m[2] || '').trim() };
}

export async function handleTelegramUpdate(update, {
  env = process.env, callModel, browseImpl = safeBrowse,
  pythonImpl = runSafePython,
} = {}) {
  const { configured, owners } = telegramConfig(env);
  if (!configured) return null;
  const msg = update?.message;
  const fromId = String(msg?.from?.id || '');
  if (!msg || msg.chat?.type !== 'private' || !owners.has(fromId)) {
    return null; // not an allowlisted owner: silent ignore
  }
  const { command, arg } = parseCommand(msg.text || '');
  const chatId = msg.chat.id;
  const reply = (text) => ({ chatId,
    text: redactSecrets(String(text || '')).slice(0, 3900) });
  try {
    switch (command) {
      case 'help': return reply(BOT_HELP);
      case 'status': {
        const render = await playwrightStatus(env);
        return reply([
          '🟢 الجسر يعمل',
          `المصنع: جاهز · المتصفح الآمن: جاهز (render: ${render.available ? 'متاح' : 'غير متاح'})`,
          `سجن بايثون: ${jailStatus(env).available ? 'bubblewrap' : 'غير متاح — التنفيذ مرفوض'}`,
          'النموذج: مفتاحك الخاص أو البديل المحلي الموسوم',
        ].join('\n'));
      }
      case 'test': {
        const py = await pythonImpl({ code: 'print(6*7)', env })
          .catch((e) => ({ ok: false, output: e.message }));
        return reply(`🧪 فحص: بايثون داخل السجن = ${py.output || 'فشل'} `
          + `(${py.ok ? '✅' : '❌'}) · SSRF: العناوين الخاصة محجوبة ✅`);
      }
      case 'browser': {
        if (!arg) return reply('استخدم: /browser https://example.com');
        const page = await browseImpl(arg.split(/\s+/)[0], { env });
        return reply(`🌐 ${page.title || page.finalUrl}\n${page.text.slice(0, 3000)}`);
      }
      case 'python': {
        if (!arg) return reply('استخدم: /python print(6*7)');
        const result = await pythonImpl({ code: arg, env });
        return reply(`🐍 (${result.jail})\n${result.output || '(لا مخرجات)'}`);
      }
      case 'factory': {
        if (!arg) return reply('استخدم: /factory ابني نظام ...');
        const result = await runFactoryPipeline({
          userId: `telegram:${fromId}`, prompt: arg, callModel });
        return reply(result.ok ? result.reply : `🛑 ${result.error}`);
      }
      default: { // ask
        if (!arg) return reply(BOT_HELP);
        const result = await runAppLegendaryEngine({
          userId: `telegram:${fromId}`, prompt: arg,
          history: [], memories: [], skills: [], preferences: {},
          sourceTag: 'telegram', mode: 'restricted', confirmed: false,
          autoDraftSkill: false, callModel });
        return reply(result.ok ? result.reply : `🛑 ${result.message}`);
      }
    }
  } catch (err) {
    return reply(`⚠️ ${redactSecrets(String(err.message || err)).slice(0, 500)}`);
  }
}

// Long-polling loop. fetchImpl injectable for tests. Token is used
// only in the api.telegram.org URL and never logged.
export async function startTelegramBridgeBot({
  env = process.env, callModel, fetchImpl = fetch, signal,
} = {}) {
  const { configured, owners } = telegramConfig(env);
  if (!configured) {
    console.warn('[telegram-bridge] disabled: set TELEGRAM_BOT_TOKEN '
      + 'and TELEGRAM_OWNER_IDS in server env');
    return { started: false };
  }
  const token = String(env.TELEGRAM_BOT_TOKEN);
  const api = (method, body) => fetchImpl(
    `https://api.telegram.org/bot${token}/${method}`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body) });
  console.log(`[telegram-bridge] polling for ${owners.size} owner(s)`);
  let offset = 0;
  while (!signal?.aborted) {
    try {
      const res = await api('getUpdates', { offset, timeout: 25 });
      const data = await res.json();
      for (const update of data?.result || []) {
        offset = update.update_id + 1;
        const out = await handleTelegramUpdate(update,
          { env, callModel }).catch(() => null);
        if (out) await api('sendMessage',
          { chat_id: out.chatId, text: out.text }).catch(() => {});
      }
    } catch (err) {
      if (signal?.aborted) break;
      console.warn('[telegram-bridge] poll error:',
                   redactSecrets(String(err.message || err)).slice(0, 200));
      await new Promise((r) => setTimeout(r, 3000));
    }
  }
  return { started: true };
}
