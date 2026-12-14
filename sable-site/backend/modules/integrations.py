"""External integrations for Sable (2026-12-14) -- original adapters.

Firecrawl + PostHog + Playwright + Composio, inspected and linked
automatically to the 9 agents, with honest licensing/weight limits:

  Firecrawl  server AGPL-3.0 + heavy self-host (Redis/RabbitMQ/Postgres/
             Playwright, unauthenticated by default) -- NOT vendored.
             SDKs MIT. Adapter: original HTML->Markdown locally (works,
             no key) + approval-gated cloud scrape with the USER's key.
  PostHog    MIT outside ee/ (enterprise), self-host = 47-service hobby
             stack, officially unsupported -- NOT vendored. Adapter:
             original event schema + local funnel analytics (works) +
             approval-gated capture with the user's project key.
  Playwright Apache-2.0. Actually downloaded locally (playwright-core via
             npm, pinned in tools/integrations/) and run against the
             cached Chromium headless shell for local HTML QA/screenshot.
             External navigation needs approval + public-URL guard.
  Composio   SDKs/CLI MIT; the tool/auth backend is hosted and needs the
             user's COMPOSIO_API_KEY + connected accounts -- backend not
             downloadable. Adapter: original toolkit catalog + risk-
             classified call planning; execution refused without approval
             + user key, and never with a planted key.

Fixed rules: no planted keys, no auto-allow, external calls need explicit
per-call approval (approved=true), guests/cloud multi-user refused for
execution, keys are per-call only (never stored, logged or echoed).
"""
import hashlib
import html as _html
import json
import os
import re
import subprocess
import tempfile
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[2] / "tools" / "integrations"
MAX_TEXT = 300_000

SERVICES = {
    "firecrawl": {
        "repo": "firecrawl/firecrawl", "license": "AGPL-3.0 (server) / MIT (SDKs)",
        "downloaded": "SDK wheel inspected+hashed locally; server not vendored",
        "benefit_ar": "تحويل صفحات الويب إلى Markdown/بيانات نظيفة للذكاء بدل HTML خام",
        "needs": "مفتاح المستخدم للسحابة، أو استضافة ذاتية ثقيلة AGPL",
        "ops": ["status", "html_to_markdown", "scrape_url"]},
    "posthog": {
        "repo": "PostHog/posthog", "license": "MIT (outside ee/ enterprise)",
        "downloaded": "SDK wheel inspected+hashed locally; 47-service stack not vendored",
        "benefit_ar": "تحليلات منتج: أحداث وقمع تحويل وأعلام ميزات وتجارب",
        "needs": "مفتاح مشروع المستخدم للسحابة؛ الاستضافة الذاتية ثقيلة وغير مدعومة رسمياً",
        "ops": ["status", "validate_event", "funnel", "capture_event"]},
    "playwright": {
        "repo": "microsoft/playwright (+ playwright-mcp)",
        "license": "Apache-2.0",
        "downloaded": "playwright-core npm package installed locally (pinned)",
        "benefit_ar": "متصفح حقيقي لفحص الواجهة: لقطات وDOM ونقر واختبار E2E",
        "needs": "Node + Chromium محلياً؛ بلا مفاتيح",
        "ops": ["status", "check_html", "screenshot_html", "check_url"]},
    "composio": {
        "repo": "ComposioHQ/composio", "license": "MIT (SDKs/CLI); backend hosted",
        "downloaded": "SDK wheel inspected+hashed locally; hosted backend not downloadable",
        "benefit_ar": "أدوات جاهزة موثقة لألف+ تطبيق (بريد/تقويم/CRM) بجلسات لكل مستخدم",
        "needs": "مفتاح Composio للمستخدم + ربط حساباته عنده؛ التنفيذ بموافقة",
        "ops": ["status", "search_toolkits", "plan_tool_call", "execute_tool"]},
}


def _playwright_present():
    return (ROOT / "node_modules" / "playwright-core").is_dir()


