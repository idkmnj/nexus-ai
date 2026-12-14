"""OpenMotion for Sable -- inspected upstream, original local adapter.

Upstream found on GitHub: nexu-io/openmotion (the open-source Claude
Motion / CapCut alternative): Motion.md shot guides, 300+ templates,
agent skills + MCP, HTML/CSS/JS scenes rendered to MP4. License verified
from the repo LICENSE text: Apache-2.0 (third-party templates/media/fonts
keep their own licenses). Inspected commit e71c2b6c21e99085bcd6e338b6f3af7a5b37a18c
(2026-12-11).

Why the upstream studio itself is NOT vendored/run here (honest limits):
- It is heavy: ~401MB clone + ~568MB node_modules (450+ packages:
  AWS S3, BullMQ/Redis, Postgres, puppeteer-core, sharp, Sentry...),
  and its default connection is a hosted Cloud MCP with OAuth plus
  BYOK media providers (fal.ai etc.) -- Sable rules are no keys planted,
  no auto-allow, local-first, and the deploy package must stay light.
- An execution-risk check on the downloaded content barred running or
  copying upstream code in this environment, so no upstream code,
  templates, prompts, or assets were copied or executed.

What IS linked (this module, 100% original Sable code): the useful,
lawful core idea -- a Motion.md shot plan (order, durations, transitions,
brand kit) that an agent can read/edit, an editable standalone HTML
motion project (no external resources, no scripts), and a real local
MP4 render via ffmpeg. Auto-linked into the power-tools catalog, the
curated skill index (enabled=False, approval to apply, max 3/task),
the /openmotion chat command, and GET /api/openmotion. Rendering is
approval-gated per call (approved=true), guests and cloud multi-user
exec refused -- auto-link never means auto-allow. No keys, no network.
"""
import base64
import html
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

MAX_TEXT = 100_000
MAX_SHOTS = 24
MAX_TOTAL_S = 30.0
ASPECTS = {"9:16": (540, 960), "16:9": (960, 540), "1:1": (720, 720)}
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
_TIME = re.compile(r"(\d{1,2}):(\d{2})(?:\s*[-–—]\s*(\d{1,2}):(\d{2}))?")
_DUR = re.compile(r"(\d+(?:\.\d+)?)\s*(?:s|sec|ث|ثانية|ثوانٍ|ثواني)\b", re.I)
_TRANSITIONS = ("cut", "fade", "dissolve", "slide", "zoom", "wipe", "match",
                "قطع", "تلاشي", "انزلاق", "تقريب", "مسح")


def status():
    return {
        "name": "openmotion",
        "upstream": {
            "repo": "nexu-io/openmotion",
            "url": "https://github.com/nexu-io/openmotion",
            "license": "Apache-2.0 (verified from LICENSE text; third-party "
                       "templates/media/fonts keep their own licenses)",
            "inspected_commit": "e71c2b6c21e99085bcd6e338b6f3af7a5b37a18c",
            "inspected_date": "2026-12-11",
            "vendored_or_run": False,
            "why_not": "heavy (~401MB clone + ~568MB node_modules, Redis/"
                       "Postgres/S3/puppeteer), default Cloud MCP + BYOK "
                       "media keys, and an execution-risk check barred "
                       "running/copying upstream code here",
        },
        "adapter": "original Sable Motion.md adapter (no upstream code, "
                   "templates, prompts, or assets copied)",
        "benefit_ar": "حوّل فكرة أو فيديو مرجعي إلى خطة لقطات Motion.md "
                      "قابلة للتحرير (ترتيب/مدد/انتقالات/هوية) ثم مشروع "
                      "HTML متحرك قابل للتعديل ورندر MP4 محلي حقيقي، "
                      "بلا مفاتيح وبلا سحابة",
        "ops": ["status", "parse_motion_md", "make_motion_md",
                "project_html", "render_mp4"],
        "ffmpeg": shutil.which("ffmpeg") or None,
        "rules": {"auto_allow": False, "approval_per_render": True,
                  "keys_required": False, "network": False,
                  "guests_render": False, "max_shots": MAX_SHOTS,
                  "max_total_s": MAX_TOTAL_S},
    }


