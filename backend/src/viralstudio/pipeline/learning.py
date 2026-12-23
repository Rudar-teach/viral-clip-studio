"""Personal learning weights: what worked on YOUR channel, fed back into
scoring so the next video's clips lean toward your proven hooks.

Stored at `data/learning/weights.json`:

  {"strong": {ngram: weight, ...}, "updated": iso, "n_samples": int}

`boost_score(text, weights)` returns a 0..~0.3 multiplier to add on top of
the base composite score: the more of a candidate's content overlaps the
n-grams that came from your top-performing reels, the higher it ranks.

Fully offline and conservative: with no weights file, boost is 0.0 and
nothing changes. Only clips that were actually published AND have stats
feed the learner.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from .. import config

_NGRAM = 3
_TOP = 40            # keep the strongest n-grams
_MAX_BOOST = 0.3     # ceiling on the learning contribution


def _path() -> Path:
    return config.DATA / "learning" / "weights.json"


def load_weights() -> dict:
    p = _path()
    if not p.exists():
        return {"strong": {}, "updated": None, "n_samples": 0}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {"strong": {}, "updated": None, "n_samples": 0}


def _ngrams(text: str, n: int = _NGRAM) -> set[str]:
    toks = re.findall(r"[a-z0-9']+", text.lower())
    return {tuple(toks[i:i + n]) for i in range(len(toks) - n + 1)}


def boost_score(text: str, weights: dict) -> float:
    """0.0 if nothing learned; up to _MAX_BOOST if text matches proven hooks."""
    strong = weights.get("strong", {})
    if not strong:
        return 0.0
    hit = 0.0
    my = _ngrams(text)
    if not my:
        return 0.0
    total_w = sum(strong.values()) or 1.0
    for ng in my:
        key = " ".join(ng)
        w = strong.get(key)
        if w:
            hit += w / total_w
    return round(min(_MAX_BOOST, hit * _MAX_BOOST * 2.5), 4)


def record(rows: list[dict]) -> dict:
    """Fold published clips' performance into the weight file.

    Each row: {text (hook/title), views, watch_time_s, likes, ctr}.
    Clips with no stats yet are ignored. Only meaningful volume records.
    """
    usable = [r for r in rows
              if r.get("views", 0) > 0 or r.get("watch_time_s", 0) > 0]
    if not usable:
        return load_weights()
    # Rank by a blended performance figure.
    scored = sorted(usable,
                    key=lambda r: (r.get("views", 0) / 1000
                                   + (r.get("watch_time_s", 0) / 60) / 10
                                   + r.get("likes", 0) / 100),
                    reverse=True)
    top = scored[:_TOP]
    weights = load_weights()
    strong: dict[str, float] = dict(weights.get("strong", {}))
    # Blend: keep existing memory, add the new top performers (decay old).
    for k in list(strong):
        strong[k] *= 0.85
    for i, r in enumerate(top):
        weight = max(0.1, 1.0 - i / len(top))
        for ng in _ngrams(r.get("text", "")):
            key = " ".join(ng)
            strong[key] = strong.get(key, 0.0) + weight
    # Trim to the strongest _TOP*4 keys so the file stays small
    keep = dict(sorted(strong.items(), key=lambda kv: -kv[1])[:_TOP * 4])
    out = {"strong": keep,
           "updated": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "n_samples": weights.get("n_samples", 0) + len(top)}
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, indent=2), encoding="utf-8")
    return out
