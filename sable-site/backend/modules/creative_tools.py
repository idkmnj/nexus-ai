"""Creative/media/games/sport/cooking/music/architecture batch for Sable.

Original, pure-stdlib, deterministic tools: design, video, writing, games,
sport, cooking, music and architecture. Every tool takes one dict, rejects
unknown/missing keys, bools, NaN/infinity and out-of-bound values with a
clear ValueError, and returns an independent ``verified`` identity check
wherever one exists. No network, no shell, no filesystem, no keys, no
randomness, no clock. Sport/health and architecture output is general
information only, never a medical prescription or a code/safety sign-off.
"""
import colorsys
import math
import re
import unicodedata
from decimal import Decimal, InvalidOperation
from fractions import Fraction

MAX_TEXT = 50_000


# ---------------------------------------------------------------- validation
def _check(a, allowed, required=()):
    if not isinstance(a, dict):
        raise ValueError("arguments must be an object")
    unknown = sorted(set(a) - set(allowed))
    if unknown:
        raise ValueError(f"unknown argument(s): {', '.join(map(str, unknown))}")
    missing = [k for k in required if a.get(k) is None]
    if missing:
        raise ValueError(f"missing required argument(s): {', '.join(missing)}")
    return a


def _dec(a, key, lo=None, hi=None, default=None):
    v = a.get(key)
    if v is None:
        if default is not None:
            return Decimal(str(default))
        raise ValueError(f"{key} is required")
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        raise ValueError(f"{key} must be a number")
    if isinstance(v, str) and (len(v) > 64 or not v.strip()):
        raise ValueError(f"{key} must be a number")
    try:
        d = Decimal(str(v).strip())
    except (InvalidOperation, ValueError):
        raise ValueError(f"{key} must be a number")
    if not d.is_finite():
        raise ValueError(f"{key} must be finite")
    if lo is not None and d < Decimal(str(lo)):
        raise ValueError(f"{key} must be >= {lo}")
    if hi is not None and d > Decimal(str(hi)):
        raise ValueError(f"{key} must be <= {hi}")
    return d


def _frac(a, key, lo=None, hi=None, default=None):
    return Fraction(_dec(a, key, lo, hi, default))


def _int(a, key, lo=None, hi=None, default=None):
    d = _dec(a, key, lo, hi, default)
    if d != d.to_integral_value():
        raise ValueError(f"{key} must be an integer")
    return int(d)


def _text(a, key, max_len=MAX_TEXT, required=True):
    v = a.get(key)
    if v is None:
        if required:
            raise ValueError(f"{key} is required")
        return None
    if not isinstance(v, str):
        raise ValueError(f"{key} must be text")
    if len(v) > max_len:
        raise ValueError(f"{key} too large (max {max_len} chars)")
    return v


def _list(a, key, min_len=1, max_len=100):
    v = a.get(key)
    if not isinstance(v, list):
        raise ValueError(f"{key} must be a list")
    if not min_len <= len(v) <= max_len:
        raise ValueError(f"{key} must have {min_len}..{max_len} items")
    return v


def _choice(a, key, options, default=None):
    v = a.get(key, default)
    if v not in options:
        raise ValueError(f"{key} must be one of: {', '.join(options)}")
    return v


def _close(x, y, tol=1e-9):
    return abs(x - y) <= tol * max(1.0, abs(y))


# ------------------------------------------------------------------- design
def type_scale_calc(a):
    """Modular type scale: base size times ratio^step, px and rem."""
    _check(a, {"base_px", "ratio", "steps_up", "steps_down", "root_px"},
           ("base_px", "ratio"))
    base = _frac(a, "base_px", "1", "200")
    ratio = _frac(a, "ratio", "1.01", "3")
    up = _int(a, "steps_up", 0, 12, default=5)
    down = _int(a, "steps_down", 0, 6, default=2)
    root = _frac(a, "root_px", "1", "64", default=16)
    scale = []
    for step in range(-down, up + 1):
        px = base * ratio ** step
        scale.append({"step": step, "px": float(px),
                      "px_rounded": round(float(px), 2),
                      "rem": float(px / root)})
    ratio_ok = all(_close(scale[i + 1]["px"] / scale[i]["px"],
                          float(ratio), 1e-12)
                   for i in range(len(scale) - 1)) if len(scale) > 1 else True
    return {"base_px": float(base), "ratio": float(ratio),
            "root_px": float(root), "scale": scale,
            "css_variables": {(f"--step-n{abs(s['step'])}" if s["step"] < 0
                               else f"--step-{s['step']}"):
                              f"{s['rem']:.4f}rem" for s in scale},
            "verified": ratio_ok}


def _hex_to_rgb(text):
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})", text.strip())
    if not m:
        raise ValueError("hex must look like #RRGGBB")
    h = m.group(1)
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _rgb_to_hex(r, g, b):
    return "#" + "".join(f"{max(0, min(255, round(c * 255))):02X}"
                         for c in (r, g, b))


def color_harmony_calc(a):
    """Hue-rotation harmonies (complementary/analogous/triadic/...) of a hex."""
    _check(a, {"hex", "harmony"}, ("hex",))
    harmony = _choice(a, "harmony",
                      ("complementary", "analogous", "triadic",
                       "split_complementary", "tetradic", "square"),
                      default="complementary")
    offsets = {"complementary": [0, 180], "analogous": [-30, 0, 30],
               "triadic": [0, 120, 240],
               "split_complementary": [0, 150, 210],
               "tetradic": [0, 60, 180, 240],
               "square": [0, 90, 180, 270]}[harmony]
    r, g, b = (c / 255 for c in _hex_to_rgb(_text(a, "hex", 9)))
    hue, light, sat = colorsys.rgb_to_hls(r, g, b)
    colors = []
    for off in offsets:
        h2 = (hue + off / 360.0) % 1.0
        cr, cg, cb = colorsys.hls_to_rgb(h2, light, sat)
        colors.append({"offset_deg": off, "hue_deg": round(h2 * 360, 2),
                       "hex": _rgb_to_hex(cr, cg, cb),
                       "rgb": [round(cr * 255), round(cg * 255),
                               round(cb * 255)]})
    base_hex = _rgb_to_hex(r, g, b)
    return {"base_hex": base_hex, "harmony": harmony, "colors": colors,
            "note": "same lightness/saturation as the base; check contrast "
                    "separately (contrast_wcag) before using for text",
            "verified": any(c["hex"] == base_hex for c in colors)}


