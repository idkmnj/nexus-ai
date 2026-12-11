"""Metrics + self-healing retry/cleanup (mirror of metrics.js).

Counters/latency only — never prompts, replies, user ids, or keys.
Retry is transient-only with bounded attempts/backoff and a cleanup
hook; policy/blocked errors are never retried. Self-correction loop
runs, verifies, feeds failure back, within a hard round limit.
"""
import re
import threading
import time

from .security import redact

_lock = threading.Lock()
_counters = {}
_latencies = {}
_started = time.time()
_TRANSIENT = re.compile(
    r"(timeout|timed out|ECONNRESET|ECONNREFUSED|EAI_AGAIN|429|502|"
    r"503|504|rate limit|overloaded)", re.I)


def record_metric(name, ok=True, ms=None):
    key = str(name or "unknown")[:60]
    with _lock:
        if key not in _counters and len(_counters) >= 64:
            return
        c = _counters.setdefault(key, {"total": 0, "ok": 0, "fail": 0})
        c["total"] += 1
        c["ok" if ok else "fail"] += 1
        if isinstance(ms, (int, float)):
            arr = _latencies.setdefault(key, [])
            arr.append(max(0, min(ms, 600_000)))
            del arr[:-200]


def metrics_snapshot():
    with _lock:
        out = {}
        for name, c in _counters.items():
            arr = sorted(_latencies.get(name, []))
            out[name] = {**c,
                         "successRate": round(1000 * c["ok"] / c["total"]) / 10
                         if c["total"] else 100,
                         "latencyMs": {
                             "avg": round(sum(arr) / len(arr)),
                             "p95": arr[min(len(arr) - 1,
                                            int(len(arr) * 0.95))],
                             "max": arr[-1], "samples": len(arr)}
                         if arr else None}
        return {"metrics": out,
                "uptimeSec": int(time.time() - _started)}


def reset_metrics():
    with _lock:
        _counters.clear()
        _latencies.clear()


def with_retry(fn, name="operation", max_attempts=3, base_delay=0.25,
               max_delay=4.0, cleanup=None, sleep=time.sleep):
    attempts = max(1, min(int(max_attempts), 5))
    last_error = None
    for attempt in range(1, attempts + 1):
        started = time.time()
        try:
            result = fn(attempt)
            record_metric(name, True, (time.time() - started) * 1000)
            return {"result": result, "attempts": attempt,
                    "healed": attempt > 1}
        except Exception as err:  # noqa: BLE001 - re-raised below
            last_error = err
            record_metric(name, False, (time.time() - started) * 1000)
            status = getattr(err, "status", None)
            retryable = status not in (400, 401, 403, 409, 413, 415) \
                and bool(_TRANSIENT.search(str(err)))
            if not retryable or attempt == attempts:
                break
            sleep(min(base_delay * 2 ** (attempt - 1), max_delay))
        finally:
            if cleanup:
                try:
                    cleanup(attempt)
                except Exception:
                    pass
    raise last_error


def with_self_correction(run, verify, name="self_correction",
                         max_rounds=3):
    rounds = max(1, min(int(max_rounds), 5))
    feedback, last = "", None
    for round_no in range(1, rounds + 1):
        started = time.time()
        last = run(round_no, feedback)
        verdict = verify(last, round_no) or {}
        record_metric(name, bool(verdict.get("ok")),
                      (time.time() - started) * 1000)
        if verdict.get("ok"):
            return {"result": last, "rounds": round_no,
                    "corrected": round_no > 1}
        feedback = redact(str(verdict.get("feedback") or ""))[:1000]
    return {"result": last, "rounds": rounds, "corrected": False,
            "exhausted": True, "feedback": feedback}


def prune_expired(store, now=None):
    now = time.time() if now is None else now
    removed = 0
    for key in list(store):
        value = store[key]
        expires = value.get("expires") if isinstance(value, dict) \
            else value[1] if isinstance(value, (tuple, list)) \
            and len(value) > 1 else None
        if isinstance(expires, (int, float)) and expires < now:
            del store[key]
            removed += 1
    return removed
