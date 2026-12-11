#!/usr/bin/env python3
"""NEXUS Desktop Companion — light client the user installs on THEIR device.

Pair once with a code from the web dashboard, then it long-polls the
server and executes routed terminal/file tools locally — only inside
folders the user whitelists, and only after local Allow/Deny approval
for sensitive commands. Stdlib only. See ../PROTOCOL.md.

Usage:
  python3 companion.py pair --server https://host --code XXXX-XXXX-XXXX \
      --allow ~/projects --allow ~/Documents/nexus
  python3 companion.py run            # poll + execute (Ctrl+C stops)
  python3 companion.py status
  python3 companion.py disconnect     # forget token locally (revoke in UI too)
Config: ~/.nexus-companion.json (chmod 600; holds the device token).
"""
import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

CONFIG = Path.home() / ".nexus-companion.json"
DANGEROUS_HINTS = ("rm -rf", "mkfs", "shutdown", "reboot", "dd if=",
                   "chmod -R 777", "curl", "wget")


def load_config() -> dict:
    if CONFIG.exists():
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    return {}


def save_config(cfg: dict):
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=1),
                      encoding="utf-8")
    os.chmod(CONFIG, 0o600)


def http(server, path, token=None, data=None, timeout=35):
    req = urllib.request.Request(
        server.rstrip("/") + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Content-Type": "application/json",
                 **({"Authorization": f"Bearer {token}"} if token else {})},
        method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


class Executor:
    """Executes routed tools inside whitelisted folders only."""

    def __init__(self, allowed_folders, approve=None):
        self.allowed = [Path(p).expanduser().resolve() for p in allowed_folders]
        if not self.allowed:
            raise ValueError("no allowed folders configured")
        for p in self.allowed:
            p.mkdir(parents=True, exist_ok=True)
        self.approve = approve or self._ask_cli

    @staticmethod
    def _ask_cli(description: str) -> bool:
        print(f"\n⚠️ طلب حساس من وكيلك:\n{description}")
        return input("السماح؟ Allow / Deny [y/N] ").strip().lower() in ("y", "yes")

    def _safe(self, rel: str) -> Path:
        p = Path(rel).expanduser()
        p = p.resolve() if p.is_absolute() else (self.allowed[0] / p).resolve()
        if not any(p == base or base in p.parents for base in self.allowed):
            raise ValueError(f"path outside allowed folders: {rel}")
        return p

    def run(self, cmd: dict) -> str:
        tool, args = cmd["tool"], cmd.get("args") or {}
        # Terminal/python on the owner's device can reach anything the
        # owner can — ALWAYS Allow/Deny, whatever the server flagged.
        sensitive = bool(cmd.get("sensitive")) or tool in (
            "file_write", "file_delete", "terminal", "python_exec")
        if sensitive and not self.approve(f"{tool}: {args}"):
            return "DENIED by device owner (Allow/Deny)."
        if tool == "terminal":
            proc = subprocess.run(
                str(args["command"]), shell=True, cwd=str(self.allowed[0]),
                capture_output=True, text=True,
                timeout=min(int(args.get("timeout", 60)), 300),
                env={**os.environ})  # owner's device, owner's env
            return (proc.stdout + proc.stderr).strip()[:30000] or \
                f"(exit {proc.returncode})"
        if tool == "python_exec":
            proc = subprocess.run(
                [sys.executable, "-c", str(args["code"])],
                cwd=str(self.allowed[0]), capture_output=True, text=True,
                timeout=min(int(args.get("timeout", 30)), 300))
            return (proc.stdout + proc.stderr).strip()[:30000] or \
                f"(exit {proc.returncode})"
        if tool == "file_read":
            return self._safe(args["path"]).read_text(encoding="utf-8")[:20000]
        if tool == "file_write":
            p = self._safe(args["path"])
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(str(args["content"]), encoding="utf-8")
            return f"Wrote {len(str(args['content']))} chars to {args['path']}"
        if tool == "file_delete":
            p = self._safe(args["path"])
            if p in self.allowed or p.is_dir():
                raise ValueError("refusing to delete folder/root")
            p.unlink()
            return f"Deleted {args['path']}"
        if tool == "code_search":
            glob = str(args.get("glob", "*.py"))
            # A glob like ../*.py would escape the allowed folders.
            if "/" in glob or "\\" in glob or ".." in glob:
                return "ERROR: glob must be a plain filename pattern"
            hits = []
            for base in self.allowed:
                for f in base.rglob(glob):
                    # Symlinked files/dirs must not leak outside content.
                    try:
                        resolved = f.resolve()
                    except OSError:
                        continue
                    if not any(resolved == b or b in resolved.parents
                               for b in self.allowed):
                        continue
                    try:
                        for i, line in enumerate(
                                f.read_text(encoding="utf-8",
                                            errors="ignore").splitlines(), 1):
                            if str(args["pattern"]) in line:
                                hits.append(f"{f}:{i}: {line.strip()[:160]}")
                    except OSError:
                        continue
            return "\n".join(hits[:100]) or "No matches."
        raise ValueError(f"unknown tool {tool}")


