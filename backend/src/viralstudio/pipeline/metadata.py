"""Generate viral metadata (title / description / hashtags) per clip,
lint it against the vendored title.py rules, and write the Instagram bundle.

If the LLM is unreachable (offline scheduled run), we fall back to a
deterministic title built from the clip's hook line, still linted.
"""
from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path

from .. import config
from ..vendor import title as title_lint
from . import hashtags as hashtags_mod


def _slug(text: str, n: int = 40) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:n] or "clip"


# ------------------------------------------------------------------- LLM

def llm_metadata(clip: dict, source_title: str, language: str) -> dict | None:
    """Ask Claude for title + description + hashtags. Returns None on failure."""
    api_key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not api_key or os.environ.get("LLM_PROVIDER", "anthropic") != "anthropic":
        return None
    try:
        import anthropic
    except ImportError:
        return None
    client = anthropic.Anthropic(api_key=api_key)
    prompt = f"""Write the packaging for one vertical short (YouTube Shorts + IG Reel).

Source video: "{source_title}"
Clip language: {language}
Clip's rewritten cold-audience hook: "{clip.get('hook', clip.get('text', ''))[:160]}"
What the clip covers: {clip.get('text', '')[:240]}

Return ONLY JSON:
{{
  "title": "<=60 chars, front-loaded, no clickbait vagueness, at most one all-caps word",
  "description": "<=300 chars, first line is a strong hook, no hashtags",
  "hashtags": ["5-8 niche-specific hashtags, no generic spam like #viral"]
}}"""
    try:
        resp = client.messages.create(
            model=os.environ.get("LLM_MODEL", "claude-sonnet-4-5"),
            max_tokens=400, temperature=0.4,
            messages=[{"role": "user", "content": prompt}],
        )
        raw = "".join(b.text for b in resp.content if b.type == "text")
        m = re.search(r"\{.*\}", raw, re.S)
        if not m:
            return None
        data = json.loads(m.group(0))
        data["title"] = str(data.get("title", ""))[:90]
        data["description"] = str(data.get("description", ""))[:500]
        data["hashtags"] = [str(h).lstrip("#") for h in data.get("hashtags", [])][:10]
        return data
    except Exception:
        return None


def fallback_metadata(clip: dict, language: str) -> dict:
    """Offline path: build a linted title from the hook line."""
    hook = clip.get("hook") or clip.get("text") or "This moment"
    first_line = hook.split(".")[0].strip()[:60]
    return {
        "title": first_line[:90] or "From the video",
        "description": f"From: {first_line[:80]}",
        "hashtags": ["shorts", "clip", "fyp"],
    }


def retag_batch(batch: dict, out_dir: Path, geo: str = "US") -> int:
    """Recompute the trending-aware hashtags for every clip in a queue batch
    and rewrite the on-disk hashtag artifacts. Does NOT re-encode video.

    Updates: each clip's `hashtags`, its `out/ig_bundle/<slug>/hashtags.txt`,
    the queue file (in place), the IG README, and the bundle zip. Returns the
    number of clips retagged.
    """
    from . import queue
    source_title = batch.get("source_title", "")
    n = 0
    for c in batch.get("clips", []):
        text = f"{source_title} {c.get('hook', '')} {c.get('text', '')}"
        base = c.get("hashtags") or ["shorts", "clip", "fyp"]
        c["hashtags"] = hashtags_mod.merge_hashtags(base, text, geo=geo)
        slug = c.get("slug") or _slug(c.get("title", ""))
        ig_dir = out_dir / "ig_bundle" / slug
        ig_dir.mkdir(parents=True, exist_ok=True)
        (ig_dir / "hashtags.txt").write_text(
            hashtags_mod.to_hashtag_line(c["hashtags"]), encoding="utf-8")
        n += 1
    # Rewrite the shared artifacts so the bundle + queue stay consistent.
    write_ig_readme(out_dir, batch.get("clips", []))
    bundle_zip(out_dir / "ig_bundle", out_dir)
    queue._save(batch)   # persists in place via batch["date"]
    return n


# ------------------------------------------------------------------- driver

def make_metadata(clip: dict, source_title: str, language: str,
                  out_dir: Path) -> dict:
    """Return the final metadata dict {title, description, hashtags, lint},
    and write an IG-ready caption + hashtags file for this clip."""
    meta = llm_metadata(clip, source_title, language) or fallback_metadata(clip, language)
    meta["lint"] = title_lint.check(meta["title"])
    # If lint score is low and the title is LLM-made, try the fallback title instead.
    if meta["lint"]["score"] < 45 and "fallback" not in meta:
        fb = fallback_metadata(clip, language)
        if title_lint.check(fb["title"])["score"] > meta["lint"]["score"]:
            meta = {**fb, "lint": title_lint.check(fb["title"])}
            meta["source"] = "fallback"
    meta.setdefault("source", "llm" if os.environ.get("ANTHROPIC_API_KEY") else "fallback")

    # Merge in the viral tag mix: the LLM/fallback tags stay first (most
    # on-topic), then niche pool + live trending + broad reach tags. This is
    # what makes every clip's hashtags actually trending-aware.
    text = f"{source_title} {clip.get('hook', '')} {clip.get('text', '')}"
    meta["hashtags"] = hashtags_mod.merge_hashtags(meta.get("hashtags", []), text)

    slug = _slug(meta["title"])
    ig_dir = out_dir / "ig_bundle" / slug
    ig_dir.mkdir(parents=True, exist_ok=True)
    (ig_dir / "caption.txt").write_text(meta["description"] + "\n", encoding="utf-8")
    (ig_dir / "hashtags.txt").write_text(
        " ".join(f"#{h}" for h in meta["hashtags"]), encoding="utf-8")
    meta["slug"] = slug
    return meta


def write_ig_readme(out_dir: Path, clips: list[dict]) -> Path:
    """One IG_README.md listing every clip with its copy + suggested audio."""
    ig_root = out_dir / "ig_bundle"
    lines = [
        "# Instagram Reel bundle",
        "",
        f"{len(clips)} clips, native 9:16 1080x1920 - no re-encode needed.",
        "For each: upload out/<slug>.mp4 to the IG app, paste the caption +",
        "hashtags from out/ig_bundle/<slug>/, set the cover to <slug>.png.",
        "",
    ]
    for c in clips:
        slug = c.get("slug", _slug(c.get("title", "")))
        lines += [
            f"## {slug}",
            f"- video:  out/{slug}.mp4",
            f"- cover:  out/{slug}.png",
            f"- caption: {c.get('description', '')[:120]}",
            f"- hashtags: {' '.join('#' + h for h in c.get('hashtags', []))}",
            "",
        ]
    p = ig_root / "IG_README.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(lines), encoding="utf-8")
    return p


def bundle_zip(ig_root: Path, out_mp4_dir: Path) -> Path:
    """Zip the IG bundle + the clip files into one handoff archive."""
    import zipfile
    base = ig_root.parent
    zpath = base / "ig_bundle.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for f in ig_root.rglob("*"):
            if f.is_file():
                z.write(f, f.relative_to(base))
        for f in out_mp4_dir.glob("*.mp4"):
            z.write(f, f.name)
    return zpath
