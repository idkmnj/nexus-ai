"""Keep-alive supervisor: the dashboard/daemon must not stay dead.

A tiny parent process owns the real server as a child:

- child exits (crash, OOM-kill, SIGKILL)  -> restarted automatically
  with capped exponential backoff (0.5s -> 10s max, reset once the
  child has been healthy for a while);
- child hangs (process alive, /healthz dead) -> after a start-up
  grace period and consecutive failed probes it is terminated and
  restarted;
- supervisor receives SIGTERM/SIGINT -> forwarded to the child, both
  stop cleanly (systemd/Docker stop still works);
- supervisor itself is killed -> the child gets SIGTERM via
  PR_SET_PDEATHSIG on Linux, so no orphan keeps holding the port
  (systemd ``Restart=always`` / Docker ``restart: unless-stopped``
  then bring the pair back).

All durable state (users/, profiles/, .env, settings, sessions,
queues) already lives on disk, so a restart preserves everything;
the supervisor only records its own status JSON (pids, restart
count, last exit) — never environment values or secrets.
"""
import json
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path


def _pdeathsig():
    """Linux: child dies with its supervisor (no orphan on the port)."""
    try:
        import ctypes
        libc = ctypes.CDLL("libc.so.6", use_errno=True)
        libc.prctl(1, signal.SIGTERM)  # PR_SET_PDEATHSIG
    except Exception:
        pass


class Supervisor:
    def __init__(self, command, health_url=None, status_path=None,
                 poll_interval=0.25, health_interval=2.0,
                 health_grace=20.0, unhealthy_threshold=3,
                 backoff_initial=0.5, backoff_max=10.0,
                 healthy_reset=30.0, env_extra=None, log=print):
        self.command = [str(c) for c in command]
        self.health_url = health_url
        self.status_path = Path(status_path) if status_path else None
        self.poll_interval = poll_interval
        self.health_interval = health_interval
        self.health_grace = health_grace
        self.unhealthy_threshold = unhealthy_threshold
        self.backoff_initial = backoff_initial
        self.backoff_max = backoff_max
        self.healthy_reset = healthy_reset
        self.env_extra = env_extra or {}
        self.log = log
        self.child = None
        self.restarts = 0
        self.last_exit_code = None
        self.last_restart_at = None
        self.health = "unknown" if health_url else "not-checked"
        self._stopping = threading.Event()
        self._started_at = None

    # -- status ------------------------------------------------------
    def _write_status(self, state):
        if not self.status_path:
            return
        data = {
            "state": state,
            "supervisor_pid": os.getpid(),
            "child_pid": self.child.pid if self.child else None,
            "restarts": self.restarts,
            "last_exit_code": self.last_exit_code,
            "last_restart_at": self.last_restart_at,
            "child_started_at": self._started_at,
            "health": self.health,
            "health_url": self.health_url,
            "updated_at": time.time(),
        }
        try:
            self.status_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.status_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False),
                           encoding="utf-8")
            os.replace(tmp, self.status_path)
        except OSError:
            pass  # read-only fs: supervision still works, status is bonus

    def status(self):
        return {"state": "stopping" if self._stopping.is_set() else "running",
                "supervisor_pid": os.getpid(),
                "child_pid": self.child.pid if self.child else None,
                "restarts": self.restarts,
                "last_exit_code": self.last_exit_code,
                "health": self.health}

    # -- child lifecycle ---------------------------------------------
    def _spawn(self):
        env = {**os.environ, **self.env_extra,
               "NEXUS_WATCHDOG_CHILD": "1"}
        kwargs = {}
        if sys.platform.startswith("linux"):
            kwargs["preexec_fn"] = _pdeathsig
        self.child = subprocess.Popen(self.command, env=env, **kwargs)
        self._started_at = time.time()
        self.health = "starting" if self.health_url else "not-checked"
        self._write_status("running")
        self.log(f"[watchdog] child pid={self.child.pid} "
                 f"restarts={self.restarts}", flush=True)

    def _probe(self) -> bool:
        try:
            with urllib.request.urlopen(self.health_url, timeout=2) as resp:
                return resp.status == 200
        except Exception:
            return False

    def _terminate_child(self, reason):
        if not self.child or self.child.poll() is not None:
            return
        self.log(f"[watchdog] terminating child pid={self.child.pid}: "
                 f"{reason}", flush=True)
        self.child.terminate()
        try:
            self.child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.child.kill()
            self.child.wait(timeout=5)

    def stop(self):
        self._stopping.set()

    def run(self) -> int:
        """Supervise forever (until SIGTERM/SIGINT). Returns 0 on a
        requested stop; child crashes never end the supervisor."""
        def _signal(_signum, _frame):
            self._stopping.set()
        old_handlers = {}
        if threading.current_thread() is threading.main_thread():
            for sig in (signal.SIGTERM, signal.SIGINT):
                old_handlers[sig] = signal.signal(sig, _signal)
        backoff = self.backoff_initial
        try:
            while not self._stopping.is_set():
                self._spawn()
                failures = 0
                last_probe = 0.0
                healthy_since = None
                while not self._stopping.is_set():
                    code = self.child.poll()
                    if code is not None:
                        self.last_exit_code = code
                        break
                    now = time.time()
                    if (self.health_url
                            and now - self._started_at >= self.health_grace
                            and now - last_probe >= self.health_interval):
                        last_probe = now
                        if self._probe():
                            failures = 0
                            self.health = "ok"
                            if healthy_since is None:
                                healthy_since = now
                            elif now - healthy_since >= self.healthy_reset:
                                backoff = self.backoff_initial
                        else:
                            failures += 1
                            self.health = f"failing ({failures})"
                            healthy_since = None
                            if failures >= self.unhealthy_threshold:
                                self._terminate_child(
                                    "health probe failed "
                                    f"{failures}x ({self.health_url})")
                                self.last_exit_code = self.child.returncode
                                break
                        self._write_status("running")
                    self._stopping.wait(self.poll_interval)
                if self._stopping.is_set():
                    break
                # Child died or was hung: restart fast, capped backoff
                # so a config error cannot spin the CPU, but a transient
                # crash is back in about a second.
                self.restarts += 1
                self.last_restart_at = time.time()
                self.health = "restarting"
                self._write_status("restarting")
                self.log(f"[watchdog] child exited "
                         f"code={self.last_exit_code}; restart "
                         f"#{self.restarts} in {backoff:.1f}s", flush=True)
                if self._stopping.wait(backoff):
                    break
                backoff = min(backoff * 2, self.backoff_max)
        finally:
            self._terminate_child("supervisor stopping")
            self._write_status("stopped")
            for sig, handler in old_handlers.items():
                signal.signal(sig, handler)
        return 0


def supervise(command, health_url=None, status_path=None, **kwargs) -> int:
    return Supervisor(command, health_url=health_url,
                      status_path=status_path, **kwargs).run()


def read_status(status_path) -> dict:
    """Dashboard view of the watchdog (no secrets, pids/counts only)."""
    try:
        data = json.loads(Path(status_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"state": "not-supervised", "restarts": 0,
                "note": "شغّل عبر run.py --web (المراقب مفعّل افتراضياً)"}
    age = time.time() - float(data.get("updated_at") or 0)
    data["status_age_seconds"] = round(age, 1)
    data["supervisor_alive"] = bool(
        data.get("supervisor_pid")
        and _pid_alive(int(data["supervisor_pid"])))
    return data


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except (OSError, ProcessLookupError):
        return False
