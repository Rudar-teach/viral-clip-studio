# Performance Report — Viral Clip Studio

> Template. Fill in real numbers after each run; the "expected" column is an
> estimate from code inspection, not a measurement. Anything marked
> **measure after first run** has not yet been observed on this machine.

## Pipeline timings (one `viralstudio run <url>`)

| Stage | What it does | Expected on this PC | Measured |
|---|---|---|---|
| download | yt-dlp fetch of source | scales with source length; ~30–120 s for a typical 10–20 min video on a fast connection | measure after first run |
| audio decode | ffmpeg → 16 kHz mono WAV | ~5–15 s (fast, small output) | measure after first run |
| transcribe | faster-whisper `small` int8 on CPU | roughly 0.2–0.5× real-time audio (i.e. a 15 min audio ≈ 3–8 min); model download on first run adds time | measure after first run |
| scoring | LLM call or offline heuristic | LLM: 20–60 s (one call); heuristic fallback: < 1 s | measure after first run |
| per-clip render ×15–20 | crop + ASS caption burn (libass) + H.264 encode + WebP cover frame | 20–45 s source per clip; CPU encode likely ~10–60 s each; whole stage dominates total wall time | measure after first run |
| metadata ×15–20 | LLM title/hashtags/description (or template) | LLM: a few seconds each, parallelizable; fallback: instant | measure after first run |
| queue write | JSON batch to `data/queue/` | < 1 s | measure after first run |

**Total wall-time target:** a full batch should finish inside an afternoon —
well ahead of the 17:00 publish. First end-to-end run: **measure after first run**
(and watch for the one-off whisper model download).

Note: the `ass` filter is verified present in `backend/bin/ffmpeg` (libass), so
caption burns are a single ffmpeg pass per clip — no re-encode of the captions
stage separately.

## Thumbnail format

- Cover frame is rendered per clip as **WebP** (`-c:v libwebp -quality 85`),
  9:16 aspect, named alongside the clip.
- The WebP is also the file uploaded via `youtube.thumbnails.set` (custom
  thumbnail, 50 quota units) when a thumbnail exists for the clip.
- Expected size class: a few hundred KB per 1080×1920 WebP at q85 —
  **measure after first run** for exact bytes.
- The local web UI serves the same WebP as the clip preview image.

## Web performance targets (local panel, `frontend/` + `backend/`)

| Metric | Target | Why | Status |
|---|---|---|---|
| LCP (Largest Contentful Paint) | < 2.5 s | Local single-user panel; anything slower just feels broken | measure after first run (dev mode `next dev` will be slower than a production build — measure with `next build` before judging) |
| CLS (Cumulative Layout Shift) | < 0.1 | Grid of clip cards with fixed-aspect (9:16) WebP thumbnails; a thumbnail that reflows is the main risk | measure after first run |
| TTFB to API | < 100 ms | Same machine, 127.0.0.1; a slow response here points at uvicorn, not the network | measure after first run |

### Measured: production build sizes (`next build`, webpack, 2026-11-09)

The build itself compiles in ~7 s and is dominated by the shared framework
chunk, which every page loads once:

| Route | Page JS | First-load JS (page + shared) |
|---|---|---|
| `/` (dashboard) | 10.9 kB | 164 kB |
| `/login` | 2.0 kB | 155 kB |
| `/privacy`, `/terms`, `/_not-found` | ~0.1 kB | 103 kB |
| **shared by all pages** | | **103 kB** (46.3 + 54.2 kB chunks) |

103 kB of shared JS for React 19 + Framer Motion + Next 15 is expected;
the app-specific payload on the dashboard is ~11 kB. Fonts are
self-hosted (`@fontsource/inter` 400/600 only, ~20–40 kB total across both
weights). No third-party runtime scripts are loaded.

### Measured: publish dry-run

`viralstudio publish --date today --dry-run` on a 2-clip fixture batch
completed in **< 1 s** with zero YouTube API calls and zero credential
reads (the dry-run path was made credential-free). Results file written to
`data/queue/published/results_<date>.json`. Live-publish wall time still
**measure after first run** (depends on bandwidth + quota).

## Publish step (`viralstudio publish`)

- Pattern B (default, staged-flip): 15–20 `videos.update` private→public calls
  spaced `PUBLISH_SPACE_S` (6 s) apart ≈ **90–120 s** total, plus retries with
  exponential backoff on quotaExceeded/rateLimit/5xx.
- Pattern A (burst): 15–20 resumable `videos.insert` uploads — upload time is
  dominated by outbound bandwidth (each clip is a 20–45 s 1080×1920 H.264,
  expected single-digit MB).
- Both: **measure after first live run** (start with `--dry-run`, which logs
  the intended calls without touching the API).

## How to fill this in

After the first real run:
1. time each `run` stage (add `time` around stages or read the progress log lines),
2. run Lighthouse on the local panel (production build) for LCP/CLS,
3. note the WebP byte sizes of the first batch's cover frames,
4. record the publish wall time and how many retries happened.

Keep this file updated with a dated "Measured" column so regressions are
visible (e.g. a whisper model size bump in `WHISPER_MODEL`).
