"""Sable animation tool in the *style* of Source Filmmaker (SFM) — honestly.

What this is NOT: Valve's Source Filmmaker. SFM is a Windows/Steam desktop
application that needs a GPU, a display and Valve's proprietary game assets.
It cannot run on this Linux server (no GPU/display) and it cannot run on
Google Colab either (Linux, headless). Nothing here downloads Valve assets,
models, maps or sounds, and no protected scene/character is reproduced.

What this IS: the part of the SFM workflow that genuinely works anywhere —
planning a film shot by shot (shots, cameras, lights, actors/props as
generic placeholders the user replaces with their own assets, keyframed
motion, easing, timing, dialogue/cue notes) and exporting that plan to
tools that do run:

- canonical JSON plan (the source of truth, re-importable),
- a Blender Python script (run in the user's Blender, or headless on
  Colab during its GPU hours: ``blender -b -P scene.py``),
- a HyperFrames-style HTML composition (``class="clip"`` + ``data-start`` /
  ``data-duration``, deterministic, seekable; renderable to MP4),
- an ffmpeg argv (list, never a shell string) to assemble rendered frames,
- a Colab notebook (.ipynb JSON) that runs the Blender/HyperFrames/ffmpeg
  pipeline on the user's own Colab session — the user opens and runs it;
  Sable never touches their Google account or Colab hours,
- a small *animatic* MP4 rendered right here with ffmpeg (2D storyboard:
  brown-sky/raw template, deterministic camera shake, synthesized bass —
  no API credit, no network, no downloaded assets) so timing/framing can
  be checked before any heavy render.

Stdlib only. Strict caps everywhere (shots/actors/keyframes/duration/
resolution/frames/string lengths, finite numbers only). Exported scripts
embed user strings via JSON/repr escaping, never raw interpolation.
"""
import base64
import html
import json
import math
import re
import shutil
import struct
import subprocess

MAX_SHOTS = 32
MAX_ACTORS = 64
MAX_LIGHTS = 32
MAX_KEYFRAMES = 128          # per track
MAX_DURATION_S = 600.0
MAX_FPS = 60
MAX_NAME = 80
MAX_NOTE = 500
MAX_COORD = 10000.0
EASINGS = ("linear", "hold", "ease_in", "ease_out", "ease_in_out", "smooth")
LIGHT_TYPES = ("point", "spot", "sun", "area")
_ID = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


class PlanError(ValueError):
    pass


def status():
    return {
        "tool": "Sable SFM-style animation planner + animatic renderer",
        "sfm_itself": {
            "runs_here": False, "runs_on_colab": False,
            "why": ("Valve Source Filmmaker is Windows/Steam only and needs "
                    "a GPU + display + Valve assets; this server and Colab "
                    "are headless Linux. No Valve assets are downloaded."),
        },
        "works_here": ["shot/camera/light/keyframe planning", "JSON plan",
                       "Blender script export", "HyperFrames HTML export",
                       "ffmpeg argv export", "Colab notebook export",
                       "small animatic MP4 via ffmpeg (CPU, capped)"],
        "ffmpeg": shutil.which("ffmpeg") or None,
        "blender_here": shutil.which("blender") or None,
        "colab": ("user runs the exported notebook in their own Colab "
                  "session during its GPU hours; Blender headless / "
                  "HyperFrames / ffmpeg do the heavy render there"),
        "network": False, "api_credit": False, "keys_required": False,
        "limits": {"shots": MAX_SHOTS, "actors": MAX_ACTORS,
                   "keyframes_per_track": MAX_KEYFRAMES,
                   "duration_s": MAX_DURATION_S, "fps": MAX_FPS},
    }


# ---------------------------------------------------------------- validation
def _num(v, lo, hi, what):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise PlanError(f"{what} must be a number")
    v = float(v)
    if not math.isfinite(v) or not (lo <= v <= hi):
        raise PlanError(f"{what} must be finite and within [{lo}, {hi}]")
    return v


def _vec(v, what, lo=-MAX_COORD, hi=MAX_COORD):
    if not isinstance(v, (list, tuple)) or len(v) != 3:
        raise PlanError(f"{what} must be [x, y, z]")
    return [_num(c, lo, hi, what) for c in v]


def _name(v, what="name"):
    if not isinstance(v, str) or not v.strip() or len(v) > MAX_NAME:
        raise PlanError(f"{what} must be 1..{MAX_NAME} chars")
    return v.strip()


