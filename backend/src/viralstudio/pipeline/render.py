"""Single-pass ffmpeg render: crop 9:16 + scale + burn SRT captions + trim.

One decode of the master. Three layouts:

  crop      (default)  ->  crop=W:H:XOFF:0,scale=1080:1920,setsar=1,subtitles=path
  pedestal           ->  split the source: scale+blur fills 9:16, the sharp
                           video floats centered. Use when crop_risk=high.
  center             ->  same as crop but XOFF is centered.

Captions are SRT, not ASS: this ffmpeg/libass build silently loads 0 events
from ASS files (styles parse, dialogue lines drop) but renders SRT via the
`subtitles` filter reliably, scaled to the frame with `original_size=WxH`.

We use -ss before -i for fast keyframe seek (fine; we re-encode, so it is
accurate to ~1 s). For frame-exact boundaries move -ss after -i (see flag).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

from .. import config
from .crop import crop_width, center_xoff, facebias_xoff, detect_face_xs


def _bin(name: str) -> str:
    """Locate an ffmpeg/ffprobe binary: project's backend/bin first, then PATH."""
    local = config.REPO / "backend" / "bin" / (name + (".exe" if os.name == "nt" else ""))
    if local.exists():
        return str(local)
    found = shutil.which(name)
    if found:
        return found
    raise FileNotFoundError(f"{name} not found (install into backend/bin or PATH)")


def _probe_dims(master: str) -> tuple[int, int]:
    """(width, height) of the source."""
    probe = _bin("ffprobe")
    out = subprocess.check_output(
        [probe, "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "json", master],
        text=True,
    )
    s = json.loads(out)["streams"][0]
    return int(s["width"]), int(s["height"])


def _ffmpeg() -> str:
    return _bin("ffmpeg")


_NVENC_OK: bool | None = None


def _nvenc_available() -> bool:
    """Does this ffmpeg build + driver offer the NVIDIA hardware encoder?
    Probed once; cached. NVENC is ~3-5x faster than CPU x264 veryfast and
    frees all CPU cores for the rest of the pipeline."""
    global _NVENC_OK
    if _NVENC_OK is None:
        try:
            out = subprocess.run([_ffmpeg(), "-hide_banner", "-encoders"],
                                 capture_output=True, text=True, timeout=30)
            _NVENC_OK = "h264_nvenc" in (out.stdout or "")
        except Exception:
            _NVENC_OK = False
    return _NVENC_OK


def _codec_flags(cpu: bool = False):
    """Video-encode flags. Returns (flags, on_gpu).

    RENDER_ENCODER=auto (default): NVENC when the build supports it, else
    CPU x264. Force with RENDER_ENCODER=nvenc or =cpu. `cpu=True` always
    returns the x264 flags (used for the runtime fallback).
    """
    if not cpu and os.environ.get("RENDER_ENCODER", "auto") != "cpu" and _nvenc_available():
        # p5 + tune hq ~= veryfast quality; vbr/cq 21 ~ x264 crf 20.
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq",
                "-rc", "vbr", "-cq", "21", "-maxrate", "12M", "-bufsize", "24M",
                "-pix_fmt", "yuv420p"], True
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(config.CRF),
            "-pix_fmt", "yuv420p"], False


