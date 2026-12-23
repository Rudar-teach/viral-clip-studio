"""Background YouTube download with quality choice (the /download page).

Separate from the reels pipeline: this just grabs the source video (or its
audio) in the quality you picked and saves it to the device - no clipping.

Quality tiers map to yt-dlp `--format` selectors. The UI shows the real
options that exist for a given video (via a metadata-only `-J` pass, no
download), each with its estimated size, then starts a background download
you can stream to the device when it finishes.
"""
from __future__ import annotations

import json
import re
import subprocess
import threading
import time
import uuid
from pathlib import Path

from .. import config
from ..pipeline import download as dl


# tier key -> (label, format selector, is-audio-only)
_TIER_FMT = [
    ("best",  "Best available", "bv*+ba/b", False),
    ("2160",  "4K (2160p)",     "bv*[height<=2160]+ba/bv*[height<=2160]", False),
    ("1440",  "1440p",         "bv*[height<=1440]+ba/bv*[height<=1440]", False),
    ("1080",  "1080p",         "bv*[height<=1080]+ba/bv*[height<=1080]", False),
    ("720",   "720p",          "bv*[height<=720]+ba/bv*[height<=720]", False),
    ("480",   "480p",          "bv*[height<=480]+ba/bv*[height<=480]", False),
    ("audio", "Audio only (M4A)", "ba[ext=m4a]/ba", True),
]
_TIER_KEY = {k: (lab, fmt, au) for k, lab, fmt, au in _TIER_FMT}


class _Job:
    def __init__(self, url: str, tier: str):
        self.id = uuid.uuid4().hex[:12]
        self.url = url
        self.tier = tier
        self.status = "queued"          # queued | downloading | done | error
        self.progress = 0.0            # 0..100
        self.file = ""                 # absolute path when done
        self.filename = ""
        self.error = ""
        self.started_at = time.time()
        self.finished_at: float | None = None
        self._lock = threading.Lock()

    def to_dict(self) -> dict:
        with self._lock:
            return {
                "id": self.id, "url": self.url, "tier": self.tier,
                "status": self.status, "progress": round(self.progress, 1),
                "file": self.file, "filename": self.filename,
                "error": self.error,
                "started_at": self.started_at,
                "finished_at": self.finished_at,
            }


_registry: dict[str, _Job] = {}
_registry_lock = threading.Lock()


def _downloads_root() -> Path:
    root = config.DATA / "downloads"
    root.mkdir(parents=True, exist_ok=True)
    return root


def list_qualities(url: str) -> dict:
    """Metadata-only pass (no download): which qualities this video has.

    Runs `yt-dlp -J` and summarizes the video-format heights + audio.
    """
    url = dl._validate_url(url)
    live = dl._is_live(url)
    if live:
        url = dl._normalize_live(url)

    cmd = [*dl._yt_dlp(), "--no-playlist", "--dump-single-json", url]
    node = dl._js_runtime()
    if node:
        cmd += ["--js-runtimes", f"node:{node}"]
    cookie = config.DATA / "youtube" / "cookies.txt"
    if cookie.exists():
        cmd += ["--cookies", str(cookie)]

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip().splitlines()[-1] if proc.stderr.strip()
                           else "Could not read video info")

    info = json.loads(proc.stdout)
    duration = float(info.get("duration") or 0)
    formats = info.get("formats", [])

    # Video heights available (dedup, sorted).
    heights: set[int] = set()
    best_vsize = 0.0
    for f in formats:
        vcodec = f.get("vcodec")
        if vcodec and vcodec != "none" and f.get("height"):
            heights.add(int(f["height"]))
        if vcodec and vcodec != "none" and f.get("tbr"):
            best_vsize = max(best_vsize, float(f.get("tbr") or 0))

    # Audio bitrates available.
    has_audio = any(f.get("acodec") not in (None, "none") for f in formats)

    tiers = []
    for key, label, _fmt, is_audio in _TIER_FMT:
        if key == "best":
            tiers.append({"key": "best", "label": label, "available": True,
                          "size_mb": _estimate(duration, heights, has_audio)})
        elif is_audio:
            tiers.append({"key": "audio", "label": label, "available": has_audio})
        else:
            h = int(key)
            available = any(x <= h for x in heights)
            tiers.append({"key": key, "label": label, "available": available,
                          "size_mb": _estimate_at(duration, h) if available else 0.0})

    return {
        "video_id": info.get("id"),
        "title": info.get("title", "(untitled)"),
        "duration": duration,
        "uploader": info.get("uploader", ""),
        "heights": sorted(heights),
        "tiers": tiers,
    }