def status():
    out = {}
    for name, meta in SERVICES.items():
        entry = dict(meta, name=name)
        if name == "playwright":
            entry["present"] = _playwright_present()
            entry["chromium"] = _chromium_path() is not None
        else:
            entry["present"] = True  # original adapter present
            entry["upstream_present"] = False
        out[name] = entry
    return {"services": out,
            "rules": {"auto_allow": False, "planted_keys": False,
                      "approval_per_external_call": True,
                      "keys_stored": False,
                      "note_ar": "كل خارجي بموافقتك الظاهرة وبمفتاحك أنت؛ "
                                 "المحلي يشتغل بلا مفاتيح"}}


def _gate(user, body, what):
    if not isinstance(body, dict) or body.get("approved") is not True:
        raise PermissionError(
            f"approval_required: {what} needs explicit visible approval "
            "per call (approved=true); there is no auto-allow")
    if str(user).startswith("g_"):
        raise PermissionError(f"guest_limited: {what} needs a real account")
    from .security import cloud_exec_disabled
    if cloud_exec_disabled():
        raise PermissionError(
            f"cloud_exec_disabled: {what} is disabled in cloud "
            "multi-user mode")


def _public_https(url, resolve=False):
    u = urlparse(str(url or ""))
    if u.scheme != "https" or not u.hostname:
        raise ValueError("url must be https with a host")
    if u.username or u.password:
        raise ValueError("URLs with embedded credentials are refused")
    from .security import assert_public_url, is_local_host
    if is_local_host(u.hostname):
        raise PermissionError(
            "ssrf_blocked: private/loopback/local targets are refused")
    if resolve:
        # Local browser navigation: full DNS SSRF check.
        assert_public_url(str(url), block_private=True)
    # Cloud scrape: Firecrawl fetches, not us; literal-private check above
    # is the honest guard (local DNS here may resolve via a proxy range).
    return str(url)


def _post_json(url, payload, headers, timeout=30, transport=None):
    """transport is injectable for tests; default real HTTPS POST."""
    if transport is not None:
        return transport(url, payload, headers)
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(), method="POST",
        headers={"Content-Type": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read(2_000_000).decode("utf-8", "replace"))


# --------------------------------------------------------------- Firecrawl
_TAG = re.compile(r"<(script|style|noscript)[^>]*>.*?</\1>", re.I | re.S)
_BLOCK = re.compile(r"</(p|div|section|article|li|tr|h[1-6]|blockquote)>", re.I)
_HEAD = re.compile(r"<h([1-6])[^>]*>(.*?)</h\1>", re.I | re.S)
_LINK = re.compile(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', re.I | re.S)
_ANYTAG = re.compile(r"<[^>]+>")


def html_to_markdown(html_text):
    """Original local converter: supplied HTML -> clean Markdown."""
    text = str(html_text or "")
    if len(text) > MAX_TEXT:
        raise ValueError(f"html too large (max {MAX_TEXT} chars)")
    text = _TAG.sub(" ", text)
    text = _HEAD.sub(lambda m: "\n" + "#" * int(m.group(1)) + " "
                     + _ANYTAG.sub("", m.group(2)).strip() + "\n", text)
    text = _LINK.sub(lambda m: f"[{_ANYTAG.sub('', m.group(2)).strip()}]"
                     f"({m.group(1)})", text)
    text = _BLOCK.sub("\n", text)
    text = _ANYTAG.sub(" ", text)
    text = _html.unescape(text)
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in text.splitlines()]
    md = "\n".join(ln for ln in lines if ln)
    return {"markdown": md[:60_000], "chars": len(md),
            "links": len(_LINK.findall(str(html_text or ""))),
            "engine": "sable-local (no key, no network)"}


