"""Comment-heat finder.

Reads a video's top comments (by likes) and mines them for the moments viewers
shout out - "the part at 2:07:00 is INSANE", "12:34", "this at 1:02:10".
Those human-picked hotspots are exactly where a clip will land hardest, so we
surface them as boost windows for scoring AND feed them to the AI picker.

This is best-effort: it must NEVER block the pipeline. Any failure (no comments,
a live stream, a private video, a JS-solver hiccup) returns an empty result and
the caller continues with pure heuristics.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass, field

from .. import config
from . import download as dl


@dataclass
class Hotspot:
    """A moment viewers called out, widened to a clip-friendly 45 s window.

    `weight` is 0..1 (1 = the most-loved hotspot in this video) so it can be
    added to a candidate's composite score and actually dominate selection.
    """
    start: float
    end: float
    moment: float            # the exact second the comment points at
    likes: int              # summed likes of the mentions in this window
    sample_text: str = ""   # one representative comment, for the UI/AI
    weight: float = 0.0

    def as_dict(self) -> dict:
        return {"start": self.start, "end": self.end, "moment": self.moment,
                "likes": self.likes, "weight": round(self.weight, 3),
                "sample_text": self.sample_text}


@dataclass
class CommentHeat:
    hotspots: list[Hotspot] = field(default_factory=list)
    mentions: int = 0          # total timestamp mentions found
    comment_count: int = 0     # how many top comments were read
    ok: bool = False

    def boost(self, start: float, end: float) -> float:
        """The weight of the strongest hotspot overlapping [start, end], else 0.

        A candidate that covers a viewer-loved moment inherits that moment's
        weight, so the most-shouted-out clip wins the cap.
        """
        best = 0.0
        for h in self.hotspots:
            overlap = not (h.end <= start or h.start >= end)
            if overlap and h.weight > best:
                best = h.weight
        return best


# H:MM:SS or MM:SS, optionally with s/seconds/minutes after. We reject bare
# numbers and anything that is clearly not a spot-in-video (e.g. "3:2 a.m.").
_TC = re.compile(r"(?<![\d:])(\d{1,3}):([0-5]\d)(?::([0-5]\d))?(?![\d:])")


def _parse_mentions(text: str, duration: float) -> list[tuple[int, str]]:
    """Return [(seconds, raw_match)] for plausible timecodes."""
    out = []
    for m in _TC.finditer(text or ""):
        h, mi = int(m.group(1)), int(m.group(2))
        s = int(m.group(3) or 0)
        t = h * 3600 + mi * 60 + s
        if h == 0 and mi == 0:
            continue
        # Plausible spot within the video (with a little slack for the tail).
        if 5 < t <= duration + 30:
            out.append((t, m.group(0)))
    return out


def _comment_cache_path(url: str):
    m = re.search(r"(?:v=|youtu\.be/|shorts/|embed/|live/|broadcasts/)([A-Za-z0-9_-]{6,})", url)
    vid = m.group(1) if m else "video"
    p = config.CACHE_DIR / vid / "top_comments.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _dump_comments(url: str) -> dict | None:
    """Run yt-dlp for metadata + top comments. Returns the info dict or None.

    Cached to disk per video (text + like_count only, ~a hundred KB): a
    re-run of the same video reuses the cache instead of hammering YouTube
    again, and the pipeline's download pass already proved the video is
    fetchable.
    """
    url = dl._validate_url(url)
    live = dl._is_live(url)
    if live:
        url = dl._normalize_live(url)

    cache = _comment_cache_path(url)
    if cache.exists():
        try:
            return json.loads(cache.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass

    cmd = [*dl._yt_dlp(), "--no-playlist", "--skip-download",
           "--dump-single-json", "--write-comments",
           "--extractor-args", "youtube:comment_sort=top,max_comments=2000",
           "--playlist-items", "0", url]
    node = dl._js_runtime()
    if node:
        cmd += ["--js-runtimes", f"node:{node}"]
    cookie = config.DATA / "youtube" / "cookies.txt"
    if cookie.exists():
        cmd += ["--cookies", str(cookie)]

    try:
        # Raw bytes + tolerant decode: comment text is arbitrary UTF-8 (emoji,
        # quote marks) and Windows consoles otherwise mangle it (cp1252).
        proc = subprocess.run(cmd, capture_output=True, timeout=240)
    except (subprocess.SubprocessError, OSError):
        return None
    if proc.returncode != 0:
        return None
    stdout = (proc.stdout or b"").decode("utf-8", "replace")
    if not stdout.strip():
        return None
    try:
        info = json.loads(stdout)
    except json.JSONDecodeError:
        return None
    # Cache the slim form (text + likes only) so a re-run of this video and
    # a 429-ban later both still get comment heat.
    try:
        slim = {"id": info.get("id"), "comments": [
            {"text": c.get("text") or "", "like_count": c.get("like_count") or 0}
            for c in (info.get("comments") or [])]}
        cache.write_text(json.dumps(slim), encoding="utf-8")
    except OSError:
        pass
    return info


def build_heat(url: str, duration: float,
               max_hotspots: int = 8) -> CommentHeat:
    """Mine the video's top comments into a CommentHeat. Never raises.

    `duration` bounds which timecodes are plausible and is required so a stray
    "3:2" in a comment isn't treated as a real spot.
    """
    heat = CommentHeat()
    if duration <= 0:
        return heat
    try:
        info = _dump_comments(url)
        if not info:
            return heat
        comments = info.get("comments") or []
        heat.comment_count = len(comments)
        if not comments:
            return heat

        # (moment_seconds, likes, text). Only top comments carry likes; a
        # mention's weight scales with its parent comment's like count.
        mentions: list[tuple[int, int, str]] = []
        for c in comments:
            likes = int(c.get("like_count") or 0)
            text = c.get("text") or ""
            for t, raw in _parse_mentions(text, duration):
                mentions.append((t, likes, raw))

        heat.mentions = len(mentions)
        if not mentions:
            return heat

        # Cluster mentions into hotspot windows: sort by time, merge any whose
        # moments fall within 40 s of the running cluster's centre. Each merged
        # cluster's weight = summed likes (a moment viewers all point at).
        mentions.sort(key=lambda m: m[0])
        clusters: list[list[tuple[int, int, str]]] = [[mentions[0]]]
        for m in mentions[1:]:
            if m[0] - clusters[-1][0][0] <= 40:
                clusters[-1].append(m)
            else:
                clusters.append([m])

        raw_hot = []
        for cl in clusters:
            moment = int(sum(t for t, _, _ in cl) / len(cl))
            likes = sum(l for _, l, _ in cl)
            sample = next((t for _, _, t in cl if t), "")
            # Widen to a clip-friendly window: start a little before, run 45 s.
            start = max(0.0, moment - 15)
            end = min(duration, start + 45)
            raw_hot.append((start, end, moment, likes, sample))

        # Rank by likes, keep the top N, normalise weight to 0..1.
        raw_hot.sort(key=lambda h: -h[3])
        raw_hot = raw_hot[:max_hotspots]
        top = raw_hot[0][3] or 1
        hotspots = [
            Hotspot(start=h[0], end=h[1], moment=h[2], likes=h[3],
                    sample_text=h[4][:160], weight=0.35 + 0.65 * (h[3] / top))
            for h in raw_hot
        ]
        heat.hotspots = hotspots
        heat.ok = True
        return heat
    except Exception:
        # Best-effort: any error means "no comment signal", not a pipeline fail.
        return CommentHeat()


def describe(heat: CommentHeat, limit: int = 8) -> str:
    """A compact human/AI-readable summary of the hotspots (empty when none)."""
    if not heat.hotspots:
        return ""
    lines = []
    for h in heat.hotspots[:limit]:
        mm, ss = divmod(int(h.moment), 60)
        hh, mm = divmod(mm, 60)
        ts = f"{hh}:{mm:02d}:{ss:02d}" if hh else f"{mm}:{ss:02d}"
        lines.append(f"{ts} ({h.likes} likes) - \"{h.sample_text}\"")
    return "\n".join(lines)
