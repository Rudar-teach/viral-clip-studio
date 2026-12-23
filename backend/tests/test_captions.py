"""Unit tests for pipeline.captions SRT + ASS builders.

SRT is the production burn path (this ffmpeg/libass build silently drops
ASS events); build_ass is kept for regression and stays word-styled.
"""
from __future__ import annotations

from viralstudio.pipeline import captions
from viralstudio.pipeline.transcribe import Word


def _words() -> list[Word]:
    # 7 words, 10.0-12.5s: groups of <=3 -> [3, 3, 1] Dialogue lines.
    # "{braced}" is a literal brace pair in the transcript text.
    return [
        Word("like", 10.0, 10.3),
        Word("this", 10.4, 10.6),
        Word("{braced}", 10.7, 10.9),
        Word("word", 11.0, 11.3),
        Word("four", 11.4, 11.7),
        Word("five.", 11.8, 12.1),
        Word("six", 12.2, 12.5),
    ]


def test_build_ass_structure(tmp_path):
    out = captions.build_ass(_words(), 10.0, 15.0, tmp_path / "subs.ass", "en")
    assert out == tmp_path / "subs.ass"
    content = out.read_text(encoding="utf-8")
    assert "[Script Info]" in content
    assert "[V4+ Events]" in content
    assert "[V4+ Styles]" in content
    assert "PlayResY:1920" in content
    assert "PlayResX:1080" in content


def test_build_ass_dialogue_line_per_group(tmp_path):
    out = captions.build_ass(_words(), 10.0, 15.0, tmp_path / "subs.ass", "en")
    content = out.read_text(encoding="utf-8")
    dialogues = [ln for ln in content.splitlines() if ln.startswith("Dialogue:")]
    # 7 words -> groups of 3, 3, 1 -> exactly 3 dialogue lines.
    assert len(dialogues) == 3, content
    # Each group's first (accent) word carries the yellow color tag.
    assert content.count(captions.ACCENT_COLOR) == 3


def test_build_ass_escapes_literal_braces(tmp_path):
    out = captions.build_ass(_words(), 10.0, 15.0, tmp_path / "subs.ass", "en")
    content = out.read_text(encoding="utf-8")
    # libass escape form present, raw brace pair absent as unescaped text.
    assert "\\{braced\\}" in content, content
    assert "{braced}" not in content
    # Our own effect tags stay literal (unescaped) around the escaped word.
    assert "{\\fad(40,40)}" in content


def test_build_ass_clips_to_window(tmp_path):
    words = [
        Word("out", 5.0, 5.3),          # before the clip -> dropped
        Word("in", 10.0, 10.3),
        Word("half", 15.0, 15.4),       # starts at clip_end -> dropped
    ]
    out = captions.build_ass(words, 10.0, 15.0, tmp_path / "subs.ass", "en")
    content = out.read_text(encoding="utf-8")
    dialogues = [ln for ln in content.splitlines() if ln.startswith("Dialogue:")]
    assert len(dialogues) == 1
    assert "in" in dialogues[0]
    # timestamps are clip-relative: first word at 0:00:00.00
    assert "0:00:00.00" in dialogues[0]


def test_build_ass_cjk_font_shrink(tmp_path):
    out = captions.build_ass([Word("你好", 0.0, 0.4)], 0.0, 5.0, tmp_path / "subs.ass", "zh")
    content = out.read_text(encoding="utf-8")
    assert "Style: Viral,Arial,64" in content


# ------------------------------------------------------------------- SRT

def test_build_srt_cues_per_group(tmp_path):
    out = captions.build_srt(_words(), 10.0, 15.0, tmp_path / "subs.srt", "en")
    content = out.read_text(encoding="utf-8")
    cues = [ln for ln in content.splitlines() if ln.strip().isdigit()]
    # 7 words -> groups 3,3,1 -> 3 cues.
    assert cues == ["1", "2", "3"], content
    # times are clip-relative: first cue starts at 00:00:00,000
    assert "00:00:00,000" in content
    assert "-->" in content


def test_build_srt_plain_text_no_override_tags(tmp_path):
    out = captions.build_srt(_words(), 10.0, 15.0, tmp_path / "subs.srt", "en")
    content = out.read_text(encoding="utf-8")
    # literal transcript braces must not survive as ASS tags
    assert "\\c" not in content
    assert "\\fad" not in content
    assert "braced" in content          # word text kept, braces stripped
    assert "\\{braced\\}" not in content


def test_build_srt_clips_to_window(tmp_path):
    words = [
        Word("out", 5.0, 5.3),
        Word("in", 10.0, 10.3),
        Word("half", 15.0, 15.4),
    ]
    out = captions.build_srt(words, 10.0, 15.0, tmp_path / "subs.srt", "en")
    content = out.read_text(encoding="utf-8")
    cues = [ln for ln in content.splitlines() if ln.strip().isdigit()]
    assert cues == ["1"]
    assert "in" in content and "out" not in content and "half" not in content


def test_srt_style_shapes():
    en = captions.srt_style("en")
    assert "Bold=1" in en and "FontSize=90" in en
    zh = captions.srt_style("zh")
    assert "FontSize=64" in zh


def test_render_subtitles_filter_form(tmp_path):
    """Absolute path, forward slashes, original_size scaling, no force_style."""
    import os
    from viralstudio import config
    from viralstudio.pipeline import render
    p = tmp_path / "a b.srt"
    frag = render._subtitles_filter(p)
    assert frag.startswith("subtitles='" )
    assert f"original_size={config.OUT_W}x{config.OUT_H}" in frag
    assert "force_style" not in frag
    if os.name == "nt":
        # Windows: drive colon escaped, backslashes -> forward slashes
        assert "\\" not in frag.split("subtitles=")[1].split("'")[0].replace("\\:", "")
        assert frag.endswith(f"original_size={config.OUT_W}x{config.OUT_H}")
        assert os.path.basename(str(p)).replace(" ", " ") in frag  # filename survives
