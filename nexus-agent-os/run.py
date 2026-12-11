#!/usr/bin/env python3
"""NEXUS Agent OS entry point.

Usage:
  python3 run.py                 # CLI chat (mock brain unless configured)
  python3 run.py --web           # dashboard on http://127.0.0.1:8765
  python3 run.py --task "..."    # one-shot task
  python3 run.py --profile work  # isolated profile
  python3 run.py --daemon        # 24/7 background: cron + queue + Telegram

--web/--daemon run under a keep-alive watchdog by default: if the
server child crashes or hangs (dead /healthz) it is restarted
automatically with state/settings preserved on disk. --no-watchdog
(or NEXUS_NO_WATCHDOG=1) disables it; systemd/Docker restart policy
covers the supervisor itself.
"""
import argparse
from pathlib import Path

from nexus_os import Agent, Config, CronScheduler, Profile, build_registry
from nexus_os import provider_settings as ps
from nexus_os.gateway import CLIAdapter, Gateway
from nexus_os.tools import DockerBackend, LocalBackend, SSHBackend

ROOT = Path(__file__).resolve().parent


def build_agent(profile_name="default"):
    config = Config(ROOT)
    profile = Profile(ROOT, profile_name)
    # Seed shared example skills into a fresh profile.
    if not profile.skills.list_skills() and (ROOT / "skills").exists():
        import shutil
        for skill_dir in (ROOT / "skills").iterdir():
            if skill_dir.is_dir():
                shutil.copytree(skill_dir, profile.dir / "skills" / skill_dir.name,
                                dirs_exist_ok=True)

    backend_name = config.get("execution.backend", "local")
    backend = {"local": LocalBackend(),
               "docker": DockerBackend(config.get("execution.docker_image", "python:3.12-slim")),
               "ssh": SSHBackend(config.get("execution.ssh_host", ""))}.get(backend_name, LocalBackend())

    def approve(command):
        print(f"\n⚠️ أمر خطير يحتاج موافقة:\n{command}")
        return input("تنفيذ؟ [y/N] ").strip().lower() == "y"

    # Brain slots (main/subagent/summarizer) resolve from .env
    # (LLM_* / LLM_MAIN_* ...), then config.yaml, then preset defaults.
    # Dashboard provider changes rewrite .env and hot-swap these live.
    registry = build_registry(profile.workspace, backend=backend, approve=approve)
    if config.get("plugins.enabled", False):
        from nexus_os.plugins import load_plugins
        print("plugins:", load_plugins(registry, ROOT / "plugins"))
    main_brain = ps.provider_for_slot(config, "main")
    agent = Agent(main_brain, registry,
                  memory=profile.memory, skills=profile.skills,
                  subagent_provider=ps.provider_for_slot(config, "subagent"),
                  summarizer_provider=ps.provider_for_slot(config, "summarizer"),
                  fast_provider=ps.provider_for_slot(config, "summarizer"),
                  critic_provider=(main_brain if config.get(
                      "verify.model_critic", False) else None),
                  routing=bool(config.get("routing.enabled", True)),
                  verify=bool(config.get("verify.enabled", True)),
                  max_steps=int(config.get("agent.max_steps", 12)),
                  max_context_chars=int(config.get("agent.max_context_chars", 24000)))
    scheduler = CronScheduler(profile.dir / "cron.json")
    return config, profile, agent, scheduler