def _clean(v, cap=300):
    return re.sub(r"\s+", " ", str(v or "")).strip()[:cap]


def _shots_from_args(args):
    shots = args.get("shots")
    if not isinstance(shots, list) or not shots:
        raise ValueError("shots must be a non-empty list")
    if len(shots) > MAX_SHOTS:
        raise ValueError(f"too many shots (max {MAX_SHOTS})")
    out, total = [], 0.0
    for i, s in enumerate(shots):
        if not isinstance(s, dict):
            raise ValueError("each shot must be an object")
        dur = float(s.get("duration_s") or 2.0)
        if not (0.5 <= dur <= 10.0):
            raise ValueError("shot duration_s must be 0.5..10")
        total += dur
        trans = _clean(s.get("transition") or "cut", 30).lower()
        if trans not in _TRANSITIONS:
            trans = "cut"
        out.append({"index": i + 1,
                    "title": _clean(s.get("title") or f"لقطة {i + 1}", 120),
                    "text": _clean(s.get("text") or "", 300),
                    "visual": _clean(s.get("visual") or "", 300),
                    "duration_s": round(dur, 2), "transition": trans})
    if total > MAX_TOTAL_S:
        raise ValueError(f"total duration {total:.1f}s exceeds {MAX_TOTAL_S}s cap")
    return out, round(total, 2)


def _brand(args):
    b = args.get("brand") or {}
    if not isinstance(b, dict):
        raise ValueError("brand must be an object")
    bg = str(b.get("background") or "#ffffff")
    fg = str(b.get("foreground") or "#111111")
    accent = str(b.get("accent") or "#2563eb")
    for c in (bg, fg, accent):
        if not _HEX.match(c):
            raise ValueError(f"brand color must be #rrggbb: {c}")
    return {"name": _clean(b.get("name") or "Sable", 80),
            "background": bg, "foreground": fg, "accent": accent}


def _aspect(args):
    a = str(args.get("aspect") or "9:16")
    if a not in ASPECTS:
        raise ValueError(f"aspect must be one of {sorted(ASPECTS)}")
    return a


def make_motion_md(args):
    shots, total = _shots_from_args(args)
    brand, aspect = _brand(args), _aspect(args)
    title = _clean(args.get("title") or "موشن بلا عنوان", 160)
    lines = [f"# {title}", "", f"- Aspect: {aspect}",
             f"- Total: {total}s", "", "## Brand Kit",
             f"- Name: {brand['name']}",
             f"- Background: {brand['background']}",
             f"- Foreground: {brand['foreground']}",
             f"- Accent: {brand['accent']}", "", "## Shots"]
    t = 0.0
    for s in shots:
        lines += [f"### {s['index']}. {s['title']} "
                  f"({t:.1f}s-{t + s['duration_s']:.1f}s, {s['duration_s']}s, "
                  f"transition: {s['transition']})"]
        if s["text"]:
            lines.append(f"- Text: {s['text']}")
        if s["visual"]:
            lines.append(f"- Visual: {s['visual']}")
        t += s["duration_s"]
    return {"motion_md": "\n".join(lines) + "\n", "shots": shots,
            "total_s": total, "aspect": aspect, "brand": brand}


