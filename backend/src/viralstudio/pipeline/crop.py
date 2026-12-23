"""9:16 crop planning.

For a 16:9 master of height H, the 9:16 crop strip is:
    W = round(H * 9 / 16), even
    H_out = 1920, W_out = 1080 (scaled)

XOFF is the left edge of the crop strip in source pixels:
    center:    (iw - W) / 2
    facebias:  clamp(round(face_center_x - W / 2), 0, iw - W)

Face detection samples ~1 fps over the clip only, takes the *modal* face-center
x (per-clip, not per-frame -> no jitter), and falls back to center when no
face is found. Pedestal layout (for crop_risk=high) is handled in render.py.
"""
from __future__ import annotations

import statistics
from pathlib import Path

from .. import config


def crop_width(source_h: int) -> int:
    return max(2, round(source_h * 9 / 16) // 2 * 2)


def center_xoff(iw: int, source_h: int) -> int:
    w = crop_width(source_h)
    return (iw - w) // 2


def facebias_xoff(iw: int, source_h: int, face_xs: list[float]) -> int:
    w = crop_width(source_h)
    if not face_xs:
        return center_xoff(iw, source_h)
    mode = statistics.mode([int(round(x)) for x in face_xs])
    return max(0, min(iw - w, mode - w // 2))


def _load_face_detector(cv2) -> "object | None":
    """Return a Haar face cascade usable with `.detectMultiScale`.

    OpenCV 4.x exposes `CascadeClassifier`; 5.x renamed it to
    `CascadeDetector` (same method). When neither exists we return None and
    the caller falls back to a centered crop.
    """
    xml = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
    for name in ("CascadeClassifier", "CascadeDetector"):
        cls = getattr(cv2, name, None)
        if cls is None:
            continue
        try:
            return cls(xml)
        except Exception:
            continue
    return None


def detect_face_xs(master: str, start: float, end: float) -> list[float]:
    """Sample ~1 fps over [start, end], return face-center x in source px.

    Uses whichever Haar face API the installed OpenCV exposes. When no
    detector can be built, returns [] and the caller falls back to a
    centered crop. Never raises.
    """
    try:
        import cv2
    except Exception:
        return []
    cap = cv2.VideoCapture(master)
    if not cap.isOpened():
        return []
    face = _load_face_detector(cv2)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    scale = 320.0 / max(1, w)
    t = start
    end_t = end
    xs: list[float] = []
    while t < end_t:
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(t * fps))
        ok, frame = cap.read()
        if not ok:
            break
        if face is not None:
            small = cv2.resize(frame, None, fx=scale, fy=scale,
                               interpolation=cv2.INTER_AREA)
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            faces = face.detectMultiScale(gray, 1.1, 5, minSize=(48, 48))
            if len(faces):
                cx = int((faces[0][0] + faces[0][2] / 2) / scale)
                xs.append(cx)
        t += 1.0
    cap.release()
    return xs