def _estimate(duration: float, heights: set[int], has_audio: bool) -> float:
    """Rough MB for 'best available' (uses the largest video bitrate)."""
    # ~3.5 Mbps video + ~0.2 Mbps audio is a sane 1080p-ish upper bound guess
    # when we don't have the exact format; good enough for a size hint.
    bps = 3_500_000 + (192_000 if has_audio else 0)
    return round(bps * duration / 8 / 1_048_576, 1)


def _estimate_at(duration: float, height: int) -> float:
    # Approximate per-height video bitrates (mp4/h264-ish).
    bps = {2160: 12_000_000, 1440: 6_000_000, 1080: 4_000_000,
           720: 2_500_000, 480: 1_200_000, 360: 800_000}.get(height, 1_200_000)
    bps += 192_000  # + audio
    return round(bps * duration / 8 / 1_048_576, 1)


def start(url: str, tier: str) -> dict:
    if tier not in _TIER_KEY:
        raise ValueError(f"Unknown quality tier: {tier}")
    url = dl._validate_url(url)
    job = _Job(url, tier)
    with _registry_lock:
        _registry[job.id] = job
    threading.Thread(target=_run, args=(job,), daemon=True).start()
    return {"job_id": job.id}


def get(job_id: str) -> dict | None:
    with _registry_lock:
        j = _registry.get(job_id)
    return j.to_dict() if j else None


def file(job_id: str) -> Path | None:
    j = _registry.get(job_id)
    if not j or j.status != "done" or not j.file:
        return None
    p = Path(j.file)
    return p if p.exists() else None


def _run(job: _Job) -> None:
    _label, fmt, is_audio = _TIER_KEY[job.tier]
    live = dl._is_live(job.url)
    url = dl._normalize_live(job.url) if live else job.url

    out_dir = _downloads_root() / job.id
    out_dir.mkdir(parents=True, exist_ok=True)

    if is_audio:
        out_ext = "m4a"
        extra = ["--extract-audio", "--audio-format", "m4a"]
    else:
        out_ext = "mp4"
        extra = ["--merge-output-format", "mp4"]

    cmd = [*dl._yt_dlp(), "--no-playlist", "-f", fmt, *extra,
           "-o", str(out_dir / "video.%(ext)s"), "--newline", url]
    node = dl._js_runtime()
    if node:
        cmd += ["--js-runtimes", f"node:{node}"]
    cookie = config.DATA / "youtube" / "cookies.txt"
    if cookie.exists():
        cmd += ["--cookies", str(cookie)]

    import os
    env = dict(os.environ)
    fdir = dl._ffmpeg_bin_dir()
    if fdir:
        cmd += ["--ffmpeg-location", fdir]
        env["PATH"] = fdir + os.pathsep + env.get("PATH", "")

    with job._lock:
        job.status = "downloading"
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True,
                                bufsize=1, env=env)
        pat = re.compile(r"(\d{1,3})\.?(\d)?\s*%")
        for line in (proc.stdout or []):
            m = pat.search(line)
            if m:
                job.progress = min(100.0, float(m.group(1)))
        proc.wait()
        if proc.returncode != 0:
            raise RuntimeError(
                "Download failed. If this was an ended live stream, its "
                "replay may have been removed - try a different link.")
    except Exception as e:
        with job._lock:
            job.status = "error"
            job.error = str(e)
            job.finished_at = time.time()
        return

    # Find the produced file (ext may vary: mp4/m4a) and rename it to a
    # stable name the UI can serve.
    produced = [p for p in out_dir.iterdir() if p.suffix in (".mp4", ".m4a")]
    if not produced:
        with job._lock:
            job.status = "error"
            job.error = "Download finished but no file was written."
            job.finished_at = time.time()
        return
    big = max(produced, key=lambda p: p.stat().st_size)
    final = out_dir / f"download.{out_ext}"
    if big.resolve() != final.resolve():
        big.rename(final)
    with job._lock:
        job.file = str(final)
        job.filename = _safe_name(job.url, out_ext)
        job.status = "done"
        job.progress = 100.0
        job.finished_at = time.time()


def _safe_name(url: str, ext: str) -> str:
    m = re.search(r"(?:v=|youtu\.be/|shorts/|embed/|live/|broadcasts/)([A-Za-z0-9_-]{6,})", url)
    base = m.group(1) if m else uuid.uuid4().hex[:8]
    return f"youtube_{base}.{ext}"


def get_status(job_id: str) -> dict | None:
    return get(job_id)