def firecrawl_scrape(user, body, transport=None):
    _gate(user, body, "firecrawl scrape (external)")
    url = _public_https((body.get("args") or {}).get("url"))
    key = str((body.get("args") or {}).get("api_key") or "")
    if not key:
        raise ValueError("user_api_key_required: Firecrawl cloud needs "
                         "YOUR key per call; none is planted or stored. "
                         "Local html_to_markdown works without a key.")
    data = _post_json("https://api.firecrawl.dev/v2/scrape",
                      {"url": url, "formats": ["markdown"]},
                      {"Authorization": f"Bearer {key}"},
                      transport=transport)
    doc = (data.get("data") or {}) if isinstance(data, dict) else {}
    return {"url": url, "markdown": str(doc.get("markdown") or "")[:60_000],
            "success": bool(data.get("success")) if isinstance(data, dict)
            else False, "key_stored": False}


# ----------------------------------------------------------------- PostHog
_EVENT = re.compile(r"^[A-Za-z0-9_.\-]{1,80}$")


def validate_event(event):
    if not isinstance(event, dict):
        raise ValueError("event must be an object")
    name = str(event.get("event") or "")
    if not _EVENT.match(name):
        raise ValueError("event name must be 1..80 safe chars")
    props = event.get("properties") or {}
    if not isinstance(props, dict) or len(props) > 50:
        raise ValueError("properties must be an object of <=50 keys")
    clean = {}
    for k, v in props.items():
        if re.search(r"(password|token|secret|api[_-]?key)", str(k), re.I):
            raise ValueError(f"property {k} looks secret; refused")
        clean[str(k)[:80]] = v if isinstance(v, (str, int, float, bool)) \
            else str(v)[:500]
    return {"event": name, "properties": clean, "valid": True}


def funnel(events, steps):
    """Local funnel over supplied events: works with no key/network."""
    evs = [e for e in (events or []) if isinstance(e, dict)][:5000]
    steps = [str(s) for s in (steps or [])][:10]
    if not steps:
        raise ValueError("steps required")
    users = {}
    for e in evs:
        uid = str(e.get("distinct_id") or e.get("user") or "?")
        users.setdefault(uid, []).append(str(e.get("event") or ""))
    counts = []
    for i, step in enumerate(steps):
        n = 0
        for seq in users.values():
            pos = -1
            ok = True
            for want in steps[:i + 1]:
                try:
                    pos = seq.index(want, pos + 1)
                except ValueError:
                    ok = False
                    break
            n += 1 if ok else 0
        counts.append({"step": step, "users": n,
                       "conversion_from_first":
                       round(n / counts[0]["users"], 3)
                       if counts and counts[0]["users"] else None})
    return {"steps": counts, "users_total": len(users),
            "engine": "sable-local (no key, no network)"}


def posthog_capture(user, body, transport=None):
    _gate(user, body, "posthog capture (external)")
    args = body.get("args") or {}
    key = str(args.get("project_api_key") or "")
    if not key:
        raise ValueError("user_project_key_required: PostHog capture "
                         "needs YOUR project key per call; none planted")
    host = str(args.get("host") or "https://us.i.posthog.com")
    if host not in ("https://us.i.posthog.com",
                    "https://eu.i.posthog.com"):
        raise ValueError("host must be PostHog US/EU ingest")
    ev = validate_event(args.get("event") or {})
    distinct = str(args.get("distinct_id") or "anonymous")
    # Never send a raw user id by default: hash it.
    distinct_hash = hashlib.sha256(distinct.encode()).hexdigest()[:32]
    data = _post_json(host + "/capture/",
                      {"api_key": key, "event": ev["event"],
                       "distinct_id": distinct_hash,
                       "properties": ev["properties"]}, {},
                      transport=transport)
    return {"captured": ev["event"], "distinct_id_hashed": True,
            "response": data if isinstance(data, dict) else {},
            "key_stored": False}


# -------------------------------------------------------------- Playwright
def _chromium_path():
    cache = Path.home() / ".cache" / "ms-playwright"
    for pat in ("chromium_headless_shell-*/chrome-headless-shell-linux64/"
                "chrome-headless-shell",
                "chromium_headless_shell-*/chrome-linux/headless_shell",
                "chromium-*/chrome-linux/chrome"):
        hits = sorted(cache.glob(pat))
        if hits:
            return str(hits[-1])
    return None


