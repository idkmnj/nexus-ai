"""Cron scheduler: interval and daily jobs persisted to JSON.

A job is {id, name, prompt, every_seconds | daily_at "HH:MM", enabled,
last_run}. run_due(agent) executes due jobs through the agent and returns
results; a background thread loop is provided for long-running use.
"""
import json
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path


class CronScheduler:
    def __init__(self, store_path: Path):
        self.store_path = Path(store_path)
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        self.jobs = self._load()
        self._stop = threading.Event()

    def _load(self):
        if self.store_path.exists():
            try:
                return json.loads(self.store_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                return []
        return []

    def _save(self):
        self.store_path.write_text(json.dumps(self.jobs, ensure_ascii=False, indent=2),
                                   encoding="utf-8")

    def add(self, name: str, prompt: str, every_seconds=None, daily_at=None,
            notify_source=None, notify_chat_id=None) -> dict:
        if every_seconds is not None:
            every_seconds = int(every_seconds)
            if not 60 <= every_seconds <= 30 * 24 * 3600:
                raise ValueError("every_seconds must be 60..2592000")
        if daily_at is not None:
            hh, _, mm = str(daily_at).partition(":")
            if not (hh.isdigit() and mm.isdigit()
                    and 0 <= int(hh) <= 23 and 0 <= int(mm) <= 59):
                raise ValueError("daily_at must be HH:MM")
            daily_at = f"{int(hh):02d}:{int(mm):02d}"
        job = {"id": uuid.uuid4().hex[:8], "name": str(name)[:120],
               "prompt": str(prompt)[:4000],
               "every_seconds": every_seconds, "daily_at": daily_at,
               "enabled": True, "last_run": None,
               "notify_source": notify_source,
               "notify_chat_id": notify_chat_id}
        self.jobs.append(job)
        self._save()
        return job

    def remove(self, job_id: str) -> bool:
        before = len(self.jobs)
        self.jobs = [j for j in self.jobs if j["id"] != job_id]
        self._save()
        return len(self.jobs) < before

    def _due(self, job, now: float) -> bool:
        if not job.get("enabled"):
            return False
        last = job.get("last_run")
        if job.get("every_seconds"):
            return last is None or now - last >= job["every_seconds"]
        if job.get("daily_at"):
            hh, mm = (int(x) for x in job["daily_at"].split(":"))
            today = datetime.fromtimestamp(now).replace(hour=hh, minute=mm, second=0)
            return now >= today.timestamp() and (last is None or last < today.timestamp())
        return False

    def run_due(self, agent, now=None, notify=None):
        now = now or time.time()
        results = []
        for job in self.jobs:
            if self._due(job, now):
                answer = agent.run(job["prompt"], session=f"cron-{job['id']}")
                job["last_run"] = now
                results.append({"job": job["name"], "answer": answer})
                if notify and job.get("notify_source"):
                    try:  # deliver while user is away (daemon process)
                        notify(job["notify_source"],
                               job.get("notify_chat_id") or "",
                               f"⏰ {job['name']}\n{answer}")
                    except Exception:
                        pass
        if results:
            self._save()
        return results

    def start(self, agent, tick_seconds: int = 30, notify=None):
        if getattr(self, "_thread", None) is not None and self._thread.is_alive():
            return self._thread  # idempotent: one loop per scheduler
        self._stop.clear()
        def _loop():
            while not self._stop.is_set():
                try:
                    self.run_due(agent, notify=notify)
                except Exception:
                    pass  # scheduler must survive a failing job
                self._stop.wait(tick_seconds)

        thread = threading.Thread(target=_loop, daemon=True)
        self._thread = thread
        thread.start()
        return thread

    def stop(self):
        self._stop.set()