def _color(v, what="color"):
    if not isinstance(v, str) or not _HEX.match(v):
        raise PlanError(f"{what} must be #rrggbb")
    return v.lower()


def _keys(raw, what, fields):
    """fields: {key: (lo, hi)} numeric keyframe channels."""
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_KEYFRAMES:
        raise PlanError(f"{what}: keyframes must be a list of <= {MAX_KEYFRAMES}")
    out, seen = [], set()
    for k in raw:
        if not isinstance(k, dict):
            raise PlanError(f"{what}: keyframe must be an object")
        t = _num(k.get("t"), 0, MAX_DURATION_S, f"{what}.t")
        if t in seen:
            raise PlanError(f"{what}: duplicate keyframe time {t}")
        seen.add(t)
        ease = k.get("easing", "linear")
        if ease not in EASINGS:
            raise PlanError(f"{what}: easing must be one of {EASINGS}")
        item = {"t": t, "easing": ease}
        for f, (lo, hi) in fields.items():
            if f in k:
                item[f] = (_vec(k[f], f"{what}.{f}") if f in
                           ("pos", "rot", "look_at")
                           else _num(k[f], lo, hi, f"{what}.{f}"))
        out.append(item)
    return sorted(out, key=lambda k: k["t"])


def validate_plan(plan):
    """Return a normalized deep copy, or raise PlanError. Strict caps."""
    if not isinstance(plan, dict):
        raise PlanError("plan must be an object")
    title = _name(plan.get("title", "Untitled"), "title")
    fps = plan.get("fps", 24)
    if isinstance(fps, bool) or not isinstance(fps, int) or not 1 <= fps <= MAX_FPS:
        raise PlanError(f"fps must be an int within [1, {MAX_FPS}]")
    res = plan.get("resolution", [1920, 1080])
    if (not isinstance(res, (list, tuple)) or len(res) != 2 or
            any(isinstance(c, bool) or not isinstance(c, int) or
                not 16 <= c <= 7680 for c in res)):
        raise PlanError("resolution must be [w, h] ints within [16, 7680]")
    sky = _color(plan.get("sky", "#6b4a2f"), "sky")  # raw brown-sky default

    actors_raw = plan.get("actors", [])
    if not isinstance(actors_raw, list) or len(actors_raw) > MAX_ACTORS:
        raise PlanError(f"actors must be a list of <= {MAX_ACTORS}")
    actors, actor_ids = [], set()
    for a in actors_raw:
        if not isinstance(a, dict) or not _ID.match(str(a.get("id", ""))):
            raise PlanError("actor id must match [A-Za-z0-9_-]{1,40}")
        if a["id"] in actor_ids:
            raise PlanError(f"duplicate actor id {a['id']}")
        actor_ids.add(a["id"])
        actors.append({
            "id": a["id"], "name": _name(a.get("name", a["id"])),
            "kind": a.get("kind", "actor") if a.get("kind", "actor")
                    in ("actor", "prop") else (_ for _ in ()).throw(
                        PlanError("kind must be actor|prop")),
            "color": _color(a.get("color", "#cccccc")),
            "scale": _num(a.get("scale", 1.0), 0.01, 100, "scale"),
            "keyframes": _keys(a.get("keyframes"), f"actor {a['id']}",
                               {"pos": (0, 0), "rot": (0, 0),
                                "scale": (0.01, 100), "opacity": (0, 1)}),
        })

    lights_raw = plan.get("lights", [])
    if not isinstance(lights_raw, list) or len(lights_raw) > MAX_LIGHTS:
        raise PlanError(f"lights must be a list of <= {MAX_LIGHTS}")
    lights, light_ids = [], set()
    for li in lights_raw:
        if not isinstance(li, dict) or not _ID.match(str(li.get("id", ""))):
            raise PlanError("light id must match [A-Za-z0-9_-]{1,40}")
        if li["id"] in light_ids:
            raise PlanError(f"duplicate light id {li['id']}")
        light_ids.add(li["id"])
        if li.get("type", "point") not in LIGHT_TYPES:
            raise PlanError(f"light type must be one of {LIGHT_TYPES}")
        lights.append({
            "id": li["id"], "type": li.get("type", "point"),
            "color": _color(li.get("color", "#ffffff")),
            "energy": _num(li.get("energy", 1000), 0, 1e7, "energy"),
            "pos": _vec(li.get("pos", [0, 0, 5]), "light.pos"),
            "keyframes": _keys(li.get("keyframes"), f"light {li['id']}",
                               {"pos": (0, 0), "energy": (0, 1e7)}),
        })

    shots_raw = plan.get("shots")
    if not isinstance(shots_raw, list) or not 1 <= len(shots_raw) <= MAX_SHOTS:
        raise PlanError(f"shots must be a list of 1..{MAX_SHOTS}")
    shots, shot_ids, cursor = [], set(), 0.0
    for s in shots_raw:
        if not isinstance(s, dict) or not _ID.match(str(s.get("id", ""))):
            raise PlanError("shot id must match [A-Za-z0-9_-]{1,40}")
        if s["id"] in shot_ids:
            raise PlanError(f"duplicate shot id {s['id']}")
        shot_ids.add(s["id"])
        dur = _num(s.get("duration"), 0.1, MAX_DURATION_S, "shot.duration")
        cam = s.get("camera", {})
        if not isinstance(cam, dict):
            raise PlanError("shot.camera must be an object")
        shake = _num(cam.get("shake", 0.0), 0, 1, "camera.shake")
        note = s.get("note", "")
        if not isinstance(note, str) or len(note) > MAX_NOTE:
            raise PlanError(f"shot.note must be <= {MAX_NOTE} chars")
        cast = s.get("actors", [])
        if (not isinstance(cast, list) or len(cast) > MAX_ACTORS or
                any(c not in actor_ids for c in cast)):
            raise PlanError("shot.actors must reference known actor ids")
        shots.append({
            "id": s["id"], "name": _name(s.get("name", s["id"])),
            "start": round(cursor, 6), "duration": dur, "note": note,
            "actors": list(dict.fromkeys(cast)),
            "camera": {
                "lens_mm": _num(cam.get("lens_mm", 35), 8, 200, "lens_mm"),
                "shake": shake,
                "keyframes": _keys(cam.get("keyframes"), f"camera {s['id']}",
                                   {"pos": (0, 0), "look_at": (0, 0),
                                    "lens_mm": (8, 200)}),
            },
        })
        cursor += dur
        if cursor > MAX_DURATION_S:
            raise PlanError(f"total duration exceeds {MAX_DURATION_S}s")
    return {"title": title, "fps": fps, "resolution": list(res), "sky": sky,
            "duration": round(cursor, 6), "actors": actors,
            "lights": lights, "shots": shots}


