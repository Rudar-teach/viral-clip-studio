"""Script parsing for voice generation.

The user's original script is preserved by the store. This module only
derives page boundaries and an editable spoken copy: page markers,
timestamps, filenames, markdown decoration, and speaker labels are removed,
while Hindi (Devanagari) and Roman Hinglish wording is left as written.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

DEFAULT_VOICE_DESCRIPTION = (
    "Rohit's voice is warm, clear and expressive, speaking Hindi like a "
    "storyteller at a medium pace with subtle emotion. The recording is "
    "very clear and close, with no background noise."
)

_PAGE_MARKER_RE = re.compile(
    r"^\s*(?:#{1,6}\s*)?(?:[-*_]{2,}\s*)?[\[\(]?\s*"
    r"(?:page|pg\.?|पेज|पृष्ठ)\s*[:#\-]?\s*(\d{1,6})"
    r"(?:\s*(?:of|/)\s*\d+)?\s*[\]\)]?\s*(?:[-*_]{2,})?\s*"
    r"(?::|-|–|—)?\s*(.*)$",
    re.IGNORECASE,
)
# Structured page headers such as
#   "### PAGE 0001 | PART 1 | 0001.png | 00:00:00–00:00:07 (estimated)"
# carry metadata only: section, image filename, and estimated timestamps.
_METADATA_SEGMENT_RE = re.compile(
    r"^(?:part\s*\d+|estimated|approx\.?|\d{1,2}:\d{2}(?::\d{2})?"
    r"(?:\s*[–\-~]\s*\d{1,2}:\d{2}(?::\d{2})?)?"
    r"(?:\s*\([^)]*\))?)$",
    re.IGNORECASE,
)


def _is_metadata_segment(segment: str) -> bool:
    return (
        not segment
        or bool(_METADATA_SEGMENT_RE.match(segment))
        or bool(_FILENAME_RE.fullmatch(segment))
    )


def _strip_page_metadata_tail(line: str) -> str:
    """Drop pipe-separated metadata segments (PART, filename, timestamp range).

    The tail of a structured page header is handed to clean_spoken_text
    without its leading "### PAGE nnnn", so metadata can sit at either end
    of the remaining text; strip it from both.
    """
    parts = [segment.strip() for segment in re.split(r"\s*[|;]\s*", line)]
    while parts and _is_metadata_segment(parts[0]):
        parts.pop(0)
    while parts and _is_metadata_segment(parts[-1]):
        parts.pop()
    return " | ".join(part for part in parts if part)

_FILE_MARKER_RE = re.compile(
    r"^\s*(?:#{1,6}\s*)?(\d{3,6})\.(?:png|jpe?g|webp|wav|mp3|m4a)"
    r"\s*(?::|-|–|—)?\s*(.*)$",
    re.IGNORECASE,
)
_NUMBER_HEADING_RE = re.compile(
    r"^\s*#{1,6}\s*(\d{1,6})\s*(?::|-|–|—)?\s*(.*)$"
)
_TIMESTAMP_RE = re.compile(
    r"[\[\(]\s*\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?\s*[\]\)]"
)
_LEADING_TIMESTAMP_RE = re.compile(
    r"^\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?\s*[-–—]\s+"
)
_FILENAME_RE = re.compile(
    r"\b[\w\u0900-\u097F.\-]+\.(?:png|jpe?g|webp|wav|mp3|m4a|aac|ogg|flac|txt|md)\b",
    re.IGNORECASE,
)
_KNOWN_SPEAKER_RE = re.compile(
    r"^\s*(?:narrator|speaker\s*\d*|voice\s*over|voiceover|rohit|aarav|maya|"
    r"वर्णनकर्ता|वक्ता|कथावाचक)\s*[:：]\s*",
    re.IGNORECASE,
)
_GENERIC_LABEL_RE = re.compile(
    r"^\s*(?!(?:Note|Chapter|Scene|Time|Warning|Important|Title)\s*[:：])"
    r"[A-Z][A-Za-z]{0,20}(?:\s+[A-Z][A-Za-z]{0,20}){0,2}\s*[:：]\s+(?=\S)"
)
_NEXT_MARKER_RE = re.compile(
    r"^\s*(?:\*\*|__)?\s*(?:next|up next|continues?|continued|अगला)"
    r"\s*(?:\*\*|__)?\s*[:：]\s*(?:\*\*|__)?\s*.*$",
    re.IGNORECASE,
)
_MARKDOWN_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_MARKDOWN_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]*\)")


@dataclass(frozen=True)
class ParsedPage:
    page_number: int
    original_text: str
    spoken_text: str


def _marker(line: str) -> tuple[int, str] | None:
    for pattern in (_PAGE_MARKER_RE, _FILE_MARKER_RE, _NUMBER_HEADING_RE):
        match = pattern.match(line)
        if match:
            return int(match.group(1)), match.group(2).strip()
    return None


def _page(page_number: int, raw: str) -> ParsedPage:
    return ParsedPage(
        page_number=page_number,
        original_text=raw.strip(),
        spoken_text=clean_spoken_text(raw),
    )


def clean_spoken_text(raw: str) -> str:
    """Return the editable text-to-speak copy for one page."""
    lines: list[str] = []
    for original_line in (raw or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = original_line.strip()
        if not line or _NEXT_MARKER_RE.match(line):
            continue
        marker = _marker(line)
        if marker is not None:
            if not marker[1]:
                continue
            line = marker[1]
        if (original_line.lstrip().startswith('#') and marker is not None) or line.lstrip().startswith('|'):
            line = _strip_page_metadata_tail(line)
            if not line:
                continue
        line = _MARKDOWN_IMAGE_RE.sub("", line)
        line = _MARKDOWN_LINK_RE.sub(r"\1", line)
        line = re.sub(r"^#{1,6}\s*", "", line)
        line = re.sub(r"^>\s*", "", line)
        line = re.sub(r"^[-*+]\s+", "", line)
        line = line.replace("**", "").replace("__", "").replace("`", "")
        line = _LEADING_TIMESTAMP_RE.sub("", line)
        line = _TIMESTAMP_RE.sub("", line)
        line = _FILENAME_RE.sub("", line)
        line = _KNOWN_SPEAKER_RE.sub("", line)
        line = _GENERIC_LABEL_RE.sub("", line)
        line = re.sub(r"^\s*(?:page|pg\.?)\s*\d+(?:\s*(?:of|/)\s*\d+)?\s*[:\-]?\s*", "", line, flags=re.IGNORECASE)
        line = re.sub(r"\s+", " ", line).strip(" \t-–—")
        if line:
            lines.append(line)
    text = " ".join(lines)
    text = re.sub(r"\s+([।.,!?;:])", r"\1", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def parse_script(script: str) -> list[ParsedPage]:
    """Split a pasted/imported script into numbered narration pages.

    Explicit page markers win. Without markers, blank-line-separated blocks
    become pages 1, 2, 3, ... in order.
    """
    if not (script or "").strip():
        return []
    normalized = script.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    markers: list[tuple[int, int, str]] = []
    for index, line in enumerate(lines):
        marker = _marker(line)
        if marker is not None:
            markers.append((index, marker[0], marker[1]))

    pages: list[ParsedPage] = []
    if markers:
        first_index, first_number, _ = markers[0]
        preamble = "\n".join(lines[:first_index]).strip()
        # Narration before a later first marker is kept; a title/instruction
        # block before Page 1 is not spoken.
        if preamble and first_number > 1 and clean_spoken_text(preamble):
            pages.append(_page(first_number - 1, preamble))
        for position, (index, number, rest) in enumerate(markers):
            end = markers[position + 1][0] if position + 1 < len(markers) else len(lines)
            raw_lines = ([rest] if rest else []) + lines[index + 1:end]
            raw = "\n".join(raw_lines).strip()
            if clean_spoken_text(raw):
                pages.append(_page(number, raw))
        return pages

    blocks = re.split(r"\n\s*\n", normalized.strip())
    for number, block in enumerate(blocks, start=1):
        if clean_spoken_text(block):
            pages.append(_page(number, block.strip()))
    return pages