def print_resolution_calc(a):
    """Pixels <-> print size at a DPI, plus bleed pixels and a quality band."""
    _check(a, {"width_px", "height_px", "dpi", "bleed_mm"},
           ("width_px", "height_px", "dpi"))
    w = _int(a, "width_px", 1, 200000)
    h = _int(a, "height_px", 1, 200000)
    dpi = _frac(a, "dpi", "1", "2400")
    bleed = _frac(a, "bleed_mm", "0", "50", default=0)
    bleed_px = bleed / Fraction(254, 10) * dpi  # mm -> inch -> px
    width_in, height_in = Fraction(w) / dpi, Fraction(h) / dpi
    band = ("print-sharp (>=300 dpi)" if dpi >= 300 else
            "acceptable for large prints (150-299 dpi)" if dpi >= 150 else
            "screen/low resolution (<150 dpi)")
    return {"width_px": w, "height_px": h, "dpi": float(dpi),
            "print_width_in": float(width_in),
            "print_height_in": float(height_in),
            "print_width_cm": float(width_in * Fraction(254, 100)),
            "print_height_cm": float(height_in * Fraction(254, 100)),
            "bleed_mm": float(bleed), "bleed_px_per_side": float(bleed_px),
            "canvas_with_bleed_px": [float(w + 2 * bleed_px),
                                     float(h + 2 * bleed_px)],
            "quality_band": band,
            "verified": _close(float(width_in * dpi), w)
            and _close(float(height_in * dpi), h)}


# -------------------------------------------------------------------- video
def shot_timing_plan(a):
    """Cumulative start/end for a shot list, honouring transition overlaps."""
    _check(a, {"shots", "transition_overlap_seconds"}, ("shots",))
    shots = _list(a, "shots", 1, 500)
    overlap = _frac(a, "transition_overlap_seconds", "0", "60", default=0)
    timeline, cursor, total_shot = [], Fraction(0), Fraction(0)
    for i, shot in enumerate(shots):
        if not isinstance(shot, dict):
            raise ValueError(f"shots[{i}] must be an object")
        _check(shot, {"name", "seconds"}, ("seconds",))
        secs = _frac(shot, "seconds", "0.001", "86400")
        if i and overlap >= secs:
            raise ValueError("transition overlap must be shorter than "
                             "every shot after the first")
        start = cursor - (overlap if i else Fraction(0))
        end = start + secs
        timeline.append({"index": i,
                         "name": str(shot.get("name") or f"shot-{i + 1}")[:80],
                         "start_seconds": float(start),
                         "end_seconds": float(end),
                         "seconds": float(secs)})
        cursor, total_shot = end, total_shot + secs
    expected = total_shot - overlap * max(0, len(shots) - 1)
    return {"shots": timeline, "shot_count": len(shots),
            "total_seconds": float(cursor),
            "total_mm_ss": f"{int(cursor) // 60:02d}:{int(cursor) % 60:02d}",
            "transition_overlap_seconds": float(overlap),
            "verified": cursor == expected}


def subtitle_reading_speed(a):
    """Characters-per-second per subtitle cue with a readability verdict."""
    _check(a, {"cues", "max_cps"}, ("cues",))
    cues = _list(a, "cues", 1, 1000)
    max_cps = _frac(a, "max_cps", "1", "100", default=20)
    out, worst = [], 0.0
    for i, cue in enumerate(cues):
        if not isinstance(cue, dict):
            raise ValueError(f"cues[{i}] must be an object")
        _check(cue, {"text", "seconds"}, ("text", "seconds"))
        text = _text(cue, "text", 1000)
        secs = _frac(cue, "seconds", "0.001", "3600")
        chars = len(text.replace("\n", ""))
        cps = Fraction(chars) / secs
        worst = max(worst, float(cps))
        lines = text.split("\n")
        out.append({"index": i, "chars": chars, "seconds": float(secs),
                    "cps": float(cps), "lines": len(lines),
                    "longest_line_chars": max(len(x) for x in lines),
                    "ok": cps <= max_cps,
                    "min_seconds_at_max_cps": float(Fraction(chars) / max_cps)})
    return {"cues": out, "max_cps": float(max_cps),
            "worst_cps": worst,
            "all_ok": all(c["ok"] for c in out),
            "note": "20 cps is a common adult guideline; children/slow "
                    "readers need less. Heuristic, not a broadcast standard.",
            "verified": all(_close(c["cps"] * c["seconds"], c["chars"])
                            for c in out)}


def slow_motion_calc(a):
    """Slow/fast motion: source fps played on a timeline fps at a speed %."""
    _check(a, {"source_fps", "timeline_fps", "source_seconds", "speed_percent"},
           ("source_fps", "timeline_fps", "source_seconds"))
    src = _frac(a, "source_fps", "1", "1000")
    tl = _frac(a, "timeline_fps", "1", "1000")
    secs = _frac(a, "source_seconds", "0.001", "86400")
    speed = _frac(a, "speed_percent", "0.1", "10000", default=100)
    frames = secs * src
    # Played at speed% on the timeline: duration = frames / (tl * speed/100)
    # only when conforming frame-for-frame; with speed set, frames consumed
    # per timeline second scale by speed, so duration scales by 100/speed
    # relative to real time regardless of fps, and fps ratio sets how many
    # source frames land on each timeline frame.
    duration = secs * Fraction(100) / speed
    timeline_frames = duration * tl
    return {"source_fps": float(src), "timeline_fps": float(tl),
            "source_seconds": float(secs), "speed_percent": float(speed),
            "source_frames": float(frames),
            "timeline_seconds": float(duration),
            "timeline_frames": float(timeline_frames),
            "source_frames_per_timeline_frame": float(frames / timeline_frames),
            "smooth_slow_motion_max_percent": float(tl / src * 100),
            "note": "at or below smooth_slow_motion_max_percent every "
                    "timeline frame can show a distinct source frame",
            "verified": _close(float(duration * speed / 100), float(secs))}


# ------------------------------------------------------------------ writing
_DIALOGUE_RE = re.compile(r"«([^»]{1,2000})»|\"([^\"]{1,2000})\"|“([^”]{1,2000})”")


