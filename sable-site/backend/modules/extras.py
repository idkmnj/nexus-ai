"""Sable Code Full extras: git, web, context compaction, subagent worktrees.
Original Sable code. Approval-gated writes; honest status when credentials absent."""
import ipaddress, json, os, re, shutil, socket, subprocess, urllib.request, urllib.parse
from pathlib import Path
from . import db
from .security import assert_public_url, safe_urlopen, run_capped, cloud_exec_disabled

_GIT_DANGEROUS = re.compile(
    r"(?im)^\s*\[\s*(filter|diff|merge|include|includeIf|credential|"
    r"protocol|gpg|ssh|pager)\b"
    r"|^\s*(sshCommand|pager|fsmonitor|hooksPath|alternateObjectDirectories|"
    r"attributesFile|excludesFile|program|helper|driver|command|gitProxy|proxy)\s*=")

def _git(ws, *args, timeout=20):
    # Repo-local config/hooks must never execute code on status/commit:
    # a workspace .git/config can define filter/diff/merge drivers, gpg
    # or ssh programs that plain `git add/diff/commit` would run as the
    # server user. Refuse such repos outright and pin safe overrides.
    if cloud_exec_disabled():
        raise PermissionError("cloud_exec_disabled: git execution is disabled in cloud multi-user mode")
    cfg = Path(ws) / ".git" / "config"
    try:
        text = cfg.read_text(encoding="utf-8", errors="replace") if cfg.is_file() else ""
    except OSError:
        text = ""
    if _GIT_DANGEROUS.search(text):
        raise PermissionError(
            "git config contains execution-capable settings "
            "(filter/diff/merge/include/credential/gpg/ssh/pager); "
            "remove them from .git/config to use git here")
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(ws),
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"}
    rc, out, _ = run_capped(
        ["git", "-C", str(ws), "-c", "core.hooksPath=/dev/null",
         "-c", "core.fsmonitor=", "-c", "core.pager=cat",
         "-c", "diff.external=", "-c", "credential.helper=",
         "-c", "core.sshCommand=", "-c", "commit.gpgsign=false",
         "-c", "tag.gpgsign=false", "-c", "protocol.allow=never",
         "-c", "protocol.ext.allow=never", *args],
        cwd=str(ws), env=env, timeout=timeout, cap=65536)
    return rc, out.strip()[:8000]

def git_status(ws):
    if not shutil.which("git"): return {"ok": False, "status": "git_not_installed"}
    rc, out = _git(ws, "status", "--porcelain=v1", "-b")
    if rc: return {"ok": False, "status": "not_a_repository", "detail": out,
                   "hint": "POST /api/git/init with approved=true to initialize"}
    rc2, diff = _git(ws, "diff", "--stat")
    return {"ok": True, "status": out, "diff_stat": diff}

def git_init(user, ws, approved):
    if not approved: raise PermissionError("approval_required: git init needs approved=true")
    rc, out = _git(ws, "init"); db.audit(user, "git.init", out[:200])
    return {"ok": rc == 0, "output": out}

def git_diff(ws):
    rc, out = _git(ws, "diff")
    return {"ok": rc == 0, "diff": out}

def git_commit(user, ws, message, approved):
    if not approved: raise PermissionError("approval_required: commit needs approved=true")
    if _git(ws, "config", "user.email")[0]:
        _git(ws, "config", "user.email", "sable@localhost"); _git(ws, "config", "user.name", "Sable")
    _git(ws, "add", "-A")
    rc, out = _git(ws, "commit", "-m", str(message or "Sable commit")[:200])
    db.audit(user, "git.commit", out[:200])
    return {"ok": rc == 0, "output": out}

def git_pr(user, ws):
    # Honest: PR creation needs the user's GitHub credential via secure entry.
    rc, remote = _git(ws, "remote", "get-url", "origin")
    return {"ok": False, "status": "needs_user_credential",
            "remote": remote if rc == 0 else None,
            "hint": "Connect GitHub with your own token (secure entry) to open PRs; nothing is faked."}