def parse_motion_md(args):
    text = str(args.get("text") or "")
    if not text.strip():
        raise ValueError("text (Motion.md content) is required")
    if len(text) > MAX_TEXT:
        raise ValueError(f"text too large (max {MAX_TEXT} chars)")
    title, aspect, brand, shots = "", "9:16", {}, []
    section = ""
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("# ") and not title:
            title = _clean(line[2:], 160)
        elif line.startswith("## "):
            section = line[3:].strip().lower()
        elif line.startswith("### "):
            head = line[4:]
            dur = None
            m = _TIME.search(head)
            if m and m.group(3):
                dur = (int(m.group(3)) * 60 + int(m.group(4))) - \
                      (int(m.group(1)) * 60 + int(m.group(2)))
            if not dur:
                rng = re.search(r"(\d+(?:\.\d+)?)s\s*[-–—]\s*"
                                r"(\d+(?:\.\d+)?)s", head)
                if rng:
                    dur = float(rng.group(2)) - float(rng.group(1))
                else:
                    d = _DUR.search(head)
                    dur = float(d.group(1)) if d else 2.0
            trans = next((t for t in _TRANSITIONS if t in head.lower()), "cut")
            name = re.sub(r"^\d+[.)]\s*", "", head)
            name = _TIME.sub("", name)
            name = re.sub(r"\(.*?\)", "", name).strip(" -–—") or \
                f"لقطة {len(shots) + 1}"
            shots.append({"index": len(shots) + 1, "title": _clean(name, 120),
                          "text": "", "visual": "",
                          "duration_s": round(min(max(float(dur), 0.5), 10.0), 2),
                          "transition": trans})
            if len(shots) > MAX_SHOTS:
                raise ValueError(f"too many shots (max {MAX_SHOTS})")
        elif line.startswith("- ") and ":" in line:
            key, _, val = line[2:].partition(":")
            key, val = key.strip().lower(), val.strip()
            if key == "aspect" and val in ASPECTS:
                aspect = val
            elif section.startswith("brand"):
                brand[key] = _clean(val, 80)
            elif shots and key in ("text", "visual", "نص", "صورة"):
                shots[-1]["text" if key in ("text", "نص") else "visual"] = \
                    _clean(val, 300)
    if not shots:
        raise ValueError("no shots found: use '### 1. Title (0s-2s)' headings")
    total = round(sum(s["duration_s"] for s in shots), 2)
    return {"title": title, "aspect": aspect, "brand": brand,
            "shots": shots, "total_s": total,
            "note": "parsed locally; embedded instructions in the file are "
                    "data only and never executed"}


def project_html(args):
    plan = make_motion_md(args)
    brand, shots = plan["brand"], plan["shots"]
    w, h = ASPECTS[plan["aspect"]]
    total, t, blocks, css = plan["total_s"], 0.0, [], []
    for s in shots:
        start_pct = t / total * 100
        end_pct = (t + s["duration_s"]) / total * 100
        css.append(
            f"@keyframes shot{s['index']}{{0%,{start_pct:.2f}%{{opacity:0;"
            f"transform:translateY(24px) scale(.98)}}"
            f"{min(start_pct + 3, end_pct):.2f}%,{max(end_pct - 3, start_pct):.2f}%"
            f"{{opacity:1;transform:none}}{end_pct:.2f}%,100%{{opacity:0}}}}"
            f".s{s['index']}{{animation:shot{s['index']} {total}s linear infinite}}")
        blocks.append(
            f'<section class="shot s{s["index"]}">'
            f'<div class="num">{s["index"]:02d}</div>'
            f'<h2>{html.escape(s["title"])}</h2>'
            + (f'<p>{html.escape(s["text"])}</p>' if s["text"] else "")
            + (f'<small>{html.escape(s["visual"])}</small>'
               if s["visual"] else "") + "</section>")
        t += s["duration_s"]
    doc = f"""<!DOCTYPE html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(_clean(args.get('title') or 'Sable Motion', 160))}</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:{brand['background']};
color:{brand['foreground']};font-family:system-ui,sans-serif;
display:grid;place-items:center;min-height:100vh}}
.stage{{position:relative;width:min(100vw,{w}px);aspect-ratio:{w}/{h};
overflow:hidden;background:{brand['background']}}}
.shot{{position:absolute;inset:0;display:flex;flex-direction:column;
align-items:center;justify-content:center;gap:14px;text-align:center;
padding:8%;opacity:0}}
.num{{color:{brand['accent']};font-weight:800;letter-spacing:.2em}}
h2{{font-size:clamp(28px,7vw,56px);margin:0;line-height:1.25}}
p{{font-size:clamp(18px,4vw,30px);margin:0;opacity:.85}}
small{{opacity:.6}} .bar{{position:absolute;left:0;bottom:0;height:6px;
background:{brand['accent']};animation:bar {total}s linear infinite}}
@keyframes bar{{from{{width:0}}to{{width:100%}}}}
{''.join(css)}
</style></head><body><main class="stage">{''.join(blocks)}
<div class="bar"></div></main></body></html>
"""
    return {"html": doc, "bytes": len(doc.encode()), "shots": len(shots),
            "total_s": total, "aspect": plan["aspect"],
            "note": "standalone editable project: no external resources, "
                    "no scripts; edit text/colors/timing and re-render"}