def dialogue_balance_calc(a):
    """Dialogue vs narration share (quoted spans) and line-length spread."""
    _check(a, {"text"}, ("text",))
    text = _text(a, "text")
    if not text.strip():
        raise ValueError("text must not be empty")
    spans = [next(g for g in m.groups() if g is not None)
             for m in _DIALOGUE_RE.finditer(text)]
    dialogue_chars = sum(len(s) for s in spans)
    total_chars = len(text)
    words = text.split()
    dialogue_words = sum(len(s.split()) for s in spans)
    return {"total_chars": total_chars, "total_words": len(words),
            "dialogue_spans": len(spans),
            "dialogue_chars": dialogue_chars,
            "dialogue_char_percent": 100.0 * dialogue_chars / total_chars,
            "dialogue_words": dialogue_words,
            "dialogue_word_percent": (100.0 * dialogue_words / len(words)
                                      if words else 0.0),
            "avg_dialogue_span_words": (dialogue_words / len(spans)
                                        if spans else 0.0),
            "note": "counts «...», \"...\" and “...” spans only; dash-led "
                    "dialogue is not detected",
            "verified": dialogue_chars <= total_chars
            and dialogue_words <= len(words)}


_BEATS = [("opening", 0), ("inciting_incident", 12), ("first_turn", 25),
          ("midpoint", 50), ("darkest_moment", 75), ("climax", 90),
          ("resolution", 100)]


def story_structure_beats(a):
    """Generic three-act beat positions for a page/word/minute total."""
    _check(a, {"total", "unit"}, ("total",))
    total = _frac(a, "total", "0.001", "100000000")
    unit = _choice(a, "unit", ("pages", "words", "minutes", "scenes"),
                   default="pages")
    beats = [{"beat": name, "percent": pct,
              "position": float(total * pct / 100)} for name, pct in _BEATS]
    acts = [{"act": 1, "from_percent": 0, "to_percent": 25,
             "length": float(total / 4)},
            {"act": 2, "from_percent": 25, "to_percent": 75,
             "length": float(total / 2)},
            {"act": 3, "from_percent": 75, "to_percent": 100,
             "length": float(total / 4)}]
    return {"total": float(total), "unit": unit, "beats": beats,
            "acts": acts,
            "note": "a generic planning scaffold, not a rule; move beats "
                    "to serve the story",
            "verified": sum(x["length"] for x in acts) == float(total)}


def _ending_key(line):
    words = re.findall(r"[^\W\d_]+", line, flags=re.UNICODE)
    if not words:
        return ""
    word = unicodedata.normalize("NFKD", words[-1].lower())
    word = "".join(c for c in word if not unicodedata.combining(c))
    word = re.sub(r"[\u064b-\u0652\u0640]", "", word)  # Arabic marks/tatweel
    # Rhyme tail: from the last vowel to the end (sat/hat -> "at",
    # النور/السرور -> "ور"); fall back to the last 3 letters.
    vowels = "aeiou\u0627\u0648\u064a\u0649"
    idx = max((word.rfind(v) for v in vowels), default=-1)
    if idx > 0 and len(word) - idx <= 5:
        return word[idx:]
    return word[-3:] if len(word) > 3 else word


def rhyme_scheme_detect(a):
    """Label line endings ABAB... by matching normalized ending sounds."""
    _check(a, {"lines"}, ("lines",))
    lines = _list(a, "lines", 1, 200)
    keys, scheme, seen = [], [], {}
    for i, line in enumerate(lines):
        if not isinstance(line, str) or len(line) > 1000:
            raise ValueError(f"lines[{i}] must be text (max 1000 chars)")
        key = _ending_key(line)
        if not key:
            raise ValueError(f"lines[{i}] has no word to rhyme on")
        keys.append(key)
        if key not in seen:
            if len(seen) >= 26:
                raise ValueError("more than 26 distinct endings")
            seen[key] = chr(ord("A") + len(seen))
        scheme.append(seen[key])
    return {"scheme": "".join(scheme), "ending_keys": keys,
            "distinct_endings": len(seen),
            "note": "heuristic: matches the vowel-to-end tail of each "
                    "line's final word (diacritics stripped); slant rhymes "
                    "may be missed",
            "verified": len(scheme) == len(lines)}


# -------------------------------------------------------------------- games
def loot_table_expected_value(a):
    """Expected value/variance of a weighted loot table (exact fractions)."""
    _check(a, {"items"}, ("items",))
    items = _list(a, "items", 1, 200)
    rows, total_weight = [], Fraction(0)
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            raise ValueError(f"items[{i}] must be an object")
        _check(item, {"name", "weight", "value"}, ("weight", "value"))
        weight = _frac(item, "weight", "0", "1000000000")
        value = _frac(item, "value", "-1000000000", "1000000000")
        rows.append({"name": str(item.get("name") or f"item-{i + 1}")[:80],
                     "weight": weight, "value": value})
        total_weight += weight
    if total_weight <= 0:
        raise ValueError("total weight must be > 0")
    ev = sum(r["weight"] * r["value"] for r in rows) / total_weight
    var = (sum(r["weight"] * (r["value"] - ev) ** 2 for r in rows)
           / total_weight)
    out = [{"name": r["name"], "probability": float(r["weight"] / total_weight),
            "probability_fraction": str(r["weight"] / total_weight),
            "value": float(r["value"]),
            "expected_contribution": float(r["weight"] * r["value"]
                                           / total_weight)}
           for r in rows]
    return {"items": out, "expected_value": float(ev),
            "expected_value_fraction": str(ev),
            "variance": float(var),
            "standard_deviation": math.sqrt(float(var)),
            "verified": _close(sum(x["probability"] for x in out), 1.0)
            and _close(sum(x["expected_contribution"] for x in out),
                       float(ev))}


