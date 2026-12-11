#!/usr/bin/env python3
"""Verify Neon/Postgres state sync + learned-table UUID types. JSON out.
Usage: DATABASE_URL=... python3 scripts/verify_pg.py
Without DATABASE_URL it reports enabled=false (local mode), exit 0.
The connection string is never printed.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from nexus_os.pgstore import PgStateStore, database_url  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def main():
    store = PgStateStore(ROOT)
    result = {"pgstore": store.verify(), "learned_uuid": None}
    if database_url():
        try:
            import psycopg
            with psycopg.connect(database_url(), connect_timeout=15) as conn:
                rows = conn.execute(
                    "SELECT table_name, column_name, data_type "
                    "FROM information_schema.columns WHERE table_name IN "
                    "('learned_patterns','self_capabilities') AND "
                    "column_name IN ('id','user_id') "
                    "ORDER BY table_name, column_name").fetchall()
            types = {(t, c): d for t, c, d in rows}
            result["learned_uuid"] = {
                "types": {f"{t}.{c}": d for (t, c), d in types.items()},
                "ok": len(types) == 4
                and all(d == "uuid" for d in types.values())}
        except Exception as e:  # type only: message may hold the URL
            result["learned_uuid"] = {"ok": False,
                                      "error": type(e).__name__}
    ok = result["pgstore"].get("ok", False) and (
        result["learned_uuid"] is None or result["learned_uuid"]["ok"])
    print(json.dumps({"ok": ok, **result}, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
