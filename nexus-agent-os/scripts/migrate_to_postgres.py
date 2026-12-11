#!/usr/bin/env python3
"""One-shot migration: local users/ + profiles/ -> Postgres (Neon).

Usage: DATABASE_URL='postgresql://...' python3 scripts/migrate_to_postgres.py
The URL is read from the environment only and never printed.
Safe to re-run: only changed files upload (sha256 compare).
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from nexus_os.pgstore import PgStateStore  # noqa: E402


def main():
    if not os.environ.get("DATABASE_URL"):
        sys.exit("DATABASE_URL is not set (see NEON-DEPLOY.md)")
    store = PgStateStore(ROOT)
    try:
        info = store.sync()
    except Exception as e:  # type only: message may contain the URL
        sys.exit(f"migration failed ({type(e).__name__}); "
                 "check DATABASE_URL / network / master key")
    print(f"migrated: {info['uploaded']} uploaded, "
          f"{info['deleted']} deleted, {info['files']} files total")


if __name__ == "__main__":
    main()