# ------------------------------------------------------------------- sampling
def _ease(kind, u):
    u = min(1.0, max(0.0, u))
    return {"linear": u, "hold": 0.0, "ease_in": u * u,
            "ease_out": 1 - (1 - u) ** 2,
            "ease_in_out": u * u * (3 - 2 * u),
            "smooth": u * u * u * (u * (u * 6 - 15) + 10)}[kind]


def _interp(keys, t, field, default):
    pts = [(k["t"], k[field], k["easing"]) for k in keys if field in k]
    if not pts:
        return default
    if t <= pts[0][0]:
        return pts[0][1]
    if t >= pts[-1][0]:
        return pts[-1][1]
    for (t0, v0, ease), (t1, v1, _) in zip(pts, pts[1:]):
        if t0 <= t <= t1:
            u = _ease(ease, (t - t0) / (t1 - t0)) if t1 > t0 else 1.0
            if isinstance(v0, list):
                return [a + (b - a) * u for a, b in zip(v0, v1)]
            return v0 + (v1 - v0) * u
    return pts[-1][1]  # pragma: no cover


def _shake_offset(amount, t, seed=7):
    """Deterministic handheld shake (no RNG state): sum of sines."""
    if amount <= 0:
        return [0.0, 0.0, 0.0]
    a = amount * 0.15
    return [a * math.sin(t * 13.7 + seed), a * math.sin(t * 17.3 + seed * 2),
            a * 0.5 * math.sin(t * 23.1 + seed * 3)]