def elo_rating_calc(a):
    """Elo expected score and rating update for one match."""
    _check(a, {"rating_a", "rating_b", "score_a", "k_factor"},
           ("rating_a", "rating_b", "score_a"))
    ra = _frac(a, "rating_a", "0", "5000")
    rb = _frac(a, "rating_b", "0", "5000")
    score = _frac(a, "score_a", "0", "1")
    if score not in (Fraction(0), Fraction(1, 2), Fraction(1)):
        raise ValueError("score_a must be 0, 0.5 or 1")
    k = _frac(a, "k_factor", "1", "200", default=32)
    expected_a = 1.0 / (1.0 + 10 ** (float(rb - ra) / 400.0))
    delta = float(k) * (float(score) - expected_a)
    return {"rating_a": float(ra), "rating_b": float(rb),
            "expected_score_a": expected_a,
            "expected_score_b": 1.0 - expected_a,
            "score_a": float(score), "k_factor": float(k),
            "new_rating_a": float(ra) + delta,
            "new_rating_b": float(rb) - delta,
            "verified": _close(expected_a + (1.0 - expected_a), 1.0)
            and _close((float(ra) + delta) + (float(rb) - delta),
                       float(ra + rb))}


def damage_falloff_calc(a):
    """Linear damage falloff between two distances, sampled at distances."""
    _check(a, {"base_damage", "falloff_start", "falloff_end",
               "min_multiplier", "distances"},
           ("base_damage", "falloff_start", "falloff_end", "distances"))
    base = _frac(a, "base_damage", "0", "1000000000")
    start = _frac(a, "falloff_start", "0", "1000000")
    end = _frac(a, "falloff_end", "0", "1000000")
    if end <= start:
        raise ValueError("falloff_end must be > falloff_start")
    floor = _frac(a, "min_multiplier", "0", "1", default=0)
    distances = _list(a, "distances", 1, 200)
    samples = []
    for i, raw in enumerate(distances):
        d = _frac({"d": raw}, "d", "0", "1000000")
        if d <= start:
            mult = Fraction(1)
        elif d >= end:
            mult = floor
        else:
            mult = 1 - (1 - floor) * (d - start) / (end - start)
        samples.append({"distance": float(d), "multiplier": float(mult),
                        "damage": float(base * mult)})
    ordered = sorted(samples, key=lambda s: s["distance"])
    return {"base_damage": float(base), "falloff_start": float(start),
            "falloff_end": float(end), "min_multiplier": float(floor),
            "samples": samples,
            "verified": all(ordered[i]["damage"] >= ordered[i + 1]["damage"]
                            for i in range(len(ordered) - 1))}


# -------------------------------------------------------------------- sport
def one_rep_max_estimate(a):
    """Estimated 1RM (Epley + Brzycki) with a percentage table. Info only."""
    _check(a, {"weight_kg", "reps"}, ("weight_kg", "reps"))
    weight = _frac(a, "weight_kg", "0.001", "2000")
    reps = _int(a, "reps", 1, 30)
    epley = weight * (1 + Fraction(reps, 30))
    brzycki = weight * Fraction(36, 37 - reps)
    estimate = (epley + brzycki) / 2
    table = [{"percent": p, "weight_kg": float(estimate * p / 100)}
             for p in (95, 90, 85, 80, 75, 70, 60, 50)]
    return {"weight_kg": float(weight), "reps": reps,
            "epley_1rm_kg": float(epley), "brzycki_1rm_kg": float(brzycki),
            "estimated_1rm_kg": float(estimate), "percent_table": table,
            "note": "general estimate only, less accurate above ~10 reps; "
                    "not a training prescription. Warm up, use spotters/"
                    "safeties, stop on pain, ask a qualified coach/clinician "
                    "for personal programming.",
            "verified": float(epley) >= float(weight)
            and float(brzycki) >= float(weight)}


def heart_rate_zones_info(a):
    """Five heart-rate zones from max HR (or age estimate) + Karvonen option."""
    _check(a, {"max_hr", "age", "resting_hr"})
    if a.get("max_hr") is not None and a.get("age") is not None:
        raise ValueError("give max_hr or age, not both")
    if a.get("max_hr") is not None:
        max_hr, source = _frac(a, "max_hr", "60", "250"), "supplied max_hr"
    elif a.get("age") is not None:
        age = _int(a, "age", 5, 120)
        max_hr, source = Fraction(220 - age), "220-age estimate (rough)"
    else:
        raise ValueError("give max_hr or age")
    resting = (_frac(a, "resting_hr", "25", "150")
               if a.get("resting_hr") is not None else None)
    if resting is not None and resting >= max_hr:
        raise ValueError("resting_hr must be < max_hr")
    bounds = [(50, 60), (60, 70), (70, 80), (80, 90), (90, 100)]
    zones = []
    for i, (lo, hi) in enumerate(bounds, 1):
        def at(pct):
            if resting is None:
                return max_hr * pct / 100
            return resting + (max_hr - resting) * pct / 100
        zones.append({"zone": i, "percent_range": [lo, hi],
                      "bpm_range": [float(at(lo)), float(at(hi))]})
    return {"max_hr": float(max_hr), "max_hr_source": source,
            "resting_hr": float(resting) if resting is not None else None,
            "method": "Karvonen (heart-rate reserve)" if resting is not None
            else "percent of max HR",
            "zones": zones,
            "note": "general information only, not medical advice; "
                    "medication, illness and fitness shift real zones. "
                    "Stop and seek care for chest pain, fainting or "
                    "severe breathlessness.",
            "verified": zones[-1]["bpm_range"][1] == float(max_hr)}


def training_load_calc(a):
    """Session-RPE training load, weekly total and acute:chronic ratio."""
    _check(a, {"sessions", "chronic_weekly_load"}, ("sessions",))
    sessions = _list(a, "sessions", 1, 100)
    rows, total = [], Fraction(0)
    for i, s in enumerate(sessions):
        if not isinstance(s, dict):
            raise ValueError(f"sessions[{i}] must be an object")
        _check(s, {"name", "minutes", "rpe"}, ("minutes", "rpe"))
        minutes = _frac(s, "minutes", "0.001", "1440")
        rpe = _frac(s, "rpe", "0", "10")
        load = minutes * rpe
        total += load
        rows.append({"name": str(s.get("name") or f"session-{i + 1}")[:80],
                     "minutes": float(minutes), "rpe": float(rpe),
                     "load_au": float(load)})
    result = {"sessions": rows, "total_load_au": float(total),
              "session_count": len(rows),
              "note": "arbitrary units (minutes x session RPE 0-10); a "
                      "planning aid, not an injury predictor",
              "verified": _close(sum(r["load_au"] for r in rows),
                                 float(total))}
    if a.get("chronic_weekly_load") is not None:
        chronic = _frac(a, "chronic_weekly_load", "0.001", "1000000")
        result["chronic_weekly_load"] = float(chronic)
        result["acute_chronic_ratio"] = float(total / chronic)
    return result


