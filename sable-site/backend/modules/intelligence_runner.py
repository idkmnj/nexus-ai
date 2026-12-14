#!/usr/bin/env python3
"""Isolated runner for curated local intelligence tools.

Executed only with the inspected sable-intelligence virtualenv. Input and
output are JSON on stdin/stdout so the stdlib backend never imports third-party
packages into its own process.
"""
import hashlib
import json
import math
import re
import sqlite3
import sys


def extract_html(payload):
    import trafilatura

    html = str(payload.get("html") or "")
    if not html.strip():
        raise ValueError("html required")
    if len(html) > 2_000_000:
        raise ValueError("html too large (max 2MB)")
    text = trafilatura.extract(
        html,
        url=str(payload.get("url") or "") or None,
        include_comments=False,
        include_tables=True,
        favor_precision=True,
        output_format="markdown",
    )
    metadata = trafilatura.extract_metadata(html)
    return {
        "text": (text or "")[:30000],
        "chars": len(text or ""),
        "metadata": {
            "title": getattr(metadata, "title", None),
            "author": getattr(metadata, "author", None),
            "date": getattr(metadata, "date", None),
            "sitename": getattr(metadata, "sitename", None),
            "language": getattr(metadata, "language", None),
        },
        "tool": "trafilatura",
    }


def _embedding(text, dims=128):
    vector = [0.0] * dims
    tokens = re.findall(r"[A-Za-z0-9_]+|[\u0600-\u06FF]+", str(text).lower())
    for token in tokens:
        digest = hashlib.sha256(token.encode("utf-8")).digest()
        index = int.from_bytes(digest[:2], "little") % dims
        vector[index] += 1.0 if digest[2] % 2 == 0 else -1.0
    norm = math.sqrt(sum(value * value for value in vector)) or 1.0
    return [value / norm for value in vector]


def vector_search(payload):
    import sqlite_vec

    items = payload.get("items") or []
    query = str(payload.get("query") or "")
    limit = max(1, min(int(payload.get("limit") or 5), 20))
    if not query.strip():
        raise ValueError("query required")
    if len(items) > 2000:
        raise ValueError("too many memory items (max 2000)")
    conn = sqlite3.connect(":memory:")
    conn.enable_load_extension(True)
    sqlite_vec.load(conn)
    conn.enable_load_extension(False)
    conn.execute("CREATE VIRTUAL TABLE memory_vec USING vec0(embedding float[128])")
    by_rowid = {}
    for rowid, item in enumerate(items, start=1):
        text = f"{item.get('title', '')} {item.get('content', '')} {item.get('tags', '')}"
        conn.execute(
            "INSERT INTO memory_vec(rowid, embedding) VALUES (?, ?)",
            (rowid, json.dumps(_embedding(text))),
        )
        by_rowid[rowid] = item
    if not items:
        return {"items": [], "indexed": 0, "tool": "sqlite-vec", "embedding": "local-token-hashing-128"}
    rows = conn.execute(
        "SELECT rowid, distance FROM memory_vec WHERE embedding MATCH ? ORDER BY distance LIMIT ?",
        (json.dumps(_embedding(query)), limit),
    ).fetchall()
    return {
        "items": [{**by_rowid[rowid], "distance": distance} for rowid, distance in rows],
        "indexed": len(items),
        "tool": "sqlite-vec",
        "embedding": "local-token-hashing-128",
    }


def property_test(payload):
    """Run a bounded Hypothesis check for a known pure-function shape."""
    import importlib.util
    from pathlib import Path

    from hypothesis import given, settings, strategies as st

    path = Path(str(payload.get("path") or "")).resolve()
    function_name = str(payload.get("function") or "")
    kind = str(payload.get("kind") or "")
    spec = importlib.util.spec_from_file_location("sable_solution", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    function = getattr(module, function_name)
    checks = {
        "factorial": (
            st.integers(min_value=0, max_value=30),
            lambda n: function(n) == math.factorial(n),
        ),
        "fibonacci": (
            st.integers(min_value=0, max_value=50),
            lambda n: function(n) >= 0 and (n < 2 or function(n) == function(n - 1) + function(n - 2)),
        ),
        "is_prime": (
            st.integers(min_value=-10, max_value=500),
            lambda n: function(n) == (n >= 2 and all(n % d for d in range(2, int(n**0.5) + 1))),
        ),
        "is_palindrome": (
            st.text(max_size=40),
            lambda text: function(text) == function(text[::-1]),
        ),
        "reverse_text": (
            st.text(max_size=80),
            lambda text: function(function(text)) == text,
        ),
        "add": (
            st.tuples(st.integers(-10000, 10000), st.integers(-10000, 10000)),
            lambda pair: function(pair[0], pair[1]) == pair[0] + pair[1] == function(pair[1], pair[0]),
        ),
    }
    if kind not in checks:
        return {"status": "skipped", "reason": f"no safe property template for {kind or function_name}",
                "tool": "hypothesis", "examples": 0}
    strategy, invariant = checks[kind]
    examples = max(10, min(int(payload.get("examples") or 100), 500))

    @settings(max_examples=examples, deadline=None, database=None)
    @given(strategy)
    def check(value):
        assert invariant(value)

    check()
    return {"status": "passed", "tool": "hypothesis", "kind": kind, "examples": examples}


def fsrs_review(payload):
    """FSRS spaced-repetition scheduling (py-fsrs, MIT) in the isolated venv."""
    from datetime import datetime, timezone
    from fsrs import Card, Rating, Scheduler
    ratings = {"again": Rating.Again, "hard": Rating.Hard,
               "good": Rating.Good, "easy": Rating.Easy}
    rating = ratings.get(str(payload.get("rating") or "good").lower())
    if rating is None:
        raise ValueError("rating must be again|hard|good|easy")
    card = Card.from_dict(payload["card"]) if payload.get("card") else Card()
    when = payload.get("when")
    moment = (datetime.fromisoformat(str(when).replace("Z", "+00:00"))
              if when else datetime.now(timezone.utc))
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    card, _log = Scheduler().review_card(card, rating, moment)
    return {"card": card.to_dict(), "due": card.due.isoformat(),
            "stability": card.stability, "difficulty": card.difficulty,
            "tool": "py-fsrs", "license": "MIT"}


def main():
    payload = json.loads(sys.stdin.read() or "{}")
    operation = payload.pop("operation", "")
    operations = {
        "extract_html": extract_html,
        "vector_search": vector_search,
        "property_test": property_test,
        "fsrs_review": fsrs_review,
    }
    if operation not in operations:
        raise ValueError(f"unknown operation: {operation}")
    print(json.dumps(operations[operation](payload), ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # JSON error for the backend; no traceback or secrets.
        print(json.dumps({"error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
        raise SystemExit(1)