def sample(plan, t):
    """Interpolated scene state at absolute time t (seconds)."""
    p = validate_plan(plan)
    t = _num(t, 0, p["duration"], "t")
    shot = next((s for s in p["shots"]
                 if s["start"] <= t < s["start"] + s["duration"]),
                p["shots"][-1])
    lt = t - shot["start"]           # shot-local time for camera keys
    ck = shot["camera"]["keyframes"]
    cam_pos = _interp(ck, lt, "pos", [0.0, -6.0, 1.6])
    shake = _shake_offset(shot["camera"]["shake"], t)
    return {
        "t": t, "shot": shot["id"], "shot_local_t": round(lt, 6),
        "camera": {
            "pos": [round(c + s, 6) for c, s in zip(cam_pos, shake)],
            "look_at": _interp(ck, lt, "look_at", [0.0, 0.0, 1.2]),
            "lens_mm": _interp(ck, lt, "lens_mm", shot["camera"]["lens_mm"]),
            "shake": shot["camera"]["shake"],
        },
        "actors": {a["id"]: {
            "pos": _interp(a["keyframes"], t, "pos", [0.0, 0.0, 0.0]),
            "rot": _interp(a["keyframes"], t, "rot", [0.0, 0.0, 0.0]),
            "scale": _interp(a["keyframes"], t, "scale", a["scale"]),
            "opacity": _interp(a["keyframes"], t, "opacity", 1.0),
        } for a in p["actors"] if a["id"] in shot["actors"]},
        "lights": {li["id"]: {
            "pos": _interp(li["keyframes"], t, "pos", li["pos"]),
            "energy": _interp(li["keyframes"], t, "energy", li["energy"]),
        } for li in p["lights"]},
    }


def shot_list(plan):
    p = validate_plan(plan)
    return [{"shot": s["id"], "name": s["name"], "start": s["start"],
             "end": round(s["start"] + s["duration"], 6),
             "duration": s["duration"], "lens_mm": s["camera"]["lens_mm"],
             "shake": s["camera"]["shake"], "actors": s["actors"],
             "note": s["note"]} for s in p["shots"]]


# ------------------------------------------------------------------ templates
def template_plan(style="raw"):
    """Original generic template. 'raw' = handheld shake, brown sky, heavy
    bass cues, hard cuts — a *technique* homage, no protected assets,
    characters or scenes. Actors are placeholders for the user's own."""
    if style != "raw":
        raise PlanError("style must be 'raw'")
    return validate_plan({
        "title": "Raw-style short (original template)", "fps": 24,
        "resolution": [1920, 1080], "sky": "#6b4a2f",
        "actors": [
            {"id": "hero", "name": "Hero (your model)", "color": "#d8d8d8",
             "keyframes": [
                 {"t": 0, "pos": [-2.5, 0, 0], "easing": "ease_in_out"},
                 {"t": 2, "pos": [0, 0, 0], "easing": "hold"},
                 {"t": 3.2, "pos": [0, 0, 0], "rot": [0, 0, 0],
                  "easing": "ease_out"},
                 {"t": 4, "pos": [1.8, 0.4, 0], "rot": [0, 0, -25]}]},
            {"id": "rival", "name": "Rival (your model)", "color": "#3a3a44",
             "scale": 1.6,
             "keyframes": [
                 {"t": 2, "pos": [4.5, 1.5, 0], "easing": "ease_in"},
                 {"t": 3.2, "pos": [1.6, 0.6, 0], "easing": "hold"},
                 {"t": 4, "pos": [1.6, 0.6, 0]}]},
        ],
        "lights": [{"id": "sun", "type": "sun", "color": "#ffd9a0",
                    "energy": 3, "pos": [5, -4, 8]}],
        "shots": [
            {"id": "s1", "name": "Walk-in", "duration": 2.0,
             "actors": ["hero"], "note": "bass hit on first step",
             "camera": {"lens_mm": 28, "shake": 0.35, "keyframes": [
                 {"t": 0, "pos": [-4, -6, 1.4], "look_at": [-2.5, 0, 1],
                  "easing": "ease_in_out"},
                 {"t": 2, "pos": [-1.5, -5, 1.5], "look_at": [0, 0, 1]}]}},
            {"id": "s2", "name": "Reveal", "duration": 1.2,
             "actors": ["hero", "rival"], "note": "hard cut, bass drop",
             "camera": {"lens_mm": 50, "shake": 0.6, "keyframes": [
                 {"t": 0, "pos": [0, -4.5, 1.2], "look_at": [0.8, 0.3, 1.2],
                  "easing": "ease_out"},
                 {"t": 1.2, "pos": [0, -3.4, 1.1],
                  "look_at": [0.8, 0.3, 1.2]}]}},
            {"id": "s3", "name": "Clash", "duration": 0.8,
             "actors": ["hero", "rival"], "note": "impact frame + shake spike",
             "camera": {"lens_mm": 35, "shake": 1.0, "keyframes": [
                 {"t": 0, "pos": [0.8, -4, 1.3], "look_at": [0.9, 0.4, 1]}]}},
        ],
    })


