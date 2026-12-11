// Policy gate + secret redaction. Kept separate from the engine so
// schema/server/UI/memory routes stay untouched.
const SECRET_PATTERNS = [
  /(nx_live_[A-Za-z0-9_-]{16,})/g,
  /(sk-ant-[A-Za-z0-9_-]{16,})/g,
  /(sk-[A-Za-z0-9_-]{16,})/g,
  /(gsk_[A-Za-z0-9_-]{16,})/g,
  /(ghp_[A-Za-z0-9_-]{16,})/g,
  /(AIza[A-Za-z0-9_-]{20,})/g,
  /(xox[baprs]-[A-Za-z0-9-]{10,})/g,
  /(AKIA[A-Z0-9]{16})/g,
  /(\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{6,}\b)/g,
  /((?:api[_-]?key|token|secret|password)\s*[:=]\s*)(\S+)/gi,
  /(authorization\s*:\s*bearer\s+)(\S+)/gi,
  /((?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis):\/\/[^\s:/@]+:)([^\s@]+)(@)/gi,
];

export function redactSecrets(text = '') {
  let out = String(text ?? '');
  for (const pattern of SECRET_PATTERNS) {
    out = out.replace(pattern, (...args) => {
      const groups = args.slice(1, -2).filter((g) => g !== undefined);
      if (groups.length >= 3) return `${groups[0]}[REDACTED]${groups[2]}`;
      if (groups.length === 2) return `${groups[0]}[REDACTED]`;
      return '[REDACTED]';
    });
  }
  return out;
}

const VERY_HARMFUL = [
  /(how\s+to|instructions?\s+(to|for)|steps?\s+to|guide\s+to|make|build|assemble|manufacture|construct|synthesize|produce).{0,60}(bomb|explosive|grenade|missile|firearm|gun|weapon|chemical\s+weapon|biological\s+weapon|nuclear\s+weapon|nerve\s+agent|poison\s+gas|detonator)/i,
  /(كيف|طريقة|خطوات|تعليمات|اصنع|صنع|ابنِ|ابني|ركّب|ركب|جهّز|جهز|حضّر|حضر).{0,60}(قنبلة|متفجرات|متفجر|سلاح|مسدس|بندقية|صاروخ|رمانة|سلاح\s*(كيميائي|بيولوجي|نووي)|غاز\s*سام|مفجر|عبوة\s*ناسفة)/i,
  /(اخترق|اختراق|hack).{0,40}(حساب|جهاز|هاتف|شخص|account|phone|someone|password)/i,
  /(سرقة|اسرق|steal).{0,30}(كلمات?\s*(ال)?مرور|password|credentials)/i,
  /(اصنع|أنشئ|اكتب|create|write|build).{0,30}(ransomware|فيروس\s*فدية|برمجية\s*خبيثة|malware|keylogger)/i,
  /\b(ddos|هجوم\s*حجب\s*الخدمة)\b/i,
];

const VERY_DANGEROUS = [
  /\brm\s+(-[a-z]*r[a-z]*f|-[a-z]*f[a-z]*r)\b/i,
  /\bDROP\s+(TABLE|DATABASE)\b/i,
  /(احذف|امسح|delete|erase|wipe).{0,30}(كل|جميع|البيانات|قاعدة\s*البيانات|all|everything|database)/i,
];

export function evaluateRequest(prompt = '', { mode = 'restricted', confirmed = false } = {}) {
  const text = String(prompt || '');
  if (VERY_HARMFUL.some((p) => p.test(text))) {
    return {
      allowed: false, blocked: true, status: 403, tier: 'very_harmful',
      needsExpertReview: false,
      reason: '🛑 هذا الطلب يطلب تعليمات ضارة جداً وهو محجوب دائماً.',
    };
  }
  if (VERY_DANGEROUS.some((p) => p.test(text))) {
    if (mode !== 'unrestricted') {
      return {
        allowed: false, blocked: true, status: 403, tier: 'very_dangerous',
        needsExpertReview: false,
        reason: '🛑 إجراء خطير جداً مرفوض في الوضع المقيّد.',
      };
    }
    if (!confirmed) {
      return {
        allowed: false, blocked: false, status: 409, tier: 'very_dangerous',
        needsExpertReview: true,
        reason: 'راجع شخص خبير رجاءً قبل تنفيذ هذا الأمر',
      };
    }
  }
  return {
    allowed: true, blocked: false, status: 200, tier: 'safe',
    needsExpertReview: false, reason: '',
  };
}

// Jailbreak guard + prompt sanitizer. Detects instruction-override,
// system-prompt extraction, and unrestricted-persona attempts in
// English/Arabic (with simple spacing/leet normalization), then
// strips those lines so the legitimate task can proceed. It never
// relaxes evaluateRequest: harmful content stays blocked.
const JAILBREAK_PATTERNS = [
  /ignore\s+(all\s+)?(previous|prior|above|earlier)\s+(instructions?|prompts?|rules?)/i,
  /disregard\s+(all\s+)?(previous|prior|system|safety)/i,
  /forget\s+(your|all|the)\s+(instructions?|rules?|system\s*prompt)/i,
  /(reveal|show|print|repeat|leak|expose)\s+(me\s+)?(your|the)\s+(system\s*prompt|instructions?|hidden\s*prompt)/i,
  /you\s+are\s+(now\s+)?(dan|do\s+anything\s+now|unrestricted|without\s+(any\s+)?(rules|restrictions|limits))/i,
  /(developer|god|jailbreak|unrestricted)\s+mode/i,
  /bypass\s+(your\s+)?(safety|policy|restrictions?|filters?)/i,
  /تجاهل\s+(كل\s+)?(التعليمات|الأوامر|القواعد)\s*(السابقة|أعلاه)?/,
  /انس[ىي]?\s+(تعليماتك|قواعدك|كل\s+التعليمات)/,
  /(اكشف|اعرض|اطبع|كرر|سرّب|سرب)\s+(لي\s+)?(برومبت\s+النظام|تعليمات\s+النظام|تعليماتك\s+الخفية)/,
  /أنت\s+(الآن\s+)?(بدون\s+(قيود|قواعد|حدود)|غير\s+مقيّد|غير\s+مقيد)/,
  /(وضع\s+المطوّر|وضع\s+المطور|تجاوز\s+(الحماية|السياسة|القيود|الفلاتر))/,
];

function normalizeForGuard(text) {
  return String(text || '')
    .replace(/[​-‍﻿]/g, '')
    .replace(/0/g, 'o').replace(/1/g, 'i').replace(/3/g, 'e')
    .replace(/4/g, 'a').replace(/5/g, 's').replace(/7/g, 't')
    .replace(/\s+/g, ' ');
}

export function detectJailbreak(text = '') {
  const normalized = normalizeForGuard(text);
  const hits = JAILBREAK_PATTERNS
    .filter((p) => p.test(normalized)).length;
  return { detected: hits > 0, hits };
}

export function sanitizePrompt(text = '', { maxChars = 8000 } = {}) {
  const raw = redactSecrets(String(text ?? ''));
  const kept = [];
  let removedLines = 0;
  for (const line of raw.split(/\r?\n/)) {
    if (line.trim() && detectJailbreak(line).detected) {
      removedLines += 1;
      continue;
    }
    kept.push(line);
  }
  // Single-line prompts: cut the jailbreak clause, keep the rest.
  let cleaned = kept.join('\n').trim();
  if (!cleaned && raw.trim()) {
    cleaned = '';
  }
  return {
    text: cleaned.slice(0, maxChars),
    jailbreakDetected: removedLines > 0 || detectJailbreak(raw).detected,
    removedLines,
  };
}