def cmd_pair(args):
    if args.server.startswith("http://") and not any(
            h in args.server for h in ("127.0.0.1", "localhost")):
        print("⚠️ تحذير: الخادم عبر HTTP غير مشفّر — رمز الجهاز والأوامر "
              "مكشوفة على الشبكة. استخدم HTTPS في الإنتاج.")
    allowed = [str(Path(a).expanduser().resolve()) for a in
               (args.allow or [str(Path.home() / "nexus-workspace")])]
    result = http(args.server, "/api/companion/pair", data={
        "code": args.code, "device_name": args.name,
        "allowed_folders": allowed})  # shown in owner's dashboard only
    cfg = {"server": args.server, "device_token": result["device_token"],
           "device_id": result.get("device_id"), "allowed_folders": allowed}
    save_config(cfg)
    print("✅ اقترن الجهاز. المجلدات المسموحة:", cfg["allowed_folders"])
    print("شغّل: python3 companion.py run")


def cmd_run(args):
    cfg = load_config()
    if not cfg.get("device_token"):
        sys.exit("غير مقترن بعد: شغّل pair أولاً")
    executor = Executor(cfg["allowed_folders"])
    print(f"🟢 المرافق متصل بـ {cfg['server']} — بانتظار أوامر (Ctrl+C للإيقاف)")
    while True:
        try:
            poll = http(cfg["server"], "/api/companion/poll",
                        token=cfg["device_token"], timeout=35)
        except urllib.error.HTTPError as e:
            if e.code == 401:
                sys.exit("🚫 فُصل هذا الجهاز من لوحة التحكم (التوكن ملغى). "
                         "ولّد كود اقتران جديداً للربط مجدداً.")
            print("انقطع الاتصال، إعادة محاولة...", e)
            time.sleep(5)
            continue
        except Exception as e:
            print("انقطع الاتصال، إعادة محاولة...", e)
            time.sleep(5)
            continue
        cmd = poll.get("command")
        if not cmd:
            continue
        print(f"▶ {cmd['tool']} {cmd.get('args')}")
        try:
            output, ok = executor.run(cmd), True
        except Exception as e:
            output, ok = str(e), False
        http(cfg["server"], "/api/companion/result", token=cfg["device_token"],
             data={"id": cmd["id"], "ok": ok, "output": output})


def main():
    parser = argparse.ArgumentParser(description="NEXUS Desktop Companion")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pair")
    p.add_argument("--server", required=True)
    p.add_argument("--code", required=True)
    p.add_argument("--name", default="my-device")
    p.add_argument("--allow", action="append",
                   help="allowed folder (repeatable)")
    p.set_defaults(fn=cmd_pair)
    sub.add_parser("run").set_defaults(fn=cmd_run)
    sub.add_parser("disconnect").set_defaults(fn=lambda a: (
        CONFIG.unlink(missing_ok=True),
        print("🚫 نُسي التوكن محلياً. افصل الجهاز أيضاً من لوحة التحكم "
              "لإلغائه على الخادم.")))
    sub.add_parser("status").set_defaults(
        fn=lambda a: print(json.dumps(
            {k: ("••••" if k == "device_token" else v)
             for k, v in load_config().items()}, ensure_ascii=False, indent=1)))
    args = parser.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