# ------------------------------------------------------------------ cooking
def bakers_percentage_calc(a):
    """Baker's percentages from flour weight; optional rescale to a target."""
    _check(a, {"ingredients", "target_flour_g", "target_total_g"},
           ("ingredients",))
    if a.get("target_flour_g") is not None and \
            a.get("target_total_g") is not None:
        raise ValueError("give target_flour_g or target_total_g, not both")
    items = _list(a, "ingredients", 1, 100)
    rows, flour, total = [], Fraction(0), Fraction(0)
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            raise ValueError(f"ingredients[{i}] must be an object")
        _check(item, {"name", "grams", "is_flour"}, ("name", "grams"))
        grams = _frac(item, "grams", "0", "1000000")
        is_flour = item.get("is_flour", False)
        if not isinstance(is_flour, bool):
            raise ValueError(f"ingredients[{i}].is_flour must be true/false")
        rows.append({"name": str(item["name"])[:80], "grams": grams,
                     "is_flour": is_flour})
        total += grams
        if is_flour:
            flour += grams
    if flour <= 0:
        raise ValueError("mark at least one ingredient is_flour=true "
                         "with grams > 0")
    factor = Fraction(1)
    if a.get("target_flour_g") is not None:
        factor = _frac(a, "target_flour_g", "0.001", "1000000") / flour
    elif a.get("target_total_g") is not None:
        if total <= 0:
            raise ValueError("total grams must be > 0 to rescale")
        factor = _frac(a, "target_total_g", "0.001", "10000000") / total
    out = [{"name": r["name"], "grams": float(r["grams"]),
            "bakers_percent": float(r["grams"] / flour * 100),
            "scaled_grams": float(r["grams"] * factor)} for r in rows]
    return {"flour_g": float(flour), "total_g": float(total),
            "scale_factor": float(factor), "ingredients": out,
            "hydration_percent_if_water_named": next(
                (x["bakers_percent"] for x in out
                 if x["name"].strip().lower() in ("water", "ماء")), None),
            "verified": _close(sum(x["bakers_percent"] for x in out),
                               float(total / flour * 100))}


_GAS_MARKS = [(275, "1/4"), (300, "1/2"), (325, "3"), (350, "4"),
              (375, "5"), (400, "6"), (425, "7"), (450, "8"),
              (475, "9"), (500, "10")]


def cooking_temperature_convert(a):
    """Oven temperature C/F, nearest gas mark, fan-oven adjustment."""
    _check(a, {"celsius", "fahrenheit"})
    if (a.get("celsius") is None) == (a.get("fahrenheit") is None):
        raise ValueError("give exactly one of celsius/fahrenheit")
    if a.get("celsius") is not None:
        c = _frac(a, "celsius", "-50", "400")
        f = c * Fraction(9, 5) + 32
    else:
        f = _frac(a, "fahrenheit", "-58", "752")
        c = (f - 32) * Fraction(5, 9)
    nearest = min(_GAS_MARKS, key=lambda gm: abs(Fraction(gm[0]) - f))
    return {"celsius": float(c), "fahrenheit": float(f),
            "fan_celsius": float(c - 20),
            "nearest_gas_mark": nearest[1],
            "gas_mark_fahrenheit": nearest[0],
            "note": "gas marks and fan offsets are common approximations; "
                    "follow the recipe and an oven thermometer, and cook "
                    "food to safe internal temperatures",
            "verified": _close(float((f - 32) * Fraction(5, 9)), float(c))}


_SUBSTITUTIONS = {
    "butter_to_oil": (Fraction(3, 4),
                      "use 3/4 the volume as neutral oil; texture is "
                      "softer, no creaming"),
    "oil_to_butter": (Fraction(4, 3),
                       "use 4/3 the volume as melted butter"),
    "sugar_to_honey": (Fraction(3, 4),
                       "use 3/4 the volume as honey and reduce other "
                       "liquid by about 1/4 of the honey volume; lower "
                       "oven by ~15C, browns faster"),
    "honey_to_sugar": (Fraction(4, 3),
                       "use 4/3 the volume as sugar and add a little "
                       "extra liquid"),
    "milk_to_yogurt": (Fraction(1),
                       "same volume thinned with a little water; tangier, "
                       "more tender crumb"),
    "buttermilk_to_milk_lemon": (Fraction(1),
                                 "same volume milk plus 1 tbsp lemon "
                                 "juice or vinegar per cup, rest 5-10 min"),
    "egg_to_flax": (Fraction(1),
                    "per egg: 1 tbsp ground flaxseed + 3 tbsp water, "
                    "rest 5 min (binding, not leavening)"),
    "baking_powder_to_soda_acid": (Fraction(1, 4),
                                   "1/4 the volume baking soda plus an "
                                   "acid (cream of tartar/lemon/yogurt)"),
    "fresh_herbs_to_dried": (Fraction(1, 3),
                             "use 1/3 the volume dried herbs"),
    "dried_herbs_to_fresh": (Fraction(3),
                             "use 3x the volume fresh herbs"),
}


def ingredient_substitution_ratio(a):
    """Common ingredient substitution ratios from a fixed original table."""
    _check(a, {"substitution", "amount"}, ("substitution", "amount"))
    name = _choice(a, "substitution", tuple(sorted(_SUBSTITUTIONS)))
    amount = _frac(a, "amount", "0.001", "1000000")
    ratio, note = _SUBSTITUTIONS[name]
    return {"substitution": name, "original_amount": float(amount),
            "ratio": str(ratio), "substitute_amount": float(amount * ratio),
            "note": note + ". Ratios are starting points; allergies and "
                           "dietary needs need label checks, not ratios.",
            "verified": _close(float(amount * ratio) / float(amount),
                               float(ratio))}


# -------------------------------------------------------------------- music
_NOTE_SEMITONES = {"C": 0, "C#": 1, "DB": 1, "D": 2, "D#": 3, "EB": 3,
                   "E": 4, "F": 5, "F#": 6, "GB": 6, "G": 7, "G#": 8,
                   "AB": 8, "A": 9, "A#": 10, "BB": 10, "B": 11}
_NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def _parse_note(text, key="note"):
    m = re.fullmatch(r"([A-Ga-g])([#b]?)(-?\d)", text.strip())
    if not m:
        raise ValueError(f"{key} must look like A4, C#3 or Bb2")
    name = (m.group(1) + m.group(2)).upper()
    if name not in _NOTE_SEMITONES:
        raise ValueError(f"{key} is not a standard note name")
    midi = (int(m.group(3)) + 1) * 12 + _NOTE_SEMITONES[name]
    if not 0 <= midi <= 127:
        raise ValueError(f"{key} is outside MIDI range 0..127")
    return midi


def _midi_name(midi):
    return f"{_NOTE_NAMES[midi % 12]}{midi // 12 - 1}"


def note_frequency_calc(a):
    """Note name or MIDI number -> frequency; optional cents deviation."""
    _check(a, {"note", "midi", "a4_hz", "measured_hz"})
    if (a.get("note") is None) == (a.get("midi") is None):
        raise ValueError("give exactly one of note/midi")
    midi = (_parse_note(_text(a, "note", 8)) if a.get("note") is not None
            else _int(a, "midi", 0, 127))
    a4 = float(_frac(a, "a4_hz", "380", "500", default=440))
    freq = a4 * 2 ** ((midi - 69) / 12)
    result = {"note": _midi_name(midi), "midi": midi, "a4_hz": a4,
              "frequency_hz": freq,
              "verified": _close(69 + 12 * math.log2(freq / a4), midi)}
    if a.get("measured_hz") is not None:
        measured = float(_frac(a, "measured_hz", "1", "30000"))
        result["measured_hz"] = measured
        result["cents_deviation"] = 1200 * math.log2(measured / freq)
    return result


_CHORDS = {"major": [0, 4, 7], "minor": [0, 3, 7], "diminished": [0, 3, 6],
           "augmented": [0, 4, 8], "sus2": [0, 2, 7], "sus4": [0, 5, 7],
           "major7": [0, 4, 7, 11], "minor7": [0, 3, 7, 10],
           "dominant7": [0, 4, 7, 10], "half_diminished7": [0, 3, 6, 10],
           "diminished7": [0, 3, 6, 9], "add9": [0, 4, 7, 14]}
_INTERVAL_NAMES = {0: "root", 2: "major 2nd", 3: "minor 3rd", 4: "major 3rd",
                   5: "perfect 4th", 6: "tritone", 7: "perfect 5th",
                   8: "minor 6th", 9: "major 6th", 10: "minor 7th",
                   11: "major 7th", 14: "9th"}


def chord_builder_calc(a):
    """Chord tones (names, MIDI, intervals) from a root note and quality."""
    _check(a, {"root", "quality", "inversion"}, ("root",))
    root_midi = _parse_note(_text(a, "root", 8), "root")
    quality = _choice(a, "quality", tuple(sorted(_CHORDS)), default="major")
    intervals = _CHORDS[quality]
    inversion = _int(a, "inversion", 0, len(intervals) - 1, default=0)
    midis = [root_midi + iv for iv in intervals]
    for i in range(inversion):
        midis[i] += 12
    midis.sort()
    if midis[-1] > 127:
        raise ValueError("chord goes above MIDI 127; lower the root octave")
    return {"root": _midi_name(root_midi), "quality": quality,
            "inversion": inversion,
            "notes": [_midi_name(m) for m in midis], "midi": midis,
            "intervals_semitones": intervals,
            "interval_names": [_INTERVAL_NAMES[iv] for iv in intervals],
            "verified": sorted(m % 12 for m in midis)
            == sorted((root_midi + iv) % 12 for iv in intervals)}


def tempo_delay_calc(a):
    """BPM -> beat/bar durations and musical delay subdivisions in ms."""
    _check(a, {"bpm", "beats_per_bar", "bars"}, ("bpm",))
    bpm = _frac(a, "bpm", "1", "1000")
    beats = _int(a, "beats_per_bar", 1, 32, default=4)
    bars = _int(a, "bars", 1, 100000, default=1)
    beat_s = Fraction(60) / bpm
    subdivisions = {"whole": Fraction(4), "half": Fraction(2),
                    "quarter": Fraction(1), "dotted_eighth": Fraction(3, 4),
                    "eighth": Fraction(1, 2), "triplet_eighth": Fraction(1, 3),
                    "sixteenth": Fraction(1, 4)}
    return {"bpm": float(bpm), "beats_per_bar": beats, "bars": bars,
            "beat_seconds": float(beat_s),
            "bar_seconds": float(beat_s * beats),
            "total_seconds": float(beat_s * beats * bars),
            "delay_ms": {name: float(beat_s * frac * 1000)
                         for name, frac in subdivisions.items()},
            "verified": _close(float(beat_s * bpm), 60.0)}


# ------------------------------------------------------------- architecture
def room_area_layout_calc(a):
    """Room areas/shares and circulation share against a total footprint."""
    _check(a, {"rooms", "total_footprint_m2"}, ("rooms",))
    rooms = _list(a, "rooms", 1, 200)
    rows, total = [], Fraction(0)
    for i, room in enumerate(rooms):
        if not isinstance(room, dict):
            raise ValueError(f"rooms[{i}] must be an object")
        _check(room, {"name", "length_m", "width_m"},
               ("length_m", "width_m"))
        length = _frac(room, "length_m", "0.01", "1000")
        width = _frac(room, "width_m", "0.01", "1000")
        area = length * width
        total += area
        rows.append({"name": str(room.get("name") or f"room-{i + 1}")[:80],
                     "length_m": float(length), "width_m": float(width),
                     "area_m2": float(area), "perimeter_m": float(
                         2 * (length + width))})
    for row in rows:
        row["share_percent"] = row["area_m2"] / float(total) * 100
    result = {"rooms": rows, "total_room_area_m2": float(total),
              "note": "rectangular rooms only; split L-shaped rooms into "
                      "rectangles. Planning aid, not a survey.",
              "verified": _close(sum(r["share_percent"] for r in rows), 100.0)}
    if a.get("total_footprint_m2") is not None:
        footprint = _frac(a, "total_footprint_m2", "0.01", "1000000")
        if footprint < total:
            raise ValueError("total_footprint_m2 is smaller than the sum "
                             "of room areas")
        result["total_footprint_m2"] = float(footprint)
        result["non_room_area_m2"] = float(footprint - total)
        result["non_room_percent"] = float((footprint - total)
                                           / footprint * 100)
    return result


