"""Tiered persistent memory.

- Bounded markdown files: SOUL.md (personality), MEMORY.md (<=2200 chars),
  USER.md (<=1375 chars). Writes auto-prune oldest bullet lines to fit.
- SQLite session archive with FTS5 full-text search (graceful fallback).
- Auto-compaction: extractive summarizer for long contexts (a model-backed
  summarizer can be injected).
"""
import math
import os
import re
import sqlite3
import time
from collections import Counter
from pathlib import Path

from .security import redact

LIMITS = {"MEMORY.md": 2200, "USER.md": 1375, "SOUL.md": 8000}
MAX_STORED_MESSAGES = 5000  # retention cap per user (data minimization)

# --- hybrid (semantic-ish) search helpers -----------------------------------
# Local TF-IDF cosine over normalized tokens: no embedding model needed,
# works offline, and Arabic normalization + a small synonym map let the
# agent recall meaning even when the words changed.
_DIACRITICS = re.compile(r"[ً-ٰٟ]")
_SYNONYMS = {
    "حاسوب": ["كمبيوتر", "لابتوب"], "كمبيوتر": ["حاسوب", "لابتوب"],
    "هاتف": ["جوال", "موبايل", "تلفون"], "جوال": ["هاتف", "موبايل"],
    "صورة": ["صوره", "صور"], "سيارة": ["عربية", "سياره"],
    "بوت": ["روبوت"], "ذكاء": ["ai"], "ai": ["ذكاء"],
    "برمجة": ["كود", "coding"], "كود": ["برمجة", "code"],
    "ذاكرة": ["memory"], "memory": ["ذاكرة"],
}


def normalize_text(text: str) -> str:
    text = _DIACRITICS.sub("", (text or "").lower())
    for a, b in (("إ", "ا"), ("أ", "ا"), ("آ", "ا"), ("ة", "ه"),
                 ("ى", "ي"), ("ؤ", "و"), ("ئ", "ي")):
        text = text.replace(a, b)
    return text


def _tokens(text: str):
    return re.findall(r"[\w\u0600-\u06FF]+", normalize_text(text))


def _expand(tokens):
    out = list(tokens)
    for tok in tokens:
        out += _SYNONYMS.get(tok, [])
    return out


class BoundedFile:
    def __init__(self, path: Path, limit=None):
        self.path = Path(path)
        self.limit = limit or LIMITS.get(self.path.name)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self.path.write_text("", encoding="utf-8")

    def read(self) -> str:
        return self.path.read_text(encoding="utf-8")

    def write(self, text: str) -> str:
        text = text.strip() + "\n"
        if self.limit and len(text) > self.limit:
            text = self._prune(text)
        self.path.write_text(text, encoding="utf-8")
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass
        return text

    def clear(self) -> str:
        return self.write("")

    def append(self, note: str) -> str:
        current = self.read().rstrip()
        line = note.strip()
        if not line.startswith(("-", "#")):
            line = f"- {line}"
        return self.write((current + "\n" + line) if current else line)

    def _prune(self, text: str) -> str:
        lines = text.splitlines()
        # Keep headings; drop oldest bullet lines until within limit.
        while len("\n".join(lines)) > self.limit:
            for i, ln in enumerate(lines):
                if ln.strip().startswith("-"):
                    del lines[i]
                    break
            else:
                return "\n".join(lines)[: self.limit]
        return "\n".join(lines) + "\n"