def main():
    parser = argparse.ArgumentParser(description="NEXUS Agent OS")
    parser.add_argument("--web", action="store_true", help="run dashboard")
    parser.add_argument("--task", help="one-shot task")
    parser.add_argument("--profile", default="default")
    parser.add_argument("--host", default=None,
                        help="bind host (default NEXUS_HOST or 127.0.0.1; "
                             "keep loopback behind a reverse proxy)")
    parser.add_argument("--port", type=int, default=None,
                        help="port (default NEXUS_PORT/PORT or 8765)")
    parser.add_argument("--daemon", action="store_true",
                        help="background loop: cron delivery + task queue + Telegram polling")
    parser.add_argument("--single", action="store_true",
                        help="legacy single-owner dashboard (no login)")
    parser.add_argument("--watchdog", action="store_true",
                        help="keep-alive supervisor (default for "
                             "--web/--daemon)")
    parser.add_argument("--no-watchdog", action="store_true",
                        help="run the server directly, no auto-restart")
    args = parser.parse_args()

    import os
    import sys
    # Production guards fail fast in the PARENT too: a misconfigured
    # server must exit with the reason, not restart-loop under the
    # watchdog hiding it.
    if args.web and os.environ.get("NEXUS_ENV") == "production":
        if args.single:
            sys.exit("NEXUS_ENV=production refuses --single "
                     "(no-login dashboard must never be public)")
        if not (os.environ.get("NEXUS_MASTER_KEY")
                or os.environ.get("NEXUS_MASTER_KEY_FILE")):
            sys.exit("NEXUS_ENV=production requires NEXUS_MASTER_KEY "
                     "or NEXUS_MASTER_KEY_FILE (see DEPLOY.md)")
    supervised = (args.web or args.daemon) and not args.no_watchdog \
        and os.environ.get("NEXUS_NO_WATCHDOG") != "1" \
        and os.environ.get("NEXUS_WATCHDOG_CHILD") != "1"
    if supervised:
        from nexus_os.watchdog import supervise
        health_url = None
        if args.web:
            host = args.host or os.environ.get("NEXUS_HOST") or "127.0.0.1"
            port = args.port or int(os.environ.get("NEXUS_PORT")
                                    or os.environ.get("PORT") or 8765)
            probe_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
            health_url = f"http://{probe_host}:{port}/healthz"
        status_path = (ROOT / "profiles" / args.profile / "watchdog.json")
        print("[watchdog] keep-alive on — server auto-restarts on "
              "crash/hang (state preserved on disk)", flush=True)
        sys.exit(supervise(
            [sys.executable, str(ROOT / "run.py"), *sys.argv[1:]],
            health_url=health_url, status_path=status_path,
            env_extra={"NEXUS_PROFILE": args.profile}))

    # External Postgres (Neon) durable state: restore accounts/memory
    # before anything opens them; background-sync changes back. No-op
    # when DATABASE_URL is unset (local SQLite/files, as before).
    pgstore = None
    if args.web or args.daemon:
        from nexus_os.pgstore import PgStateStore
        pgstore = PgStateStore(ROOT)
        if pgstore.enabled:
            try:
                info = pgstore.bootstrap()
                print(f"[pgstore] external Postgres state: {info}",
                      flush=True)
                pgstore.start_background()
                import atexit
                atexit.register(pgstore.stop)
            except Exception as e:  # type only: message may hold the URL
                print(f"[pgstore] WARNING bootstrap failed "
                      f"({type(e).__name__}); continuing on local state, "
                      "background sync will retry", flush=True)
                pgstore.start_background()
    config, profile, agent, scheduler = build_agent(args.profile)
    if args.daemon:
        run_daemon(config, profile, agent, scheduler)
    elif args.task:
        print(agent.run(args.task))
    elif args.web:
        import os
        import sys
        from nexus_os.dashboard import serve
        production = os.environ.get("NEXUS_ENV") == "production"
        if production:
            # Public multi-user deployment guards (see DEPLOY.md):
            # never the no-login single-owner dashboard, master key
            # must be operator-supplied, private-URL fetches blocked.
            if args.single:
                sys.exit("NEXUS_ENV=production refuses --single "
                         "(no-login dashboard must never be public)")
            if not (os.environ.get("NEXUS_MASTER_KEY")
                    or os.environ.get("NEXUS_MASTER_KEY_FILE")):
                sys.exit("NEXUS_ENV=production requires NEXUS_MASTER_KEY "
                         "or NEXUS_MASTER_KEY_FILE (see DEPLOY.md)")
            os.environ.setdefault("NEXUS_BLOCK_PRIVATE_URLS", "1")
            import shutil
            if not shutil.which("bwrap"):
                print("WARNING: bubblewrap (bwrap) not found — tenant "
                      "terminal sandbox falls back to weaker isolation. "
                      "Install bubblewrap before public launch.",
                      flush=True)
        host = args.host or os.environ.get("NEXUS_HOST") or "127.0.0.1"
        port = args.port or int(os.environ.get("NEXUS_PORT")
                                or os.environ.get("PORT") or 8765)
        from nexus_os import social as _soc
        scheduler.start(agent, notify=_soc.background_notify(profile))
        tenants = bridge = None
        if not args.single:
            from nexus_os.bridge import Bridge
            from nexus_os.tenants import TenantStore
            tenants, bridge = TenantStore(ROOT), Bridge(ROOT)
        token = config.secret(config.get("dashboard.token_env", "") or "")
        serve(agent, profile, scheduler, host=host, port=port, token=token,
              config=config, tenants=tenants, bridge=bridge)
    else:
        CLIAdapter(Gateway(agent)).repl()


def run_daemon(config, profile, agent, scheduler):
    """24/7 background loop. Honest limit: work runs only while this
    process lives — keep it under systemd/tmux/nohup for true 24/7."""
    import os
    import time as _time
    from nexus_os.gateway import TelegramAdapter, WhatsAppAdapter
    from nexus_os.scenarios import ScenarioEngine

    engine = ScenarioEngine(agent, profile.dir)
    gateway = Gateway(agent, queue=engine.queue)
    telegram = TelegramAdapter(gateway, token=os.environ.get("TELEGRAM_BOT_TOKEN"))
    whatsapp = WhatsAppAdapter(gateway, token=os.environ.get("WHATSAPP_TOKEN"),
                               phone_id=os.environ.get("WHATSAPP_PHONE_ID"),
                               queue=engine.queue)
    outbox = profile.dir / "outbox.log"

    def notify(source, chat_id, text):
        # Deliver while the user is away; always keep a local record.
        with outbox.open("a", encoding="utf-8") as fh:
            fh.write(f"[{source}:{chat_id}] {text}\n---\n")
        if source == "telegram" and telegram.token and chat_id:
            telegram._api("sendMessage", {"chat_id": chat_id, "text": text[:4000]})
        elif source == "whatsapp" and chat_id:
            whatsapp.send(chat_id, text)

    from nexus_os import social as _soc
    _deliver = _soc.background_notify(profile)
    def notify_all(source, chat_id, text):
        notify(source, chat_id, text)  # env-token adapters + local log
        _deliver(source, chat_id, text)         # dashboard-linked bot channels
    engine.queue.notify = notify_all
    scheduler.start(agent, notify=notify_all)
    engine.queue.start_worker(agent)
    print("NEXUS daemon: cron + background queue running "
          f"(telegram: {telegram.status()}; whatsapp: {whatsapp.status()})",
          flush=True)
    print("يعمل ما دامت هذه العملية حية — شغّله بـ systemd/nohup لاستمرارية كاملة",
          flush=True)
    offset = None
    try:
        while True:
            (profile.dir / "daemon.heartbeat").write_text(
                str(_time.time()), encoding="utf-8")
            if telegram.token:
                try:
                    offset = telegram.poll_once(offset)
                except Exception as e:
                    print("telegram poll error:", str(e)[:200], flush=True)
                    _time.sleep(10)
            else:
                _time.sleep(30)
    except KeyboardInterrupt:
        scheduler.stop()
        engine.queue.stop()
        print("daemon stopped")


if __name__ == "__main__":
    main()