# -------------------------------------------------------------------- exports
def export_json(plan):
    return json.dumps(validate_plan(plan), ensure_ascii=False, indent=2,
                      sort_keys=True)


def export_blender_script(plan):
    """Blender Python (bpy) building placeholder rig + keyframes.

    Run locally or headless on Colab: blender -b -P sable_scene.py
    Placeholders are cubes/empties the user swaps for their own models.
    All user strings are embedded as one JSON literal — no interpolation.
    """
    p = validate_plan(plan)
    blob = json.dumps(p, ensure_ascii=False)
    return (
        '"""Generated by Sable SFM-style planner. Original placeholder scene;\n'
        'swap cubes for your own models. Render: blender -b -P this_file.py\n'
        'then render animation from Blender or: blender -b scene.blend -a"""\n'
        "import bpy, json, math\n"
        f"PLAN = json.loads({blob!r})\n"
        "bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()\n"
        "scene = bpy.context.scene\n"
        "scene.render.fps = PLAN['fps']\n"
        "scene.render.resolution_x, scene.render.resolution_y = PLAN['resolution']\n"
        "scene.frame_start = 1\n"
        "scene.frame_end = max(1, round(PLAN['duration'] * PLAN['fps']))\n"
        "world = bpy.data.worlds.new('SableWorld'); scene.world = world\n"
        "world.use_nodes = True\n"
        "bg = world.node_tree.nodes['Background']\n"
        "sky = PLAN['sky'].lstrip('#')\n"
        "bg.inputs[0].default_value = tuple(int(sky[i:i+2], 16)/255 for i in (0,2,4)) + (1,)\n"
        "def frame(t): return 1 + round(t * PLAN['fps'])\n"
        "actors = {}\n"
        "for a in PLAN['actors']:\n"
        "    bpy.ops.mesh.primitive_cube_add(size=1)\n"
        "    ob = bpy.context.object; ob.name = a['name']\n"
        "    ob.scale = (a['scale'],) * 3; actors[a['id']] = ob\n"
        "    for k in a['keyframes']:\n"
        "        f = frame(k['t'])\n"
        "        if 'pos' in k:\n"
        "            ob.location = k['pos']; ob.keyframe_insert('location', frame=f)\n"
        "        if 'rot' in k:\n"
        "            ob.rotation_euler = [math.radians(x) for x in k['rot']]\n"
        "            ob.keyframe_insert('rotation_euler', frame=f)\n"
        "        if 'scale' in k:\n"
        "            ob.scale = (k['scale'],) * 3; ob.keyframe_insert('scale', frame=f)\n"
        "for li in PLAN['lights']:\n"
        "    data = bpy.data.lights.new(li['id'], li['type'].upper())\n"
        "    data.energy = li['energy']\n"
        "    ob = bpy.data.objects.new(li['id'], data)\n"
        "    ob.location = li['pos']; scene.collection.objects.link(ob)\n"
        "    for k in li['keyframes']:\n"
        "        if 'energy' in k:\n"
        "            data.energy = k['energy']\n"
        "            data.keyframe_insert('energy', frame=frame(k['t']))\n"
        "# One camera per shot + timeline markers; bind cameras to markers\n"
        "# (Ctrl+B in Timeline) or render shots separately and cut in ffmpeg.\n"
        "for s in PLAN['shots']:\n"
        "    cam = bpy.data.cameras.new(s['id']); cam.lens = s['camera']['lens_mm']\n"
        "    ob = bpy.data.objects.new('CAM_' + s['id'], cam)\n"
        "    scene.collection.objects.link(ob)\n"
        "    for k in s['camera']['keyframes']:\n"
        "        f = frame(s['start'] + k['t'])\n"
        "        if 'pos' in k:\n"
        "            ob.location = k['pos']; ob.keyframe_insert('location', frame=f)\n"
        "        if 'lens_mm' in k:\n"
        "            cam.lens = k['lens_mm']; cam.keyframe_insert('lens', frame=f)\n"
        "    scene.timeline_markers.new(s['id'], frame=frame(s['start']))\n"
        "    if scene.camera is None: scene.camera = ob\n"
        "bpy.ops.wm.save_as_mainfile(filepath='sable_scene.blend')\n"
        "print('Sable scene saved: sable_scene.blend', PLAN['duration'], 's')\n"
    )


