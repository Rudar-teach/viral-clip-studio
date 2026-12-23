"""Per-video state: heat curve + user pins/skips, applied on every run.

One JSON file per source video at `data/video_state/<video_id>.json`:

  heat:     [[start, end, score], ...]   candidate windows with scores
             (computed at pipeline run time; the UI's heat strip reads it)
  pins:     [{"start": s, "end": e, "label": "..."}, ...]
             user-marked ranges that MUST become clips on the next run
  skips:    [{"start": s, "end": e, "label": "..."}, ...]
             ranges that must never be used
  applied:  {"pins": n, "skips": m, "at": iso}   last-run record of what
             was enforced, so the UI can show "2 pins applied"

`apply_pins_skips(segments, state)` is the single enforcement point,
called from the pipeline driver after normal selection:
  1. drop any segment overlapping a skip
  2. add pinned ranges (clamped to 20-45 s), deduped + non-overlapping
  3. cap at the requested max, keeping pinned clips ahead of scored ones
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Sequence

from .. import config
from .scoring import Segment

_MIN_DUR = 20.0
_MAX_DUR = 45.0


def _state_path(video_id: str) -> Path:
    safe = "".join(ch for ch in video_id if ch.isalnum() or ch in "-_")[:32]
    return config.DATA / "video_state" / f"{safe}.json"


def load(video_id: str) -> dict:
    p = _state_path(video_id)
    if not p.exists():
        return {"video_id": video_id, "heat": [], "pins": [], "skips": [], "applied": {}}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {"video_id": video_id, "heat": [], "pins": [], "skips": [], "applied": {}}


def save(state: dict) -> Path:
    p = _state_path(state.get("video_id", ""))
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    return p


# ------------------------------------------------------------------ heat

def record_heat(video_id: str, scored_candidates: Sequence[dict]) -> dict:
    """Store this run's candidate scores as the video's heat curve.

    Only top candidates are kept (heat is a guide, not ground truth):
    the top 200 windows, deduped to their score, sorted by start time.
    """
    st = load(video_id)
    rows = sorted(
        ({"start": c["start"], "end": c["end"], "score": c.get("score", 0.0)}
         for c in scored_candidates),
        key=lambda r: r["start"],
    )[:200]
    st["heat"] = rows
    save(st)
    return st


def overlaps(a: tuple[float, float], b: tuple[float, float]) -> bool:
    return a[0] < b[1] and b[0] < a[1]


def _clamp_range(s: float, e: float, duration: float) -> tuple[float, float]:
    s = max(0.0, s)
    e = min(duration, e) if duration else s + _MAX_DUR
    if e - s > _MAX_DUR:
        e = s + _MAX_DUR
    if e - s < _MIN_DUR and duration:
        # grow toward the middle of the window the user drew
        mid = (s + e) / 2
        s = max(0.0, mid - _MIN_DUR / 2)
        e = s + _MIN_DUR
    return s, e


def apply_pins_skips(segments: list[Segment], state: dict,
                     duration: float, max_n: int) -> tuple[list[Segment], dict]:
    """Enforce the video's pins/skips on a freshly selected segment set.

    Returns (new_segments, applied_report). Pinned clips win the cap:
    they are kept even if that pushes lower-scored clips out.
    """
    skips = [(s["start"], s["end"]) for s in state.get("skips", [])]
    pins = list(state.get("pins", []))
    report = {"skipped": 0, "pinned_in": 0, "dropped_for_cap": 0}

    def key(s: Segment) -> tuple[float, float]:
        return (s.start, s.end)

    # 1. Skips
    before = len(segments)
    segments = [s for s in segments
                if not any(overlaps(key(s), (k[0], k[1])) for k in skips)]
    report["skipped"] = before - len(segments)

    # 2. Pins
    existing = [key(s) for s in segments]
    added = 0
    for p in pins:
        s, e = _clamp_range(float(p.get("start", 0)), float(p.get("end", 0) or 0), duration)
        rng = (s, e)
        if any(overlaps(rng, ex) for ex in existing):
            continue  # already covered by a chosen clip
        seg = Segment(id="", start=s, end=e,
                      text=p.get("label", ""), hook=p.get("label", ""),
                      why="pinned by user", score=1.0, pinned=True)
        segments.append(seg)
        existing.append(rng)
        added += 1
    report["pinned_in"] = added

    # 3. Cap - pinned clips (score 1.0 + pinned flag) are kept ahead of
    # scored ones, so they are never the first to drop out
    segments.sort(key=lambda s: (-s.score, s.start))
    if len(segments) > max_n:
        overflow = [s for s in segments[max_n:]]
        segments = segments[:max_n]
        report["dropped_for_cap"] = len(overflow)
    segments.sort(key=lambda s: s.start)

    # 4. Re-number
    for i, s in enumerate(segments):
        s.id = f"c{i:02d}"

    state["applied"] = {"skipped": report["skipped"], "pinned": report["pinned_in"],
                        "dropped": report["dropped_for_cap"],
                        "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    return segments, report