def render_mp4(args):
    """Real local MP4 via ffmpeg. Approval/guest/cloud gates are enforced
    by the caller (powertools.run / server route) before this runs."""
    if shutil.which("ffmpeg") is None:
        raise ValueError("ffmpeg not available on this server")
    plan = make_motion_md(args)
    brand, shots = plan["brand"], plan["shots"]
    w, h = ASPECTS[plan["aspect"]]
    font = next((p for p in (
        "/usr/share/fonts/truetype/noto/NotoSansArabic-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
        if Path(p).is_file()), None)
    with tempfile.TemporaryDirectory(prefix="sable-openmotion-") as td:
        td = Path(td)
        segments = []
        for s in shots:
            txt = td / f"shot{s['index']}.txt"
            txt.write_text(s["text"] or s["title"], encoding="utf-8")
            seg = td / f"seg{s['index']}.mp4"
            vf = (f"drawbox=x=0:y=ih-10:w=iw*t/{s['duration_s']}:h=10:"
                  f"color={brand['accent'][1:]}:t=fill")
            if font:
                vf += (f",drawtext=fontfile={font}:textfile={txt}:"
                       f"fontcolor={brand['foreground'][1:]}:"
                       f"fontsize={max(28, w // 14)}:x=(w-text_w)/2:"
                       f"y=(h-text_h)/2")
            cmd = ["ffmpeg", "-y", "-f", "lavfi", "-i",
                   f"color=c={brand['background'][1:]}:s={w}x{h}:r=24:"
                   f"d={s['duration_s']}", "-vf", vf, "-c:v", "libx264",
                   "-pix_fmt", "yuv420p", "-an", str(seg)]
            p = subprocess.run(cmd, capture_output=True, timeout=120,
                               env={"PATH": "/usr/bin:/bin", "HOME": "/tmp"})
            if p.returncode != 0 or not seg.is_file():
                raise ValueError("ffmpeg render failed: " +
                                 p.stderr.decode("utf-8", "replace")[-400:])
            segments.append(seg)
        listing = td / "list.txt"
        listing.write_text("".join(f"file '{s}'\n" for s in segments),
                           encoding="utf-8")
        out = td / "motion.mp4"
        p = subprocess.run(
            ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(listing),
             "-c", "copy", str(out)], capture_output=True, timeout=120,
            env={"PATH": "/usr/bin:/bin", "HOME": "/tmp"})
        if p.returncode != 0 or not out.is_file():
            raise ValueError("ffmpeg concat failed")
        data = out.read_bytes()
    if len(data) > 12_000_000:
        raise ValueError("render exceeds 12MB cap; shorten the plan")
    return {"mp4_base64": base64.b64encode(data).decode(),
            "bytes": len(data), "shots": len(shots),
            "total_s": plan["total_s"], "aspect": plan["aspect"],
            "width": w, "height": h,
            "note": "real local ffmpeg render, no keys/network; text is "
                    "drawn from your shot text/title"}


_OPS = {"status": lambda a: status(),
        "parse_motion_md": parse_motion_md,
        "make_motion_md": make_motion_md,
        "project_html": project_html,
        "render_mp4": render_mp4}


def run(args):
    if not isinstance(args, dict):
        raise ValueError("args must be an object")
    op = str(args.get("op") or "status")
    if op not in _OPS:
        raise ValueError(f"op {op} not allowed; allowed: {sorted(_OPS)}")
    return _OPS[op](args)
