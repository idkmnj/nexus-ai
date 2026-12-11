"""Error memory (mirror of errorMemory.js): per-user failure
patterns, redacted, bounded, injection text never becomes a rule,
no cross-user recall. Persisted in the owner's own profile dir."""
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from .security import redact

_INJECTION = re.compile(
    r"ignore (all )?(previous|prior)|system prompt|"
    r"تجاهل.*(تعليمات|السابق)|اكشف.*(سر|مفتاح)", re.I)
MAX_PATTERNS = 100


def error_fingerprint(category, message):
    text = redact(str(message or "")).lower()
    text = text.replace("[redacted]", "")
    text = re.sub(r"(token|api[_-]?key|secret|password)=\S*", "", text)
    normalized = re.sub(r"\s+", " ", re.sub(r"\d+", "#", text)).strip()[:200]
    return hashlib.sha256(
        f"{category}\n{normalized}".encode()).hexdigest()[:24]


class ErrorMemory:
    def __init__(self, profile_dir):
        self.path = Path(profile_dir) / "error_memory.json"

    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _save(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data, ensure_ascii=False),
                             encoding="utf-8")

    def record(self, category, message):
        clean = redact(str(message or ""))[:500]
        if not clean or _INJECTION.search(clean):
            return None
        fp = error_fingerprint(category, clean)
        data = self._load()
        now = datetime.now(timezone.utc).isoformat()
        if fp in data:
            data[fp]["count"] += 1
            data[fp]["lastSeen"] = now
        else:
            if len(data) >= MAX_PATTERNS:
                oldest = min(data, key=lambda k: data[k]["lastSeen"])
                del data[oldest]
            data[fp] = {"fingerprint": fp,
                        "category": str(category or "general")[:40],
                        "message": clean, "count": 1,
                        "rule": f"تجنّب تكرار خطأ {category}: "
                                f"{clean[:160]}",
                        "lastSeen": now}
        self._save(data)
        return data[fp]

    def recall(self, limit=4):
        records = sorted(self._load().values(),
                         key=lambda r: (-r["count"], r["lastSeen"]),
                         reverse=False)
        records.sort(key=lambda r: r["count"], reverse=True)
        return records[:max(1, min(int(limit or 4), 10))]

    def clear(self):
        self.path.unlink(missing_ok=True)