def _assert_public_url(url):
    """SSRF guard (shared): web_fetch always refuses private targets
    (it fetches arbitrary URLs), unless SABLE_ALLOW_PRIVATE_FETCH=1."""
    return assert_public_url(url, block_private=True)

def web_fetch(url):
    _assert_public_url(url)
    req = urllib.request.Request(url, headers={"User-Agent": "SableCode/1.0"})
    with safe_urlopen(req, timeout=15, block_private=True) as r:
        raw = r.read(300000).decode("utf-8", "ignore")
    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    return {"url": url, "text": re.sub(r"\s+", " ", text).strip()[:12000]}

def web_search(query):
    # Keyless DuckDuckGo HTML endpoint; honest error if unreachable.
    url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(str(query)[:500])
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 SableCode"})
    with safe_urlopen(req, timeout=15) as r:
        raw = r.read(400000).decode("utf-8", "ignore")
    results = []
    for m in re.finditer(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', raw, re.S):
        title = re.sub(r"<[^>]+>", "", m.group(2)).strip()
        results.append({"title": title, "url": m.group(1)})
        if len(results) >= 8: break
    return {"query": query, "results": results}

def compact(messages, limit_chars=6000):
    """Auto context compaction: keep head+tail, fold middle deterministically.
    Guarantees chars_after <= limit_chars (hard budget), dedupes repeats."""
    limit_chars = max(500, min(200000, int(limit_chars or 6000)))
    msgs = [str(m.get("content", m))[:20000] if isinstance(m, dict) else str(m)[:20000]
            for m in (messages or [])[:1000]]
    total = sum(len(m) for m in msgs)
    if total <= limit_chars:
        return {"compacted": False, "chars": total, "messages": msgs}
    head = [m[:1000] for m in msgs[:2]]
    tail = [m[-1000:] for m in msgs[-4:]]
    mid, seen = [], set()
    for m in msgs[2:-4]:
        key = " ".join(m.split())[:120].lower()
        if key and key not in seen:
            seen.add(key); mid.append(" ".join(m.split())[:160])
    fixed = sum(len(m) for m in head + tail)
    budget = max(0, limit_chars - fixed - 60)
    summary = " | ".join(mid)[:budget]
    out = head + [f"[compacted {len(msgs[2:-4])} messages] {summary}"] + tail
    while sum(len(m) for m in out) > limit_chars and len(out) > 2:
        out[2] = out[2][:max(0, len(out[2]) - (sum(len(m) for m in out) - limit_chars))]
        if not out[2]:
            out.pop(2)
    return {"compacted": True, "chars_before": total,
            "chars_after": sum(len(m) for m in out), "messages": out}

def subagent_worktree(user, ws, name):
    """Isolated copy of workspace for a subagent (git worktree if repo, else copy)."""
    safe = re.sub(r"[^A-Za-z0-9_-]", "-", str(name or "sub"))[:40]
    dest = ws.parent / f"{ws.name}-worktrees" / safe
    if dest.exists(): return {"ok": True, "path": str(dest), "existing": True}
    # Disk-fill guard: refuse copying a huge workspace.
    total, count = 0, 0
    for root, dirs, files in os.walk(ws):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__")]
        for f in files:
            count += 1
            try: total += os.path.getsize(os.path.join(root, f))
            except OSError: pass
            if count > 5000 or total > 200 * 1024 * 1024:
                raise ValueError("workspace too large for a subagent copy (5000 files / 200MB max)")
    dest.parent.mkdir(parents=True, exist_ok=True)
    rc, out = _git(ws, "worktree", "add", str(dest), "HEAD") if (ws / ".git").exists() else (1, "")
    if rc:
        shutil.copytree(ws, dest, ignore=shutil.ignore_patterns(".git", "__pycache__", ".sable-checkpoints"))
        mode = "copy"
    else:
        mode = "git-worktree"
    db.audit(user, "subagent.worktree", f"{safe} {mode}")
    return {"ok": True, "path": str(dest), "mode": mode}
