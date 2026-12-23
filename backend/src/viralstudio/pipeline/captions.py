"""Build the viral-style subtitle file for one clip.

Whisper words are grouped into <=3-word chunks (split on punctuation or a
short gap). Two writers:

  * build_ass - classic ASS (word-level, per-chunk yellow accent). Used only
    by the regression tests; NOT the burn path on this ffmpeg build.
  * build_srt - SRT, burned with the `subtitles` filter. This is the
    production path: this ffmpeg/libass build silently loads **0 events**
    from ASS files (styles parse, dialogue lines drop) but renders SRT
    through `subtitles` + `force_style` reliably. SRT drops the per-word
    yellow accent in exchange for that reliability.

Style (applied via force_style in render.py):
  Font Arial bold, size ~90 on 1920 height, white fill, heavy black outline,
  bottom-center, MarginV ~300 to clear Shorts/Reels UI. CJK shrinks the font.
"""
from __future__ import annotations

from pathlib import Path

from .transcribe import Word

# ------------------------------------------------------------------ constants

_CJK = {"zh", "ja", "ko", "hi", "ar"}
ACCENT_COLOR = "\\c&H00FFFF&"  # yellow
WHITE = "\\c&HFFFFFF&"


def _ts(seconds: float) -> str:
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def _ass_escape(text: str) -> str:
    """Escape literal braces in a transcript word so libass keeps them as text.

    Our own effect tags are added by build_ass around these strings, so only
    the word itself is escaped here.
    """
    return text.replace("\\", "").replace("{", "\\{").replace("}", "\\}")


def _is_cjk(language: str) -> bool:
    return language.lower() in _CJK


def _groups(words: list[Word], clip_start: float, clip_end: float,
            max_words: int = 3) -> list[tuple[float, float, list[Word]]]:
    """Slice clip-local words into <=max_words chunks at natural boundaries."""
    local = [w for w in words if w.end > clip_start and w.start < clip_end]
    groups: list[tuple[float, float, list[Word]]] = []
    buf: list[Word] = []
    buf_start = 0.0
    for i, w in enumerate(local):
        if not buf:
            buf_start = w.start
        buf.append(w)
        # split if we hit max_words, a punctuation mark, or a big gap to the next
        nxt = local[i + 1] if i + 1 < len(local) else None
        split = len(buf) >= max_words or w.text.endswith((".", "!", "?", ","))
        if nxt and nxt.start - w.end > 0.35:
            split = True
        if split:
            groups.append((buf_start, buf[-1].end, buf))
            buf = []
    if buf:
        groups.append((buf_start, buf[-1].end, buf))
    return groups


def _srt_ts(seconds: float) -> str:
    ms = max(0, round(seconds * 1000))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def srt_style(language: str = "en", out_w: int = 1080, out_h: int = 1920) -> str:
    """force_style string for the viral caption look (Arial bold, big, heavy outline).

    libass colour values use 0xAABBGGRR; we pass the classic &HBBGGRR form
    which libass accepts for Primary/Outline/Back.
    """
    cjk = _is_cjk(language)
    font = "Arial" if cjk else "Arial"
    fsize = 64 if cjk else 90
    return (
        f"FontName={font},Bold=1,FontSize={fsize},"
        "PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,Outline=7,"
        "Shadow=2,Alignment=2,MarginV=300"
    )


def build_srt(words: list[Word], clip_start: float, clip_end: float,
              out_path: Path, language: str = "en",
              out_w: int = 1080, out_h: int = 1920) -> Path:
    """Emit an SRT file with one cue per word-group, clip-relative times.

    Grouping is identical to build_ass so captions read the same; only the
    container differs (plain text, UTF-8, 1-based indices, CRLF-agnostic).
    """
    groups = _groups(words, clip_start, clip_end)
    lines: list[str] = []
    idx = 0
    for gs, ge, ws in groups:
        s = max(0.0, gs - clip_start)
        e = max(0.001, ge - clip_start)
        if e <= s:
            continue
        idx += 1
        text = " ".join(w.text.strip() for w in ws).strip()
        # SRT has no override tags; strip stray braces/escapes from the transcript
        text = text.replace("\\", "").replace("{", "").replace("}", "")
        if not text:
            idx -= 1
            continue
        lines += [str(idx), f"{_srt_ts(s)} --> {_srt_ts(e)}", text, ""]
    out_path.write_text("\n".join(lines), encoding="utf-8")
    return out_path


def build_ass(words: list[Word], clip_start: float, clip_end: float,
              out_path: Path, language: str = "en",
              out_w: int = 1080, out_h: int = 1920) -> Path:
    groups = _groups(words, clip_start, clip_end)
    cjk = _is_cjk(language)
    font = "Arial" if cjk else "Anton"
    fsize = 64 if cjk else 84

    lines = [
        "[Script Info]",
        f"PlayResX:{out_w}",
        f"PlayResY:{out_h}",
        "WrapStyle:0",
        "ScaledBorderAndShadow:yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
        "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Viral,{font},{fsize},&H00FFFFFF,&H00FFFF00,&H00000000,"
        "&H80000000,-1,0,0,0,100,100,0,0,1,7,2,2,40,40,300,1",
        "",
        "[V4+ Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    for i, (gs, ge, ws) in enumerate(groups):
        # local -> clip-relative (clip starts at 0 in the output file)
        s = max(0.0, gs - clip_start)
        e = max(0.001, ge - clip_start)
        if e <= s:
            continue
        text_parts: list[str] = []
        # The first word of the chunk is the accent ("money") word.
        # Escape the transcript words FIRST (so our effect tags below stay intact).
        for j, w in enumerate(ws):
            t = _ass_escape(w.text)
            if j == 0:
                text_parts.append(f"{{\\fad(40,40)}}{ACCENT_COLOR}{t}{WHITE}")
            else:
                text_parts.append(t)
        lines.append(f"Dialogue: 0,{_ts(s)},{_ts(e)},Viral,,0,0,0,," + " ".join(text_parts))

    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_path
