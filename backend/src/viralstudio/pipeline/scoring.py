"""Viral segment selection.

Three layers, in order:

  A. candidates(wav, transcript, duration)
       Slides a variable 20-45 s window over the source, snapping to clean
       clause starts and dropping windows that cross a dead-air gap.

  B. score(candidates, wav, words)
       Pure-python composite per candidate (hook + formula + energy + novelty).
       No network. This is the offline fallback, and it powers the scheduled
       5 PM run when Claude is unreachable.

  C. claude_select(top_candidates, transcript, target_count)
       Asks Claude for 15-20 non-overlapping 20-45 s windows, with a rewritten
       cold-audience first line per clip. Returns [] when anything goes wrong
       so the caller can fall back to B.

  D. post_process(chosen, words, duration, min_n, max_n, gap)
       Clamps boundaries, walks the list to enforce non-overlap with a gap,
       caps at max_n, backfills to min_n from the top B-ranks.

The final list of chosen segments carries the data we need downstream:
  id, start, end, text, hook (rewritten first line), why, crop_risk
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, asdict
from pathlib import Path

from .transcribe import Transcript, Word
from . import heuristics


@dataclass
class Segment:
    id: str
    start: float
    end: float
    text: str
    hook: str = ""
    why: str = ""
    crop_risk: str = "low"      # low|med|high
    score: float = 0.0
    pinned: bool = False         # True when the user forced this exact range

    def as_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------- A. candidates

def _clause_bounds(words: list[Word]) -> list[tuple[float, str]]:
    """Returns [(start_time, clause_text)] at each clean clause start."""
    clauses: list[tuple[float, str]] = []
    last_break = 0.0
    last_break_text = ""
    buf: list[str] = []
    for i, w in enumerate(words):
        buf.append(w.text)
        nxt = words[i + 1] if i + 1 < len(words) else None
        # Split at: punctuation, pause > 0.4 s, or 8-word run
        end_break = w.text.endswith((".", "!", "?"))
        gap_break = nxt is not None and (nxt.start - w.end) > 0.4
        len_break = len(buf) >= 8
        if end_break or gap_break or len_break:
            clauses.append((last_break, " ".join(buf).strip()))
            last_break = nxt.start if nxt else w.end
            buf = []
    if buf:
        clauses.append((last_break, " ".join(buf).strip()))
    return clauses


def candidates(tr: Transcript, duration: float,
               dur_min: int = 20, dur_max: int = 45,
               step: float = 3.0) -> list[dict]:
    """Slide a variable-length window across the source.

    Snap each window's start to the next clean-start boundary (no connective
    opener) and its end to the next clause end. Drop windows that span a
    dead-air gap.
    """
    words = tr.words
    if not words:
        return []
    gaps = heuristics.deadair_gaps(words, floor=0.45)
    clause_starts = [c[0] for c in _clause_bounds(words)]

    def _spans_gap(s: float, e: float) -> bool:
        return any(gs > s and ge < e for gs, ge in gaps if ge - gs > 0.4)

    cands = []
    i = 0
    while i < len(words):
        w0 = words[i]
        # Find next clean-start boundary at or after w0.start
        start = w0.start
        for cs in clause_starts:
            if cs >= w0.start - 0.05:
                start = cs
                break
        # Grow to between dur_min and dur_max, preferring to stop at a clause end.
        target = dur_min
        j = i
        while j < len(words) and words[j].end < start + target:
            j += 1
        end = min(duration, words[j - 1].end if j > 0 else start + target)
        # Stretch to dur_max if the clip is too short, unless we hit a clause boundary
        if end - start < dur_min - 2:
            j2 = j
            while j2 < len(words) and words[j2].end < start + dur_max:
                j2 += 1
            end = min(duration, words[j2 - 1].end if j2 > 0 else start + dur_max)
        # Snap end to a clause end if within 1 s
        for cs in reversed(clause_starts):
            if cs <= end + 1.0 and cs >= start + dur_min - 2:
                end = cs
                break
        # Skip if it straddles a big gap
        if _spans_gap(start, end):
            i += 3
            continue
        # Skip if it's not a clean start
        if not heuristics.clean_start_ok(words, start):
            i += 1
            continue
        # Skip if too short after snap
        if end - start < dur_min - 4:
            i += 1
            continue
        text = " ".join(w.text for w in words if start - 0.05 <= w.start and w.end <= end)
        cands.append({
            "start": round(start, 2),
            "end": round(end, 2),
            "text": text,
            "first_line": heuristics.first_sentence(words, start, end),
        })
        i += max(1, int(step))
    return cands


# ---------------------------------------------------------------- B. score

def score(cands: list[dict], wav: str, words: list[Word],
          heat=None) -> list[dict]:
    """Composite ranking. Pure Python, offline-safe.

    Includes the personal learning boost (Feature 4): clips that match
    n-grams proven to perform well on YOUR channel rank higher. When `heat`
    (a comment-heat CommentHeat) is passed, a candidate covering a viewer
    call-out moment inherits that moment's weight, so the most-shouted-out
    clip can beat everything else into the cap.
    """
    from . import learning
    weights = learning.load_weights()
    chosen: set[str] = set()
    out = []
    for c in cands:
        s = heuristics.composite(wav, c["text"], c["start"], c["end"], words, chosen)
        s += learning.boost_score(c["text"], weights)  # 0.0 when nothing learned
        if heat is not None:
            s += heat.boost(c["start"], c["end"])       # 0.0 when no hotspot overlaps
        # Also keep the first-line hook for the fallback path
        c2 = dict(c)
        c2["score"] = s
        c2["hook"] = c["first_line"]
        out.append(c2)
        chosen |= heuristics._ngrams(c["text"], 3)
    out.sort(key=lambda c: -c["score"])
    return out


# ---------------------------------------------------------------- C. Claude

_SCHEMA = """{
  "segments": [
    {
      "id": "c07",
      "start": 41.2,
      "end": 78.0,
      "hook": "rewritten cold-audience first line (<=24 words)",
      "why": "viral reason in <=12 words",
      "crop_risk": "low|med|high"
    }
  ]
}"""


def claude_select(cands: list[dict], tr: Transcript, source_title: str,
                  target_count: int = 20,
                  dur_min: int = 20, dur_max: int = 45,
                  top_n: int = 50, heat=None) -> list[Segment] | None:
    """Call Claude to pick the top viral set. Returns None on any failure.

    When `heat` carries viewer call-out moments, they are described in the
    prompt so the model can favour them - a moment thousands of viewers pointed
    at is a proven hook.
    """
    api_key = os.environ.get("ANTHROPIC_API_KEY", "")
    provider = os.environ.get("LLM_PROVIDER", "anthropic")
    if not api_key or provider != "anthropic":
        return None
    import anthropic  # installed lazily; skip if missing
    client = anthropic.Anthropic(api_key=api_key)
    model = os.environ.get("LLM_MODEL", "claude-sonnet-4-5")

    # Trim candidate texts to keep the prompt compact
    top = cands[:top_n]
    cand_block = "\n".join(
        f"{c['id']}  {c['start']:.1f}-{c['end']:.1f}  [{c['first_line'][:90]}]  (score {c['score']:.2f})"
        for c in top
    )
    # Build a short transcript window (first 50 s + a sample of clauses)
    transcript_excerpt = _transcript_with_timecodes(tr, limit_seconds=180)

    # Viewer call-out moments (mined from the top comments) - the strongest
    # proof that a moment lands. When present, tell the model to favour them.
    hotspot_block = ""
    if heat is not None and heat.hotspots:
        from . import comments as _cmts
        hotspot_block = (
            "\nVIEWER-HOT MOMENTS (top-liked comment timecodes - viewers literally\n"
            "wrote 'go to X:XX' at these spots, so they are proven hooks):\n"
            + _cmts.describe(heat)
            + "\nFavour these moments: at least two of your segments should open\n"
            "inside or near one, where a candidate overlaps it.\n"
        )

    prompt = f"""You select the moments in a video most likely to go viral when cut
