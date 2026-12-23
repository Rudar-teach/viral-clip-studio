"""Download a YouTube video as the 16:9 master file using yt-dlp.

We grab up to 1080p (enough for the 9:16 crop at 1080x1920) and an info json.
The download is right before use; yt-dlp is pinned and has a cookie fallback for
sign-in-walled sources.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from .. import config


def _yt_dlp() -> list[str]:
    # Prefer the venv-installed yt-dlp; fall back to PATH.
    here = Path(__file__).resolve()
    venv_bin = here.parents[3] / ".venv" / "Scripts"
    exe = "yt-dlp.exe" if sys.platform == "win32" else "yt-dlp"
    cand = venv_bin / exe
    if cand.exists():
        return [str(cand)]
    found = shutil.which("yt-dlp")
    if found:
        return [found]
    # last resort: run as a module inside our interpreter
    return [sys.executable, "-m", "yt_dlp"]


def _ffmpeg_bin_dir() -> str | None:
    """Directory holding our bundled ffmpeg/ffprobe (backend/bin), if present.

    yt-dlp needs ffmpeg to merge the separately-downloaded video+audio
    streams; it only looks on PATH by default, so we pass the dir explicitly
    AND extend PATH for the subprocess.
    """
    here = Path(__file__).resolve()
    cand = here.parents[3] / "bin"
    exe = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
    if (cand / exe).exists():
        return str(cand)
    return None


def _validate_url(url: str) -> str:
    """Only allow the YouTube URL shapes the panel supports.

    watch / shorts / embed / youtu.be plus live & broadcasts (live streams
    are downloaded as their recorded replay - or, while live, the portion
    recorded so far).
    """
    ok = re.match(
        r"^https?://(www\.|m\.)?(youtube\.com/(watch\?.*v=|shorts/|embed/|live/|broadcasts/)[A-Za-z0-9_-]+"
        r"|youtu\.be/[A-Za-z0-9_-]+)",
        url.strip(),
    )
    if not ok:
        raise ValueError(f"Not a supported YouTube URL: {url}")
    return url.strip()


def _is_live(url: str) -> bool:
    """True for /live/ and /broadcasts/ stream URLs."""
    return bool(re.match(
        r"^https?://(www\.|m\.)?youtube\.com/(live|broadcasts)/", url.strip()))


def _normalize_live(url: str) -> str:
    """/live/<id> and /broadcasts/<id> -> the canonical /watch?v=<id> URL.

    An *ended* stream only resolves as a VOD replay through /watch; the
    live URL keeps saying 'This video is unavailable' even when the replay
    exists. A still-live stream resolves fine either way, so this is safe
    for both cases.
    """
    m = re.match(
        r"^https?://(www\.|m\.)?youtube\.com/(?:live|broadcasts)/([A-Za-z0-9_-]{6,})",
        url.strip())
    if m:
        return f"https://www.youtube.com/watch?v={m.group(2)}"
    return url.strip()


def _js_runtime() -> str | None:
    """A supported Node.js for yt-dlp's YouTube EJS extraction.

    This yt-dlp build only accepts Node >= 22 as a challenge-solver runtime
    (the system Node is often older, e.g. 20 - it is found but then rejected
    with 'No supported JavaScript runtime'). So: 1) prefer the bundled
    node.exe we keep at backend/bin/node/ (downloaded once, pinned to a
    supported LTS), 2) fall back to a node on PATH only if it reports a
    version yt-dlp accepts.
    """
    bundled = Path(__file__).resolve().parents[3] / "bin" / "node" / "node.exe"
    if bundled.exists():
        return str(bundled)
    found = shutil.which("node")
    if found:
        try:
            out = subprocess.run([found, "--version"], capture_output=True,
                                 text=True, timeout=15)
            m = re.search(r"v(\d+)", out.stdout)
            if m and int(m.group(1)) >= 22:
                return found
        except Exception:
            pass
    import sys as _s
    default = _s.executable.rsplit("\\python", 1)[0] + "\\node.exe"
    if _s.platform == "win32" and Path(default).exists():
        return default
    return None


def download(url: str, out_dir: Path | None = None) -> dict:
    """Download the video + write info.json. Returns a dict with paths."""
    url = _validate_url(url)
    live = _is_live(url)
    if live:
        url = _normalize_live(url)   # /live/<id> -> /watch?v=<id> for replays
    out_dir = out_dir or config.CACHE_DIR
    out_dir.mkdir(parents=True, exist_ok=True)

    # Derive a stable filename from the video id so re-runs overwrite cleanly.
    vid_m = re.search(
        r"(?:v=|youtu\.be/|shorts/|embed/|live/|broadcasts/)([A-Za-z0-9_-]{6,})", url)
    vid = vid_m.group(1) if vid_m else "video"
    media_dir = out_dir / vid
    media_dir.mkdir(exist_ok=True)
    # yt-dlp writes `master.info.json` (from `-o master.%(ext)s` +
    # `--write-info-json`). Older code looked for `info.json`, so the cache
    # skip never fired and every run re-pulled a multi-GB video.
    info_path = media_dir / "master.info.json"
    legacy_info = media_dir / "info.json"
    have_info = info_path.exists() or legacy_info.exists()
    master_path = media_dir / "master.mp4"

    # Reuse a finished download from a previous run of the same video:
    # a non-empty master.mp4 means yt-dlp + the ffmpeg merge are done, and
    # re-pulling a multi-GB file wastes 15+ minutes (and burns the 429
    # budget). Live streams are excluded: their content keeps growing, so a
    # stale cache is wrong.
    if (not live and master_path.exists() and master_path.stat().st_size > 0
            and have_info):
        src = info_path if info_path.exists() else legacy_info
        try:
            info = json.loads(src.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            info = {}
        return {"video_id": vid, "master": str(master_path), "info": info}

    # Live/broadcast streams don't ship mp4/m4a - they're hls/WebM, so use
    # the general "best video + best audio" formats there. For a stream that
    # is *still live*, yt-dlp grabs what's recorded so far (and keeps the
    # tail); for an ended one, the full VOD replay.
    fmt = ("bestvideo[height<=1080]+bestaudio/best" if live
           else "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best")
    cmd = [
        *_yt_dlp(),
        "--no-playlist",
        "-f", fmt,
        "--merge-output-format", "mp4",
        "-o", str(media_dir / "master.%(ext)s"),
        "--write-info-json",
        "--newline",
    ]
    # yt-dlp >= 2025 needs a JS runtime to extract YouTube; without one,
    # valid streams fail with "This video is unavailable". Point it at the
    # Node.js on this machine (the default-enabled runtime, deno, is absent).
    node = _js_runtime()
    if node:
        cmd += ["--js-runtimes", f"node:{node}"]
    cmd += [url]

    # Cookie fallback for sign-in-walled / age-gated content (optional).
    cookie = config.DATA / "youtube" / "cookies.txt"
    if cookie.exists():
        cmd += ["--cookies", str(cookie)]

    # Tell yt-dlp where our bundled ffmpeg lives so it can merge the
    # separately-downloaded video + audio into master.mp4.
    env = dict(os.environ)
    fdir = _ffmpeg_bin_dir()
    if fdir:
        cmd += ["--ffmpeg-location", fdir]
        env["PATH"] = fdir + os.pathsep + env.get("PATH", "")

    # 429 backoff: YouTube throttles bursty IPs ("Sign in to confirm you're
    # not a bot"). Instead of dying, pause and re-try a couple of times -
    # a heavy day of runs + the comment miner can trip this.
    import time as _time
    last_err: subprocess.CalledProcessError | None = None
    for attempt in range(1, 4):
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env)
        if proc.returncode == 0:
            last_err = None
            break
        err = (proc.stderr or "")
        last_err = subprocess.CalledProcessError(
            proc.returncode, cmd, output=proc.stdout, stderr=err)
        throttled = ("429" in err or "Sign in to confirm you" in err
                     or "Too Many Requests" in err)
        if throttled and attempt < 3:
            wait_s = 60 * attempt
            print(f"  YouTube throttled us (429) - waiting {wait_s}s "
                  f"and retrying ({attempt}/3)…")
            _time.sleep(wait_s)
    if last_err is not None:
        # Say what actually happened, especially for live streams: ended
        # replays are often deleted by the streamer within days, and
        # yt-dlp just reports "This video is unavailable" for that.
        if live:
            raise ValueError(
                "This live stream is no longer available on YouTube. "
                "Ended live replays are frequently deleted or made "
                "private by the streamer within days. "
                "Try a different video - or, if it's still live, wait "
                "until it has ended and its replay is public.") from last_err
        raise last_err

    master = media_dir / "master.mp4"
    src = info_path if info_path.exists() else (
        legacy_info if legacy_info.exists() else None)
    try:
        info = json.loads(src.read_text(encoding="utf-8")) if src else {}
    except (OSError, json.JSONDecodeError):
        info = {}
    return {"video_id": vid, "master": str(master), "info": info}