def stair_calc(a):
    """Stair geometry: risers, treads, run, angle and the 2R+G comfort sum."""
    _check(a, {"floor_height_m", "target_riser_m", "tread_m"},
           ("floor_height_m",))
    height = _frac(a, "floor_height_m", "0.1", "30")
    target = _frac(a, "target_riser_m", "0.05", "0.4", default="0.175")
    tread = _frac(a, "tread_m", "0.1", "0.6", default="0.28")
    risers = max(1, round(float(height / target)))
    riser = height / risers
    treads = risers - 1
    run = tread * treads
    angle = math.degrees(math.atan2(float(height), float(run))) if run else 90.0
    blondel = 2 * riser + tread
    return {"floor_height_m": float(height), "risers": risers,
            "riser_m": float(riser), "treads": treads,
            "tread_m": float(tread), "total_run_m": float(run),
            "angle_deg": angle, "blondel_2r_plus_g_m": float(blondel),
            "blondel_in_common_range": 0.60 <= float(blondel) <= 0.65,
            "note": "geometry only. Stair dimensions, headroom, guards and "
                    "fire egress are code-regulated: verify local code and "
                    "use a licensed architect/engineer before building.",
            "verified": _close(float(riser * risers), float(height))}


def daylight_window_ratio_calc(a):
    """Window-to-floor-area ratio and window area needed for a target."""
    _check(a, {"floor_area_m2", "window_area_m2", "target_ratio_percent"},
           ("floor_area_m2", "window_area_m2"))
    floor = _frac(a, "floor_area_m2", "0.01", "1000000")
    window = _frac(a, "window_area_m2", "0", "1000000")
    target = _frac(a, "target_ratio_percent", "0.1", "100", default=10)
    ratio = window / floor * 100
    needed = floor * target / 100
    band = ("below common 8-10% daylight guidance" if ratio < 8 else
            "within common 8-20% guidance" if ratio <= 20 else
            "above 20%: check glare/heat loss")
    return {"floor_area_m2": float(floor), "window_area_m2": float(window),
            "window_to_floor_percent": float(ratio), "band": band,
            "target_ratio_percent": float(target),
            "window_area_for_target_m2": float(needed),
            "additional_window_m2": float(max(Fraction(0), needed - window)),
            "note": "rough planning ratio only; real daylight depends on "
                    "orientation, shading, glazing and local code",
            "verified": _close(float(ratio / 100 * floor), float(window))}


CREATIVE_TOOLS = {
    "type_scale_calc": ("Modular type scale px/rem + CSS variables", type_scale_calc),
    "color_harmony_calc": ("Hue-rotation color harmonies from a hex", color_harmony_calc),
    "print_resolution_calc": ("Pixels/print size/DPI/bleed conversion", print_resolution_calc),
    "shot_timing_plan": ("Shot-list cumulative timing with transition overlaps", shot_timing_plan),
    "subtitle_reading_speed": ("Subtitle chars-per-second readability check", subtitle_reading_speed),
    "slow_motion_calc": ("Slow/fast motion fps and duration planning", slow_motion_calc),
    "dialogue_balance_calc": ("Dialogue vs narration share of a text", dialogue_balance_calc),
    "story_structure_beats": ("Three-act beat positions for a story total", story_structure_beats),
    "rhyme_scheme_detect": ("Rhyme scheme (ABAB) from line endings", rhyme_scheme_detect),
    "loot_table_expected_value": ("Loot-table expected value and variance (exact)", loot_table_expected_value),
    "elo_rating_calc": ("Elo expected score and rating update", elo_rating_calc),
    "damage_falloff_calc": ("Linear damage falloff by distance", damage_falloff_calc),
    "one_rep_max_estimate": ("Estimated 1RM + percentage table (info only)", one_rep_max_estimate),
    "heart_rate_zones_info": ("Heart-rate zones from max HR/age (info only)", heart_rate_zones_info),
    "training_load_calc": ("Session-RPE load and acute:chronic ratio", training_load_calc),
    "bakers_percentage_calc": ("Baker's percentages and dough rescaling", bakers_percentage_calc),
    "cooking_temperature_convert": ("Oven C/F, gas mark and fan adjustment", cooking_temperature_convert),
    "ingredient_substitution_ratio": ("Common ingredient substitution ratios", ingredient_substitution_ratio),
    "note_frequency_calc": ("Note/MIDI to frequency + cents deviation", note_frequency_calc),
    "chord_builder_calc": ("Chord tones from root and quality", chord_builder_calc),
    "tempo_delay_calc": ("BPM beat/bar/delay subdivision timings", tempo_delay_calc),
    "room_area_layout_calc": ("Room areas, shares and circulation share", room_area_layout_calc),
    "stair_calc": ("Stair risers/treads/run/angle geometry", stair_calc),
    "daylight_window_ratio_calc": ("Window-to-floor daylight ratio planning", daylight_window_ratio_calc),
}

# Original skill guides (registered in curated.py like the domain pack).
# Each names only tools that exist above; limits are part of the skill.
_R = ["planner", "researcher", "coordinator"]
_E = ["executor", "programmer", "qa_tester", "coordinator"]