into standalone vertical Shorts. A moment "survives without the video": it opens
on a complete thought, has a turn (claim then complication or payoff), and ends
on a line, not a trail-off.

Source: "{source_title}", language: {tr.language}, duration unknown but windows
are bounded by what you see.

PRE-SCORED CANDIDATES (id, start, end, first_line, composite 0-1):
{cand_block}
{hotspot_block}
Transcript excerpt (timecodes):
{transcript_excerpt}

Return ONLY JSON matching this schema:
{_SCHEMA}

Rules:
- Exactly {target_count} segments (or fewer if the source genuinely cannot support
  that many at 20-45 s each; never invent padding).
- Each segment 20-45 s.
- Minimal overlap: start >= previous_end + 2.
- Span the whole source where the content supports it (front, middle, back).
- `hook`: rewrite the first line for a cold audience. Make it a complete thought,
  max 24 words.
- `crop_risk`: "high" if the moment is a two-person interview, side B-roll,
  or text-heavy wide shot where a 9:16 crop would lose information.
"""
    try:
        resp = client.messages.create(
            model=model,
            max_tokens=1500,
            temperature=0.3,
            messages=[{"role": "user", "content": prompt}],
        )
        raw = "".join(b.text for b in resp.content if b.type == "text")
        data = json.loads(_extract_json(raw))
        segs = []
        for s in data.get("segments", []):
            s["start"] = float(s["start"]); s["end"] = float(s["end"])
            s["text"] = next((c["text"] for c in top
                              if abs(c["start"] - s["start"]) < 3 and abs(c["end"] - s["end"]) < 3),
                             " ".join(w.text for w in tr.words
                                      if s["start"] <= w.start < s["end"]))
            s["id"] = s.get("id") or f"c{len(segs):02d}"
            s.setdefault("crop_risk", "low")
            segs.append(Segment(**s))
        return segs
    except Exception:
        return None


def _extract_json(raw: str) -> str:
    """Pull the first balanced {...} out of the response text."""
    start = raw.find("{")
    if start < 0:
        return raw
    depth = 0
    for i, ch in enumerate(raw[start:], start):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return raw[start:i + 1]
    return raw[start:]


def _transcript_with_timecodes(tr: Transcript, limit_seconds: int = 180) -> str:
    out = []
    for w in tr.words:
        if w.start > limit_seconds:
            break
        out.append(f"{w.start:7.1f} {w.text}")
    # Compress: keep one word per 0.5 s window
    step = 2
    return "\n".join(out[::step])[:4000]


# ---------------------------------------------------------------- D. post-process

def post_process(segs: list[Segment], words: list[Word], duration: float,
                 min_n: int = 15, max_n: int = 20, gap: float = 2.0,
                 fallback_pool: list[dict] | None = None) -> list[Segment]:
    """Guarantee min_n..max_n non-overlapping clips of dur 20..45 s.

    `fallback_pool` is a scored candidate list (from B) used only to backfill
    if the primary set is too small.
    """
    # 1. Clamp
    for s in segs:
        s.start = max(0.0, s.start)
        s.end = min(duration, s.end)
        if s.end - s.start < 20:
            s.end = min(duration, s.end + 5)
        if s.end - s.start > 45:
            s.start = s.end - 45

    # 2. Non-overlap walk
    segs.sort(key=lambda s: s.start)
    walked: list[Segment] = []
    for s in segs:
        if walked and s.start < walked[-1].end + gap:
            # Keep the higher-scored
            if s.score >= walked[-1].score:
                walked[-1] = s
                walked[-1].start = max(0.0, walked[-1].start)
            continue
        walked.append(s)

    # 3. Cap at max_n by dropping lowest-scored
    walked.sort(key=lambda s: -s.score)
    walked = walked[:max_n]
    walked.sort(key=lambda s: s.start)

    # 4. Backfill to min_n from fallback_pool
    if len(walked) < min_n and fallback_pool:
        pool = [Segment(id=c.get("id", f"f{i:02d}"), start=c["start"], end=c["end"],
                        text=c.get("text", ""), hook=c.get("hook", ""),
                        score=c.get("score", 0.0))
                for i, c in enumerate(fallback_pool)
                if c.get("id") not in {w.id for w in walked}]
        for c in sorted(pool, key=lambda s: -s.score):
            if len(walked) >= min_n:
                break
            if any(c.start < w.end + gap and c.end > w.start - gap for w in walked):
                continue
            walked.append(c)
        walked.sort(key=lambda s: s.start)

    # Re-number ids
    for i, s in enumerate(walked):
        s.id = f"c{i:02d}"
    return walked


# ---------------------------------------------------------------- driver

def select_segments(tr: Transcript, wav: str, duration: float,
                    source_title: str,
                    min_n: int = 15, max_n: int = 20,
                    heat=None) -> list[Segment]:
    """Top-level orchestrator: candidates -> B + C -> D. Falls back to B-only
    when Claude is unavailable.

    Pass a comment-heat `heat` to let viewer call-out moments drive both the
    heuristic ranking and the AI picker (they boost overlapping candidates and
    are described to the model so it can favour them).
    """
    cands = candidates(tr, duration)
    if not cands:
        return []
    # Give each candidate an id and pre-score (comment heat boosts overlaps)
    scored = score(cands, wav, tr.words, heat=heat)
    for i, c in enumerate(scored):
        c.setdefault("id", f"c{i:02d}")
    # Try Claude; fall back to top heuristic ranks
    claude_segs = claude_select(scored, tr, source_title,
                                target_count=max_n, dur_min=20, dur_max=45,
                                heat=heat)
    if not claude_segs or len(claude_segs) < max(min_n, 3):
        chosen = [Segment(id=c["id"], start=c["start"], end=c["end"],
                          text=c.get("text", ""), hook=c.get("hook", ""),
                          score=c.get("score", 0.0))
                  for c in scored[:max_n]]
        return post_process(chosen, tr.words, duration,
                            min_n=min_n, max_n=max_n, fallback_pool=scored)
    return post_process(claude_segs, tr.words, duration,
                       min_n=min_n, max_n=max_n, fallback_pool=scored)