_PW_SCRIPT = r"""
const { chromium } = require(process.argv[2] + '/playwright-core');
(async () => {
  const mode = process.argv[3], target = process.argv[4];
  const exe = process.argv[5] || undefined;
  const browser = await chromium.launch({ executablePath: exe,
    args: ['--no-sandbox', '--disable-dev-shm-usage'] });
  const page = await browser.newPage({ viewport: { width: 900, height: 700 } });
  if (mode === 'url') await page.goto(target, { timeout: 20000,
    waitUntil: 'domcontentloaded' });
  else await page.setContent(target, { waitUntil: 'domcontentloaded' });
  const title = await page.title();
  const text = (await page.evaluate(() => document.body
    ? document.body.innerText : '')).slice(0, 4000);
  const links = await page.evaluate(() =>
    document.querySelectorAll('a').length);
  const buttons = await page.evaluate(() =>
    document.querySelectorAll('button').length);
  let shot = null;
  if (mode === 'screenshot') {
    const buf = await page.screenshot({ type: 'png' });
    shot = buf.toString('base64');
  }
  await browser.close();
  console.log(JSON.stringify({ title, text, links, buttons,
    screenshot_png_base64: shot }));
})().catch(e => { console.error(String(e).slice(0, 500)); process.exit(1); });
"""


def _playwright_run(mode, target):
    if not _playwright_present():
        raise ValueError("playwright-core not installed locally "
                         "(tools/integrations); adapter only here")
    with tempfile.TemporaryDirectory() as td:
        script = Path(td) / "pw.js"
        script.write_text(_PW_SCRIPT, encoding="utf-8")
        env = {"PATH": "/usr/bin:/bin:/opt/hatch-image/bin",
               "HOME": "/tmp", "LANG": "C.UTF-8"}
        p = subprocess.run(
            ["node", str(script), str(ROOT / "node_modules"), mode,
             target, _chromium_path() or ""],
            capture_output=True, timeout=60, env=env)
    if p.returncode != 0:
        raise ValueError("playwright failed: "
                         + p.stderr.decode("utf-8", "replace")[:500])
    return json.loads(p.stdout.decode("utf-8", "replace"))


def playwright_check(user, body):
    _gate(user, body, "playwright browser run")
    args = body.get("args") or {}
    op = str(args.get("op") or "check_html")
    if op == "check_url":
        url = _public_https(args.get("url"), resolve=True)
        r = _playwright_run("url", url)
        return {"url": url, **r, "screenshot_png_base64": None}
    html_text = str(args.get("html") or "")
    if not html_text or len(html_text) > MAX_TEXT:
        raise ValueError("html required (max 300k chars)")
    if re.search(r"<script[^>]+src=|https?://", html_text, re.I):
        raise ValueError("external resources in supplied HTML are refused "
                         "for local check; use check_url with approval")
    mode = "screenshot" if op == "screenshot_html" else "html"
    return _playwright_run(mode, html_text)


# ---------------------------------------------------------------- Composio
TOOLKITS = [
    {"id": "gmail", "category": "email", "name_ar": "بريد Gmail",
     "actions": ["search", "draft", "send"], "risk": "high"},
    {"id": "googlecalendar", "category": "calendar", "name_ar": "تقويم Google",
     "actions": ["list_events", "create_event"], "risk": "medium"},
    {"id": "github", "category": "dev", "name_ar": "GitHub",
     "actions": ["list_issues", "create_issue", "comment"], "risk": "medium"},
    {"id": "slack", "category": "chat", "name_ar": "Slack",
     "actions": ["list_channels", "post_message"], "risk": "high"},
    {"id": "notion", "category": "docs", "name_ar": "Notion",
     "actions": ["search", "create_page"], "risk": "medium"},
    {"id": "googlesheets", "category": "data", "name_ar": "Google Sheets",
     "actions": ["read_rows", "append_row"], "risk": "medium"},
    {"id": "hubspot", "category": "crm", "name_ar": "HubSpot CRM",
     "actions": ["search_contacts", "create_contact"], "risk": "high"},
    {"id": "stripe", "category": "finance", "name_ar": "Stripe",
     "actions": ["list_customers", "list_payments"], "risk": "high"},
    {"id": "linear", "category": "tasks", "name_ar": "Linear",
     "actions": ["list_issues", "create_issue"], "risk": "medium"},
    {"id": "airtable", "category": "data", "name_ar": "Airtable",
     "actions": ["list_records", "create_record"], "risk": "medium"},
]
_WRITE_WORDS = ("send", "post", "create", "append", "comment", "delete",
                "update", "pay")


