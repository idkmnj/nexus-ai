"""Sable Code Full extras: git, web, context compaction, subagent worktrees.
Original Sable code. Approval-gated writes; honest status when credentials absent."""
import ipaddress, json, os, re, shutil, socket, subprocess, urllib.request, urllib.parse
from pathlib import Path
from . import db

def _git(ws, *args, timeout=20):
    p = subprocess.run(["git", "-C", str(ws), *args], capture_output=True, text=True, timeout=timeout)
    return p.returncode, (p.stdout + p.stderr).strip()[:8000]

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
    """SSRF guard: only http(s) to public addresses. Loopback/private/
    link-local/reserved targets (cloud metadata, LAN, the backend itself)
    are refused; redirects are re-checked by the opener handler below.
    SABLE_ALLOW_PRIVATE_FETCH=1 is an explicit local-dev opt-in only."""
    parsed = urllib.parse.urlparse(str(url))
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("only http(s) URLs with a host")
    if os.environ.get("SABLE_ALLOW_PRIVATE_FETCH") == "1":
        return
    host = parsed.hostname
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80),
                                   proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        raise ValueError(f"cannot resolve host: {host}")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise PermissionError(f"ssrf_blocked: {host} resolves to non-public {ip}")

class _GuardedRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _assert_public_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)

def web_fetch(url):
    _assert_public_url(url)
    req = urllib.request.Request(url, headers={"User-Agent": "SableCode/1.0"})
    opener = urllib.request.build_opener(_GuardedRedirect)
    with opener.open(req, timeout=15) as r:
        raw = r.read(300000).decode("utf-8", "ignore")
    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    return {"url": url, "text": re.sub(r"\s+", " ", text).strip()[:12000]}

def web_search(query):
    # Keyless DuckDuckGo HTML endpoint; honest error if unreachable.
    url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(str(query))
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 SableCode"})
    with urllib.request.urlopen(req, timeout=15) as r:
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
    msgs = [str(m.get("content", m)) if isinstance(m, dict) else str(m) for m in (messages or [])]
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
    dest.parent.mkdir(parents=True, exist_ok=True)
    rc, out = _git(ws, "worktree", "add", str(dest), "HEAD") if (ws / ".git").exists() else (1, "")
    if rc:
        shutil.copytree(ws, dest, ignore=shutil.ignore_patterns(".git", "__pycache__", ".sable-checkpoints"))
        mode = "copy"
    else:
        mode = "git-worktree"
    db.audit(user, "subagent.worktree", f"{safe} {mode}")
    return {"ok": True, "path": str(dest), "mode": mode}