class SessionStore:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS messages("
            "id INTEGER PRIMARY KEY, session TEXT, role TEXT, content TEXT, ts REAL)")
        self.fts = True
        try:
            self.conn.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts "
                "USING fts5(content, session UNINDEXED, role UNINDEXED)")
        except sqlite3.OperationalError:
            self.fts = False
        self.conn.commit()
        try:
            os.chmod(self.db_path, 0o600)
        except OSError:
            pass

    def add(self, session: str, role: str, content: str):
        # Secrets are redacted BEFORE storage: a key pasted in chat is
        # never persisted in the session archive.
        content = redact(str(content))[:20000]
        cur = self.conn.execute("INSERT INTO messages(session,role,content,ts) VALUES(?,?,?,?)",
                          (session, role, content, time.time()))
        if self.fts:
            self.conn.execute("INSERT INTO messages_fts(rowid,content,session,role) VALUES(?,?,?,?)",
                              (cur.lastrowid, content, session, role))
        # Retention: prune oldest beyond the per-user cap.
        if self.fts:
            self.conn.execute(
                "DELETE FROM messages_fts WHERE rowid IN (SELECT id FROM messages "
                "ORDER BY id DESC LIMIT -1 OFFSET ?)", (MAX_STORED_MESSAGES,))
        self.conn.execute(
            "DELETE FROM messages WHERE id IN (SELECT id FROM messages "
            "ORDER BY id DESC LIMIT -1 OFFSET ?)", (MAX_STORED_MESSAGES,))
        self.conn.commit()

    def list_messages(self, limit: int = 100):
        rows = self.conn.execute(
            "SELECT id,session,role,content,ts FROM messages "
            "ORDER BY id DESC LIMIT ?", (min(int(limit), 500),)).fetchall()
        return [{"id": r[0], "session": r[1], "role": r[2],
                 "content": r[3], "ts": r[4]} for r in reversed(rows)]

    def count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]

    def delete(self, session: str = None) -> int:
        """Delete one session's history, or all when session is None."""
        if session:
            cur = self.conn.execute(
                "DELETE FROM messages WHERE session=?", (session,))
            if self.fts:
                self.conn.execute(
                    "DELETE FROM messages_fts WHERE session=?", (session,))
        else:
            cur = self.conn.execute("DELETE FROM messages")
            if self.fts:
                self.conn.execute("DELETE FROM messages_fts")
        self.conn.commit()
        return cur.rowcount

    def latest_session(self):
        """Most recently active session name (last conversation point)."""
        row = self.conn.execute(
            "SELECT session FROM messages ORDER BY id DESC LIMIT 1").fetchone()
        return row[0] if row else None

    def history(self, session: str, limit: int = 100):
        rows = self.conn.execute(
            "SELECT role,content FROM messages WHERE session=? ORDER BY id DESC LIMIT ?",
            (session, limit)).fetchall()
        return list(reversed(rows))

    def search(self, query: str, limit: int = 20):
        if self.fts:
            try:
                return self.conn.execute(
                    "SELECT session,role,content FROM messages_fts "
                    "WHERE messages_fts MATCH ? LIMIT ?", (query, limit)).fetchall()
            except sqlite3.OperationalError:
                pass
        escaped = query.replace("\\", "\\\\").replace("%", "\\%") \
                       .replace("_", "\\_")
        return self.conn.execute(
            "SELECT session,role,content FROM messages "
            "WHERE content LIKE ? ESCAPE '\\' LIMIT ?",
            (f"%{escaped}%", limit)).fetchall()

    def hybrid_search(self, query: str, limit: int = 20):
        """FTS5 exact hits + TF-IDF semantic recall, merged and ranked.

        Returns [{session, role, content, score, source}] where source is
        'fts', 'semantic' or 'both'. Semantic layer is local TF-IDF over
        Arabic-normalized tokens with synonym expansion — honest local
        approximation of embeddings, no external model call."""
        rows = self.conn.execute(
            "SELECT id,session,role,content FROM messages").fetchall()
        if not rows or not (query or "").strip():
            return []
        docs = [_tokens(r[3]) for r in rows]
        df = Counter()
        for doc in docs:
            df.update(set(doc))
        n = len(rows)

        def vec(tokens):
            counts = Counter(tokens)
            return {t: (1 + math.log(c)) * math.log(1 + n / (1 + df.get(t, 0)))
                    for t, c in counts.items()}

        qvec = vec(_expand(_tokens(query)))
        qnorm = math.sqrt(sum(v * v for v in qvec.values())) or 1.0
        scores = {}
        for (mid, session, role, content), doc in zip(rows, docs):
            dvec = vec(doc)
            dot = sum(qvec[t] * dvec.get(t, 0.0) for t in qvec)
            if dot <= 0:
                continue
            dnorm = math.sqrt(sum(v * v for v in dvec.values())) or 1.0
            scores[mid] = {"session": session, "role": role,
                           "content": content, "score": round(dot / (qnorm * dnorm), 4),
                           "source": "semantic"}
        for session, role, content in self.search(query, limit=limit * 2):
            match = next((r for r in rows if r[1] == session and r[3] == content),
                         None)
            if match and match[0] in scores:
                scores[match[0]]["score"] = round(scores[match[0]]["score"] + 0.5, 4)
                scores[match[0]]["source"] = "both"
            elif match:
                scores[match[0]] = {"session": session, "role": role,
                                    "content": content, "score": 0.5,
                                    "source": "fts"}
        return sorted(scores.values(), key=lambda r: -r["score"])[:limit]

    def close(self):
        self.conn.close()


def compact(messages, max_chars: int = 24000, keep_last: int = 6, summarizer=None):
    """Auto-compaction: summarize older turns when context grows too large.

    messages: list of objects/dicts with role+content. Returns new list.
    """
    def _get(m, k):
        return m[k] if isinstance(m, dict) else getattr(m, k)

    total = sum(len(_get(m, "content")) for m in messages)
    if total <= max_chars or len(messages) <= keep_last + 1:
        return list(messages)
    head = [m for m in messages if _get(m, "role") == "system"][:1]
    body = [m for m in messages if _get(m, "role") != "system"]
    old, recent = body[:-keep_last], body[-keep_last:]
    if summarizer:
        summary = summarizer(old)
    else:
        lines = []
        for m in old:
            first = _get(m, "content").strip().splitlines()[0][:160] if _get(m, "content").strip() else ""
            if first:
                lines.append(f"- {_get(m, 'role')}: {first}")
        summary = "Summary of earlier conversation:\n" + "\n".join(lines[-40:])
    from .providers import Message
    return head + [Message("system", summary)] + recent


class Memory:
    """One profile's tiered memory."""

    def __init__(self, profile_dir: Path):
        self.dir = Path(profile_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.soul = BoundedFile(self.dir / "SOUL.md")
        self.facts = BoundedFile(self.dir / "MEMORY.md")
        self.user = BoundedFile(self.dir / "USER.md")
        self.sessions = SessionStore(self.dir / "sessions.db")

    def snapshot(self) -> str:
        """Frozen snapshot injected into the system prompt."""
        parts = []
        for title, f in (("SOUL", self.soul), ("MEMORY", self.facts), ("USER", self.user)):
            text = f.read().strip()
            if text:
                parts.append(f"## {title}\n{text}")
        return "\n\n".join(parts)
