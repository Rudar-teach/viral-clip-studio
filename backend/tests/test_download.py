"""Unit tests for pipeline.download._validate_url (allow-listed shapes only)."""
from __future__ import annotations

import pytest

from viralstudio.pipeline import download

# The shapes the allow-list must accept (+ bare-domain watch variant,
# live streams & their permanent broadcast pages).
GOOD = [
    "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    "https://youtu.be/dQw4w9WgXcQ",
    "https://www.youtube.com/shorts/dQw4w9WgXcQ",
    "https://youtube.com/embed/dQw4w9WgXcQ",
    "https://www.youtube.com/live/dQw4w9WgXcQ?si=eP_R7fh29gAtDg",
    "https://www.youtube.com/broadcasts/dQw4w9WgXcQ",
]

BAD = [
    "https://example.com/watch?v=x",
    # Traversal-looking URLs: the id slot must not swallow a path segment.
    "https://youtu.be/../../etc/passwd",
    "https://youtube.com/shorts/../../bad",
    "https://youtube.com/embed/%2e%2e%2fetc%2fpasswd",
]


def test_validate_url_accepts_youtube_shapes():
    for url in GOOD:
        assert download._validate_url(url) == url.strip(), url


def test_validate_url_rejects_non_youtube_and_traversal():
    for url in BAD:
        with pytest.raises(ValueError):
            download._validate_url(url)


def test_validate_url_strips_whitespace():
    assert download._validate_url("  https://youtu.be/dQw4w9WgXcQ  ") \
        == "https://youtu.be/dQw4w9WgXcQ"


def test_download_invalid_url_raises_before_any_io():
    # _validate_url runs before mkdir, so an invalid URL raises without
    # touching the filesystem.
    with pytest.raises(ValueError):
        download.download("https://example.com/anything")