def export_hyperframes_html(plan):
    """Deterministic HyperFrames-style composition: .clip elements with
    data-start/data-duration; motion is a pure function of timeline time
    (seeded shake, no Date.now/Math.random/network)."""
    p = validate_plan(plan)
    blob = json.dumps(p, ensure_ascii=False).replace("</", "<\\/")
    clips = []
    for s in p["shots"]:
        actors = "".join(
            f'<div class="actor" data-actor="{html.escape(aid, quote=True)}" '
            f'style="background:{next(a["color"] for a in p["actors"] if a["id"] == aid)}">'
            f'{html.escape(next(a["name"] for a in p["actors"] if a["id"] == aid))}</div>'
            for aid in s["actors"])
        clips.append(
            f'<section class="clip shot" data-start="{s["start"]}" '
            f'data-duration="{s["duration"]}" '
            f'data-shot="{html.escape(s["id"], quote=True)}">'
            f'<div class="label">{html.escape(s["name"])}</div>{actors}</section>')
    return (
        "<!doctype html><html><head><meta charset=\"utf-8\">"
        f"<title>{html.escape(p['title'])}</title><style>"
        "body{margin:0;background:#111;font-family:sans-serif}"
        f".stage{{position:relative;width:{p['resolution'][0]}px;"
        f"height:{p['resolution'][1]}px;background:{p['sky']};overflow:hidden}}"
        ".clip{position:absolute;inset:0;display:none}"
        ".label{position:absolute;top:24px;left:32px;color:#fff;"
        "font-size:42px;text-shadow:2px 2px 0 #000}"
        ".actor{position:absolute;width:180px;height:300px;border-radius:24px;"
        "display:flex;align-items:flex-end;justify-content:center;color:#111;"
        "font-weight:700;padding:12px;box-sizing:border-box}"
        "</style></head><body>"
        f'<div class="stage" data-duration="{p["duration"]}">'
        + "".join(clips) +
        "</div><script>const PLAN=" + blob + ";\n"
        "window.__timelines={main:{plan:PLAN,seek(t){"
        "document.querySelectorAll('.clip').forEach(c=>{"
        "const s=+c.dataset.start,d=+c.dataset.duration;"
        "c.style.display=(t>=s&&t<s+d)?'block':'none';});}}};\n"
        "</script></body></html>")


def export_ffmpeg_argv(plan, frames_pattern="frames/frame_%04d.png",
                       output="sable_film.mp4", audio=None):
    """argv list (never shell) assembling a rendered image sequence."""
    p = validate_plan(plan)
    for v, what in ((frames_pattern, "frames_pattern"), (output, "output")):
        if (not isinstance(v, str) or not v or len(v) > 200 or
                any(c in v for c in ";&|`$<>\n\r") or v.startswith("-")):
            raise PlanError(f"{what} is not a safe relative path")
    argv = ["ffmpeg", "-y", "-framerate", str(p["fps"]),
            "-i", frames_pattern]
    if audio:
        if not isinstance(audio, str) or any(c in audio for c in ";&|`$<>\n\r"):
            raise PlanError("audio is not a safe relative path")
        argv += ["-i", audio, "-shortest"]
    argv += ["-c:v", "libx264", "-pix_fmt", "yuv420p",
             "-r", str(p["fps"]), output]
    return {"argv": argv, "duration_s": p["duration"],
            "note": "run after Blender/HyperFrames renders the frames"}