def search_toolkits(query=""):
    q = str(query or "").lower()
    out = [t for t in TOOLKITS if not q or q in
           (t["id"] + t["category"] + t["name_ar"]).lower()]
    return {"toolkits": out, "count": len(out),
            "note_ar": "كتالوج أصلي مختصر؛ الكتالوج الكامل عند Composio "
                       "ويحتاج مفتاحك وحساباتك المربوطة عنده"}


def plan_tool_call(toolkit, action):
    tk = next((t for t in TOOLKITS if t["id"] == str(toolkit).lower()),
              None)
    if tk is None:
        raise ValueError(f"unknown toolkit in local catalog: {toolkit}")
    if action not in tk["actions"]:
        raise ValueError(f"action {action} not in {tk['actions']}")
    write = any(w in action for w in _WRITE_WORDS)
    return {"toolkit": tk["id"], "action": action,
            "write": write, "risk": "high" if write else tk["risk"],
            "approval_required": True,
            "needs": ["مفتاح Composio للمستخدم", "حساب مربوط عنده",
                      "موافقة ظاهرة لهذا الاستدعاء"],
            "agents": ["planner", "executor", "security_auditor",
                       "coordinator"]}


def composio_execute(user, body, transport=None):
    _gate(user, body, "composio tool execution (external)")
    args = body.get("args") or {}
    plan = plan_tool_call(args.get("toolkit", ""), args.get("action", ""))
    key = str(args.get("api_key") or "")
    if not key:
        raise ValueError("user_api_key_required: Composio execution "
                         "needs YOUR COMPOSIO_API_KEY per call and your "
                         "connected account; none is planted or stored")
    if transport is None:
        # Endpoint shapes change; refuse to guess a live execution route.
        raise ValueError("composio_live_route_unverified: plan is ready; "
                         "live execution route not verified in this "
                         "batch, so nothing was sent")
    data = transport("https://backend.composio.dev/api/v3/tools/execute",
                     {"toolkit": plan["toolkit"],
                      "action": plan["action"],
                      "arguments": args.get("arguments") or {}},
                     {"x-api-key": key})
    return {"plan": plan, "response": data, "key_stored": False}


# ------------------------------------------------------------------- entry
def run(user, body, transport=None):
    if not isinstance(body, dict):
        raise ValueError("body must be an object")
    service = str(body.get("service") or "")
    args = body.get("args") or {}
    op = str(args.get("op") or "status")
    if op == "status":
        st = status()
        return st["services"][service] if service in SERVICES else st
    if service == "firecrawl" and op == "html_to_markdown":
        return html_to_markdown(args.get("html"))
    if service == "firecrawl" and op == "scrape_url":
        return firecrawl_scrape(user, body, transport)
    if service == "posthog" and op == "validate_event":
        return validate_event(args.get("event") or {})
    if service == "posthog" and op == "funnel":
        return funnel(args.get("events"), args.get("steps"))
    if service == "posthog" and op == "capture_event":
        return posthog_capture(user, body, transport)
    if service == "playwright" and op in ("check_html", "screenshot_html",
                                          "check_url"):
        return playwright_check(user, body)
    if service == "composio" and op == "search_toolkits":
        return search_toolkits(args.get("query", ""))
    if service == "composio" and op == "plan_tool_call":
        return plan_tool_call(args.get("toolkit", ""),
                              args.get("action", ""))
    if service == "composio" and op == "execute_tool":
        return composio_execute(user, body, transport)
    raise ValueError(f"unknown integration op: {service}:{op}")