def render_clip(master: str, segment: dict, subs_path: Path,
                out_path: Path,
                layout: str = "crop",
                thumb_path: Path | None = None,
                exact_seek: bool = False) -> Path:
    """Render one 9:16 clip with burned SRT captions. Returns the output path."""
    start = float(segment["start"])
    end = float(segment["end"])
    dur = max(0.5, end - start)
    crop_risk = segment.get("crop_risk", "low")
    mode = layout or config.CROP_MODE

    iw, ih = _probe_dims(master)
    W = crop_width(ih)                       # even 9:16 strip at full source height
    subs = _subtitles_filter(subs_path)

    if mode == "fit":
        # Letterbox: scale the WHOLE source frame into 1080x1920 preserving
        # its aspect ratio, then center it on a black canvas. Works for ANY
        # orientation - a 16:9 landscape source fills the middle band and
        # gets black bars top/bottom instead of being cropped to a slice,
        # and a phone-native 9:16 source fills the frame exactly. Nothing
        # is cut off.
        vf = (
            "scale=1080:1920:force_original_aspect_ratio=decrease,"
            "pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=black,"
            f"setsar=1,{subs}"
        )
    elif mode == "pedestal" or (crop_risk == "high" and mode != "center"):
        # Blurred pedestal: aspect-preserving cover fill for the background
        # (the naive scale=1080:1920 would stretch 16:9 into 9:16), dimmed +
        # blurred, with the sharp 16:9 video floating centered.
        fit_w = 1080
        fit_h = int(fit_w * ih / iw)
        vf = (
            f"[0:v]split=2[bg][fg];"
            f"[bg]scale=1080:1920:force_original_aspect_ratio=increase,"
            f"crop=1080:1920,eq=brightness=-0.30,boxblur=24:24[bgb];"
            f"[fg]scale={fit_w}:{fit_h}[fgs];"
            f"[bgb][fgs]overlay=(W-w)/2:(H-h)/2,"
            f"setsar=1,{subs}"
        )
    else:
        # Plain crop: pick XOFF (face-bias default)
        if mode == "center":
            xoff = center_xoff(iw, ih)
        else:
            face_xs = detect_face_xs(master, start, start + dur)
            xoff = facebias_xoff(iw, ih, face_xs)
        vf = f"crop={W}:{ih}:{xoff}:0,scale=1080:1920,setsar=1,{subs}"

    def _build(encode_flags: list[str]) -> list[str]:
        if exact_seek:
            return [
                _ffmpeg(), "-y", "-i", master, "-ss", f"{start:.3f}", "-t", f"{dur:.3f}",
                "-vf", vf, "-r", str(config.FPS),
                *encode_flags,
                "-c:a", "aac", "-b:a", "160k",
                str(out_path),
            ]
        return [
            _ffmpeg(), "-y", "-ss", f"{start:.3f}", "-i", master, "-t", f"{dur:.3f}",
            "-vf", vf, "-r", str(config.FPS),
            *encode_flags,
            "-c:a", "aac", "-b:a", "160k",
            str(out_path),
        ]

    flags, on_gpu = _codec_flags()
    try:
        subprocess.run(_build(flags), check=True, text=True, cwd=str(config.REPO))
    except subprocess.CalledProcessError:
        # The GPU encoder can fail at runtime (driver reset, another app
        # holding NVENC, VRAM pressure). Re-render this clip on CPU rather
        # than abort the whole pipeline.
        if not on_gpu:
            raise
        cpu_flags, _ = _codec_flags(cpu=True)
        subprocess.run(_build(cpu_flags), check=True, text=True, cwd=str(config.REPO))

    # Optional cover frame at the rewritten-hook moment (first second of clip)
    if thumb_path is not None:
        _make_thumb(master, start, thumb_path)
    return out_path


def _make_thumb(master: str, at_sec: float, out: Path) -> None:
    """Cover frame at ~at_sec, 9:16, served to the UI as WebP."""
    out = out.with_suffix(".webp")
    subprocess.run(
        [_ffmpeg(), "-y", "-ss", f"{at_sec + 0.3:.3f}", "-i", master,
         "-frames:v", "1",
         "-vf", f"scale={config.OUT_W}:{config.OUT_H}:force_original_aspect_ratio=increase,"
                f"crop={config.OUT_W}:{config.OUT_H}",
         "-c:v", "libwebp", "-quality", "85", str(out)],
        check=True, text=True,
    )


def _subtitles_filter(srt_path: Path, width: int = config.OUT_W,
                      height: int = config.OUT_H) -> str:
    """Build the `subtitles=...` filter fragment for this platform.

    Verified on this ffmpeg build (9.0.2 / libass 0.17.5):
      * the `ass` filter silently loads 0 events from .ass files
      * `force_style` intermittently suppresses the whole subtitle track
      * `subtitles='{abs path}':original_size=WxH` burns reliably, and
        original_size makes libass scale the default SRT font to the
        selected output frame (big, legible, outlined)

    So: absolute path, forward slashes, drive colon escaped on Windows
    (`C:` -> `C\\:`); spaces stay literal inside the single quotes.
    """
    p = str(Path(srt_path).resolve()).replace("\\", "/")
    if os.name == "nt":
        p = p.replace(":", "\\:", 1)
    return f"subtitles='{p}':original_size={width}x{height}"