def export_colab_notebook(plan):
    """Colab .ipynb (JSON string) for the user's own Colab GPU hours.

    Honest header inside: SFM itself cannot run there (Windows-only);
    Blender headless + ffmpeg can. User opens/runs it themselves.
    """
    p = validate_plan(plan)
    blender = export_blender_script(p)

    def md(src):
        return {"cell_type": "markdown", "metadata": {}, "source": src}

    def code(src):
        return {"cell_type": "code", "metadata": {}, "source": src,
                "execution_count": None, "outputs": []}

    nb = {"nbformat": 4, "nbformat_minor": 5,
          "metadata": {"kernelspec": {"name": "python3",
                                      "display_name": "Python 3"},
                       "accelerator": "GPU"},
          "cells": [
              md("# Sable film render on Colab\n\n"
                 "**Honest note:** Valve Source Filmmaker itself cannot run "
                 "here — it is Windows/Steam-only and needs a display. "
                 "This notebook is the working equivalent for your Colab "
                 "hours: Blender (headless, GPU) renders the scene Sable "
                 "planned, ffmpeg cuts/encodes it. Actors are placeholder "
                 "cubes — swap in your own models in the .blend.\n\n"
                 "Runtime → Change runtime type → GPU, then Run all. "
                 "Colab sessions/hours are yours; download the MP4 before "
                 "the session ends."),
              code("!nvidia-smi -L || echo 'No GPU: Runtime > Change runtime type > GPU'"),
              code("# Blender headless (official Ubuntu package on Colab)\n"
                   "!apt-get -qq update && apt-get -qq install -y blender ffmpeg > /dev/null\n"
                   "!blender --version | head -1 && ffmpeg -version | head -1"),
              code("%%writefile sable_scene.py\n" + blender),
              code("# Build the .blend, then render frames (GPU: Cycles, few samples first)\n"
                   "!blender -b -P sable_scene.py\n"
                   "!mkdir -p frames && blender -b sable_scene.blend "
                   "-E CYCLES -o frames/frame_#### -a"),
              code("# Encode the film\n"
                   f"!ffmpeg -y -framerate {p['fps']} -i frames/frame_%04d.png "
                   "-c:v libx264 -pix_fmt yuv420p sable_film.mp4\n"
                   "from google.colab import files; files.download('sable_film.mp4')"),
              md("Faster alternative for 2D/motion-graphics shots: render the "
                 "HyperFrames HTML Sable exported (Node 22 + FFmpeg) instead "
                 "of Blender. Heavy 3D belongs in Blender; keep sample "
                 "counts low while Colab hours are limited."),
          ]}
    return json.dumps(nb, ensure_ascii=False, indent=1)


# ------------------------------------------------------------- animatic render
def _rgb(hexcolor):
    return tuple(int(hexcolor[i:i + 2], 16) for i in (1, 3, 5))


def _bass_wav(duration, hits, rate=22050):
    """Synthesized heavy-bass hits (sine drop 90->38Hz + click), stdlib."""
    n = int(duration * rate)
    buf = bytearray()
    for i in range(n):
        t = i / rate
        v = 0.0
        for h in hits:
            dt = t - h
            if 0 <= dt < 0.45:
                f = 38 + 52 * math.exp(-dt * 14)
                v += math.sin(2 * math.pi * f * dt) * math.exp(-dt * 7)
        buf += struct.pack("<h", int(max(-1, min(1, v)) * 30000))
    hdr = (b"RIFF" + struct.pack("<I", 36 + len(buf)) + b"WAVEfmt " +
           struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16) +
           b"data" + struct.pack("<I", len(buf)))
    return hdr + bytes(buf)