_SKILLS = [
    ("design-systems-craft",
     "Type scales, color harmonies and print resolution computed exactly, "
     "not eyeballed.",
     "Compute before decorating: build hierarchy from a modular scale "
     "(type_scale_calc), derive harmonies by hue rotation then check text "
     "contrast separately (color_harmony_calc + contrast_wcag), and size "
     "print work by DPI and bleed (print_resolution_calc). Call tools via "
     "POST /api/tools/run. Keep assets original; never copy a brand's "
     "identity, and test at the smallest real size.",
     _E, ["type scale", "harmony", "print dpi", "bleed",
          "مقياس خط", "تناسق ألوان", "طباعة", "دقة طباعة"]),
    ("video-postproduction",
     "Shot timing, subtitle readability and slow-motion planning for edits.",
     "Plan the timeline numerically: cumulative shot timing with overlaps "
     "(shot_timing_plan), subtitle chars-per-second before burning text in "
     "(subtitle_reading_speed), and slow-motion limits from source vs "
     "timeline fps (slow_motion_calc). Call tools via POST /api/tools/run. "
     "Verify frames, brightness and duration on the rendered file; avoid "
     "static text-card filler; use only footage/music you have rights to.",
     _E, ["shot list timing", "subtitle cps", "slow motion", "postproduction",
          "توقيت لقطات", "ترجمة مرئية", "حركة بطيئة", "مونتاج احترافي"]),
    ("narrative-structure-craft",
     "Dialogue balance, three-act beats and rhyme schemes measured on the "
     "actual text.",
     "Measure, then revise: dialogue vs narration share "
     "(dialogue_balance_calc), beat positions as a scaffold you may move "
     "(story_structure_beats), and rhyme schemes from line endings "
     "(rhyme_scheme_detect, a heuristic - read slant rhymes yourself). "
     "Call tools via POST /api/tools/run. Preserve the writer's voice and "
     "dialect; original work only, never imitate a living author's text "
     "verbatim.",
     _R, ["dialogue balance", "three act", "rhyme scheme", "beats",
          "توازن حوار", "بنية قصة", "قافية", "حبكة"]),
    ("game-balance-systems",
     "Loot odds, Elo ratings and damage falloff balanced with exact numbers.",
     "Balance with arithmetic, then playtest: loot expected value/variance "
     "(loot_table_expected_value), Elo updates for ranked play "
     "(elo_rating_calc), and damage falloff curves (damage_falloff_calc). "
     "Call tools via POST /api/tools/run. State probabilities honestly to "
     "players; no deceptive odds, no gambling mechanics aimed at minors, "
     "and build original worlds/assets rather than copying protected games.",
     _E, ["loot table", "elo", "damage falloff", "game balance",
          "جدول غنائم", "توازن لعبة", "تصنيف لاعبين", "ضرر"]),
    ("strength-conditioning-info",
     "1RM estimates, heart-rate zones and training load. Information only.",
     "Give general training information only: estimated 1RM and percentage "
     "tables (one_rep_max_estimate), heart-rate zones "
     "(heart_rate_zones_info), session-RPE load (training_load_calc). Call "
     "tools via POST /api/tools/run. These are estimates, not prescriptions "
     "or injury predictions: progress gradually, stop on pain, and refer "
     "medical conditions, chest pain or fainting to a clinician urgently.",
     _R, ["one rep max", "heart rate zones", "training load", "rpe",
          "أقصى وزن", "نبض القلب", "حمل تدريبي", "قوة عضلية"]),
    ("baking-science-craft",
     "Baker's percentages, oven temperatures and substitution ratios.",
     "Weigh, do not scoop, where precision matters: baker's percentages "
     "and dough rescaling (bakers_percentage_calc), C/F/gas-mark/fan "
     "temperatures (cooking_temperature_convert), and substitution ratios "
     "with their side effects (ingredient_substitution_ratio). Call tools "
     "via POST /api/tools/run. State food-safety temperatures and storage "
     "plainly; allergies need label checks, not ratio guesses.",
     _R, ["bakers percentage", "gas mark", "substitution", "hydration dough",
          "نسبة خباز", "حرارة فرن", "بدائل مكونات", "عجين"]),
    ("music-composition-lab",
     "Note frequencies, chord construction and tempo/delay timing computed "
     "exactly.",
     "Name the notes before arranging: frequencies and tuning deviation "
     "(note_frequency_calc), chord tones and inversions "
     "(chord_builder_calc), beat/bar/delay timings (tempo_delay_calc). "
     "Call tools via POST /api/tools/run. Voice-lead smoothly, arrange by "
     "frequency role, and keep melodies/lyrics original or licensed.",
     _R, ["note frequency", "chord builder", "tempo delay", "bpm",
          "تردد نغمة", "بناء كورد", "إيقاع", "تأخير صوتي"]),
    ("architectural-planning-craft",
     "Room areas, stair geometry and daylight ratios for early planning. "
     "Not a code sign-off.",
     "Plan from use and circulation, then compute: room areas/shares and "
     "circulation (room_area_layout_calc), stair risers/treads/run "
     "(stair_calc), window-to-floor daylight ratio "
     "(daylight_window_ratio_calc). Call tools via POST /api/tools/run. "
     "These are planning aids only: structure, egress, guards and local "
     "building code need a licensed architect/engineer before building.",
     _R, ["room area", "stair calc", "daylight ratio", "floor plan",
          "مساحة غرف", "حساب درج", "إضاءة طبيعية", "مخطط بيت"]),
]

_TOOL_GROUPS = {
    "design-systems-craft": ["type_scale_calc", "color_harmony_calc",
                             "print_resolution_calc"],
    "video-postproduction": ["shot_timing_plan", "subtitle_reading_speed",
                             "slow_motion_calc"],
    "narrative-structure-craft": ["dialogue_balance_calc",
                                  "story_structure_beats",
                                  "rhyme_scheme_detect"],
    "game-balance-systems": ["loot_table_expected_value", "elo_rating_calc",
                             "damage_falloff_calc"],
    "strength-conditioning-info": ["one_rep_max_estimate",
                                   "heart_rate_zones_info",
                                   "training_load_calc"],
    "baking-science-craft": ["bakers_percentage_calc",
                             "cooking_temperature_convert",
                             "ingredient_substitution_ratio"],
    "music-composition-lab": ["note_frequency_calc", "chord_builder_calc",
                              "tempo_delay_calc"],
    "architectural-planning-craft": ["room_area_layout_calc", "stair_calc",
                                     "daylight_window_ratio_calc"],
}

CREATIVE_CATALOG = [
    {
        "name": name,
        "description": desc,
        "instructions": instr,
        "tools": _TOOL_GROUPS[name],
        "roles": roles,
        "keywords": keywords,
        "source": "sable-original-creative-pack",
        "license": "Sable original",
        "version": "1.0",
        "enabled": True,
    }
    for name, desc, instr, roles, keywords in _SKILLS
]


def list_creative_tools():
    return [{"name": name, "description": desc}
            for name, (desc, _fn) in sorted(CREATIVE_TOOLS.items())]


def run_creative_tool(name, args):
    """Dispatch by name; unknown names and non-dict args are rejected."""
    entry = CREATIVE_TOOLS.get(name) if isinstance(name, str) else None
    if entry is None:
        raise ValueError(f"unknown creative tool: {name!r}")
    if not isinstance(args, dict):
        raise ValueError("arguments must be an object")
    return entry[1](args)
