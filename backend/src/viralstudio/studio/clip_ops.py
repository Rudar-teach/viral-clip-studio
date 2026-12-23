"""Per-clip studio operations. All act on a saved batch - none re-run the
pipeline. Requires the batch to have been rendered by a run that recorded
`words.json` + the master (in the download cache) for re-render; packaging
(reroll/edit) works without either.
"""
from __future__ import annotations

import json
from pathlib import Path

from .. import config
from ..pipeline import queue as batchq, captions, render
from ..pipeline.transcribe import Word


# ------------------------------------------------------------------ helpers

def _media_dir(batch: dict) -> Path:
    """Where this batch's media + words.json live (namespaced, or legacy flat)."""
    explicit = batch.get("media_dir")
    if explicit and Path(explicit).exists():
        return Path(explicit)
    cand = config.OUT_DIR / batch.get("batch_id", "")
    if cand.exists() and any(cand.iterdir()):
        return cand
    return config.OUT_DIR  # legacy flat layout


def _load_words(batch: dict, media_dir: Path) -> list[Word]:
    p = media_dir / "words.json"
    if not p.exists():
        return []
    raw = json.loads(p.read_text(encoding="utf-8"))
    return [Word(**w) for w in raw]


def _master_for(batch: dict) -> str | None:
    """The cached source video, if still on disk."""
    vid = batch.get("video_id")
    if not vid:
        return None
    cache = config.CACHE_DIR / vid
    for name in ("master.mp4", "master.m4a", "master.webm", "master.mkv"):
        p = cache / name
        if p.exists():
            return str(p)
    m = next((f for f in cache.glob("master.*") if f.is_file()), None) if cache.exists() else None
    return str(m) if m else None


# ------------------------------------------------------------------ reroll

_STYLES = {
    "question": "Rewrite the title as a sharp, curiosity-pulling question a cold "
                "viewer would tap. <= 60 chars.",
    "number": "Rewrite the title using a specific number or count to add concreteness "
              "(e.g. '3 reasons', '7 seconds'). <= 60 chars.",
    "bold": "Rewrite the title as a bold, declarative claim that stakes out a strong "
            "opinion. <= 60 chars, at most one all-caps word.",
    "default": "Rewrite the title as a front-loaded, concrete, no-clickbait-vagueness "
               "headline. <= 60 chars.",
}


def reroll(batch: dict, clip_id: str, style: str = "default") -> dict:
    """Generate a fresh title/description/hashtags for one clip in a new
    packaging style. Falls back to a deterministic variation when no LLM
    key is set, so the button always does *something* useful."""
    clip = next((c for c in batch.get("clips", []) if c.get("id") == clip_id), None)
    if clip is None:
        raise KeyError(clip_id)
    style = style if style in _STYLES else "default"
    out = _llm_reroll(batch, clip, style)
    if out is None:
        out = _deterministic_reroll(clip, style)
    clip.update(out)
    batchq._save(batch)
    return out


def _llm_reroll(batch: dict, clip: dict, style: str) -> dict | None:
    import os
    api_key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not api_key or os.environ.get("LLM_PROVIDER", "anthropic") != "anthropic":
        return None
    try:
        import anthropic
    except ImportError:
        return None
    client = anthropic.Anthropic(api_key=api_key)
    prompt = f"""You repackaging one vertical short.
Style: {_STYLES[style]}
Current title: "{clip.get('title','')}"
What the clip is about: {(clip.get('description') or clip.get('text') or '')[:300]}
Source video: {batch.get('source_title','')}

Return ONLY JSON:
{{"title": "...", "description": "<=300 chars, hook first line, no hashtags>",
  "hashtags": ["5-8 niche tags, no # prefix, no generic spam"]}}"""
    try:
        resp = client.messages.create(
            model=os.environ.get("LLM_MODEL", "claude-sonnet-4-5"),
            max_tokens=400, temperature=0.5,
            messages=[{"role": "user", "content": prompt}],
        )
        raw = "".join(b.text for b in resp.content if b.type == "text")
        import re
        m = re.search(r"\{.*\}", raw, re.S)
        if not m:
            return None
        data = json.loads(m.group(0))
        return {
            "title": str(data.get("title", clip.get("title", "")))[:90],
            "description": str(data.get("description", clip.get("description", "")))[:500],
            "hashtags": [str(h).lstrip("#") for h in data.get("hashtags", [])][:10] or clip.get("hashtags", []),
        }
    except Exception:
        return None


def _deterministic_reroll(clip: dict, style: str) -> dict:
    """No-LLM fallback: a lightweight transform so reroll is never dead."""
    base = (clip.get("title") or clip.get("hook") or "This moment").strip()
    if style == "question" and not base.endswith("?"):
        title = ("Why " + base.lower()).capitalize()[:90]
    elif style == "number":
        m = len(base.split())
        title = (f"{m} things about: {base[:40]}").capitalize()[:90]
    elif style == "bold":
        title = base[:90]
    else:
        title = base[:90]
    return {"title": title,
            "description": clip.get("description", ""),
            "hashtags": clip.get("hashtags", [])}


# ------------------------------------------------------------------ edit

def edit_clip(batch: dict, clip_id: str,
              title: str | None = None,
              description: str | None = None,
              hashtags: list[str] | None = None,
              start: float | None = None,
              end: float | None = None) -> dict:
    """Patch a clip's packaging and/or trim. A start/end change re-renders
    just that clip (same ffmpeg path as the full run, one clip)."""
    clip = next((c for c in batch.get("clips", []) if c.get("id") == clip_id), None)
    if clip is None:
        raise KeyError(clip_id)
    if title is not None:
        clip["title"] = title[:90]
    if description is not None:
        clip["description"] = description[:500]
    if hashtags is not None:
        clip["hashtags"] = [h.lstrip("#") for h in hashtags][:10]

    trimmed = (start is not None or end is not None)
    if trimmed:
        clip["start"] = clip.get("start") if start is None else float(start)
        clip["end"] = clip.get("end") if end is None else float(end)
        _rerender_one(batch, clip)

    batchq._save(batch)
    return clip


def _rerender_one(batch: dict, clip: dict) -> None:
    """Re-encode a single clip after a trim. Needs words.json + a cached
    master; otherwise the trim is recorded but not re-encoded."""
    media_dir = _media_dir(batch)
    words = _load_words(batch, media_dir)
    master = _master_for(batch)
    if not words or not master:
        clip["trim_applied"] = False
        return
    start, end = clip["start"], clip["end"]
    srt = media_dir / "subs" / f"{clip['id']}.srt"
    srt.parent.mkdir(parents=True, exist_ok=True)
    window = [w for w in words if w.end > start and w.start < end]
    captions.build_srt(window, start, end, srt,
                       language=clip.get("language", "en"),
                       out_w=config.OUT_W, out_h=config.OUT_H)
    out_mp4 = media_dir / f"{clip['id']}.mp4"
    out_thumb = media_dir / f"{clip['id']}.webp"
    render.render_clip(master, {"start": start, "end": end,
                                 "crop_risk": clip.get("crop_risk", "low")},
                       srt, out_mp4, layout=config.CROP_MODE, thumb_path=out_thumb)
    clip["file"] = str(out_mp4)
    clip["thumb"] = str(out_thumb)
    clip["trim_applied"] = True