def render_animatic(plan, width=480, height=270, max_frames=240):
    """Actually render a small storyboard MP4 here via ffmpeg.

    2D side view: sky gradient, ground, actor blocks (head+body) moving by
    their keyframes, camera shake offset, bass hits at shot starts.
    Caps keep CPU/RAM tiny. Returns {mp4_base64, bytes, frames, ...}.
    """
    p = validate_plan(plan)
    if shutil.which("ffmpeg") is None:
        raise PlanError("ffmpeg not available on this server")
    for v, lo, hi, what in ((width, 64, 854, "width"),
                            (height, 64, 480, "height"),
                            (max_frames, 1, 480, "max_frames")):
        if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
            raise PlanError(f"{what} must be an int within [{lo}, {hi}]")
    width -= width % 2
    height -= height % 2
    fps = min(p["fps"], 24)
    frames = min(max_frames, max(1, round(p["duration"] * fps)))
    dur = frames / fps
    sky, ground = _rgb(p["sky"]), (52, 40, 30)
    colors = {a["id"]: _rgb(a["color"]) for a in p["actors"]}
    scales = {a["id"]: a["scale"] for a in p["actors"]}

    def frame_bytes(fi):
        t = fi / fps
        st = sample(p, min(t, p["duration"]))
        shake_x = int((st["camera"]["pos"][0] -
                       _interp(next(s for s in p["shots"]
                                    if s["id"] == st["shot"])
                               ["camera"]["keyframes"],
                               st["shot_local_t"], "pos",
                               [0, -6, 1.6])[0]) * 60)
        img = bytearray(width * height * 3)
        horizon = int(height * 0.78)
        for y in range(height):
            if y < horizon:
                u = y / horizon
                row = bytes(int(sky[c] * (1 - 0.45 * u)) for c in range(3))
            else:
                row = bytes(ground)
            img[y * width * 3:(y + 1) * width * 3] = row * width
        for aid, a in st["actors"].items():
            sc = a["scale"] * scales[aid]
            bw, bh = int(42 * sc), int(92 * sc)
            cx = int(width / 2 + a["pos"][0] * 55) + shake_x
            base = horizon - int(a["pos"][2] * 55)
            col = bytes(colors[aid])
            dark = bytes(int(c * 0.55) for c in colors[aid])
            for y in range(max(0, base - bh), min(height, base)):
                x0, x1 = max(0, cx - bw // 2), min(width, cx + bw // 2)
                if x1 > x0:
                    img[(y * width + x0) * 3:(y * width + x1) * 3] = \
                        (dark if y > base - bh // 3 else col) * (x1 - x0)
            r = max(6, bw // 2)                      # head circle
            cy = base - bh - r
            for y in range(max(0, cy - r), min(height, cy + r)):
                dx = int(math.sqrt(max(0, r * r - (y - cy) ** 2)))
                x0, x1 = max(0, cx - dx), min(width, cx + dx)
                if x1 > x0:
                    img[(y * width + x0) * 3:(y * width + x1) * 3] = \
                        col * (x1 - x0)
        return bytes(img)

    hits = [s["start"] for s in p["shots"]]
    import os, tempfile
    with tempfile.TemporaryDirectory() as td:
        wav = os.path.join(td, "bass.wav")
        with open(wav, "wb") as fh:
            fh.write(_bass_wav(dur, hits))
        proc = subprocess.Popen(
            ["ffmpeg", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
             "-s", f"{width}x{height}", "-r", str(fps), "-i", "-",
             "-i", wav, "-map", "0:v", "-map", "1:a", "-c:v", "libx264",
             "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac",
             "-shortest", "-movflags", "frag_keyframe+empty_moov",
             "-f", "mp4", "pipe:1"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL)
        try:
            for fi in range(frames):
                proc.stdin.write(frame_bytes(fi))
            proc.stdin.close()
            mp4 = proc.stdout.read(8 * 1024 * 1024 + 1)
            proc.stdout.close()
            proc.wait(timeout=60)
        except Exception:
            proc.kill()
            raise
    if proc.returncode != 0 or len(mp4) < 1000 or b"ftyp" not in mp4[:32]:
        raise PlanError("animatic render failed")
    if len(mp4) > 8 * 1024 * 1024:
        raise PlanError("animatic exceeds 8MB cap; shorten the plan")
    return {"mp4_base64": base64.b64encode(mp4).decode(),
            "bytes": len(mp4), "frames": frames, "fps": fps,
            "duration_s": round(dur, 3), "resolution": [width, height],
            "bass_hits_at_s": hits,
            "note": "storyboard animatic (2D placeholders), not a 3D render"}


# ------------------------------------------------------------------ dispatcher
_OPS = {
    "status": lambda b: status(),
    "template": lambda b: template_plan(b.get("style", "raw")),
    "validate": lambda b: validate_plan(b.get("plan")),
    "sample": lambda b: sample(b.get("plan"), b.get("t", 0)),
    "shot_list": lambda b: shot_list(b.get("plan")),
    "export_json": lambda b: {"json": export_json(b.get("plan"))},
    "export_blender": lambda b: {"script": export_blender_script(b.get("plan"))},
    "export_hyperframes": lambda b: {"html": export_hyperframes_html(b.get("plan"))},
    "export_ffmpeg": lambda b: export_ffmpeg_argv(
        b.get("plan"), b.get("frames_pattern", "frames/frame_%04d.png"),
        b.get("output", "sable_film.mp4"), b.get("audio")),
    "export_colab": lambda b: {"notebook_json": export_colab_notebook(b.get("plan"))},
    "animatic": lambda b: render_animatic(
        b.get("plan"), b.get("width", 480), b.get("height", 270),
        b.get("max_frames", 240)),
}


def run(body):
    if not isinstance(body, dict) or body.get("op") not in _OPS:
        return {"ok": False, "error": f"op must be one of {sorted(_OPS)}"}
    try:
        return {"ok": True, "op": body["op"], "result": _OPS[body["op"]](body)}
    except PlanError as exc:
        return {"ok": False, "op": body["op"], "error": str(exc)}
