"""Video path: honest storyboard (free image frames), not fake AI video.

No genuinely keyless AI-video route is claimed. A storyboard request
generates 3-5 frames through the same isolated image path (free
Pollinations by default, or the owner's configured provider), stores
them under the owner's images/ + a manifest in workspace/storyboards/,
and returns frame URLs a player can crossfade (slideshow). Modes,
expert barrier and isolation are inherited from images.generate.
"""
import json
import os
import time
from pathlib import Path

from . import images as img
from .free_models import VIDEO_NOTE
from .security import redact

MAX_FRAMES = 5


def storyboard(owner, config, payload: dict, token_record=None) -> dict:
    prompt = str(payload.get("prompt") or "").strip()[:2000]
    if not prompt:
        raise img.ImageError("prompt مطلوب")
    try:
        frames = max(2, min(MAX_FRAMES, int(payload.get("frames") or 3)))
    except (TypeError, ValueError):
        raise img.ImageError("frames must be a number")
    model = str(payload.get("model") or "nexus-free-image")
    scenes = [f"{prompt} — scene {i + 1} of {frames}, cinematic frame"
              for i in range(frames)]
    made = []
    for scene in scenes:
        result = img.generate(
            owner, config,
            {"prompt": scene, "n": 1, "model": model,
             "size": payload.get("size") or "1024x1024",
             "confirmation_id": payload.get("confirmation_id")},
            token_record=token_record, source="video-storyboard")
        if result.get("nexus", {}).get("confirmation_required"):
            return {"object": "video.storyboard", "data": [],
                    "nexus": {**result["nexus"], "note": VIDEO_NOTE}}
        made.extend(result["nexus"]["images"])
    folder = Path(owner.dir) / "workspace" / "storyboards"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(folder, 0o700)
    except OSError:
        pass
    manifest = {"created": int(time.time()), "prompt": redact(prompt)[:300],
                "frames": made, "kind": "storyboard-slideshow",
                "note": VIDEO_NOTE}
    name = f"storyboard-{int(time.time())}.json"
    path = folder / name
    path.write_text(json.dumps(manifest, ensure_ascii=False),
                    encoding="utf-8")
    os.chmod(path, 0o600)
    if hasattr(owner, "audit"):
        owner.audit("video_storyboard", {"frames": len(made),
                                         "model": model})
    return {"object": "video.storyboard",
            "data": [{"url": f["url"]} for f in made],
            "nexus": {"frames": made, "manifest": f"storyboards/{name}",
                      "kind": "storyboard-slideshow", "note": VIDEO_NOTE}}
