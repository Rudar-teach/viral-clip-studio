# Viral Clip Studio

Turn one YouTube video into **15–20 captioned vertical (9:16) clips**, publish them on
schedule to YouTube, and get an Instagram bundle for manual posting — all from one local
machine.

## What it does

Given a YouTube URL, the pipeline (all in `backend/`):

1. **downloads** the source video (yt-dlp) — YouTube `watch` / `youtu.be` / `shorts` / `embed` links only
2. **decodes** 16 kHz mono audio and **transcribes** it with local faster-whisper (offline; no audio leaves the machine)
3. **translates the captions to English** (`TRANSLATE_SUBS=en` by default; word-level timing is preserved by re-spread, so captions stay in sync — any target language or `source` works)
4. **scores** the transcript and selects 15–20 non-overlapping 20–45 s segments — LLM-scored if `ANTHROPIC_API_KEY` is set, offline heuristics otherwise
5. per clip: **crops** to 1080×1920 (face-biased by default), **burns viral-style captions** (≤3-word groups, accent word, lower-center ASS subtitles), **renders** H.264 MP4, and generates a WebP cover frame
6. **writes metadata** (title / hashtags / description via LLM or template fallback) and **queues** the batch in `backend/data/queue/`
7. at the scheduled time, a headless `publish` step uploads the clips to YouTube (quota-aware, with retry/backoff) and flips them public at 17:00 (pattern B) or public-inserts them (pattern A)
8. **Instagram**: exports a ready-to-post bundle (MP4s + caption + hashtags + cover) for personal accounts; with a Creator/Business account + Meta token (`IG_ENABLED=1`), publishes **Reels automatically** via the Meta Graph API

**Control surfaces** — the same pipeline, three ways:
- **MCP server** (`.mcp.json` at the repo root): Claude Desktop / Claude Code / any MCP host can call `generate_reels`, `get_pipeline_status`, `list_clips`, `publish_youtube`, `publish_instagram`, `publish_status` directly against your accounts.
- **Web panel**: a local FastAPI app (`viralstudio.app:app`) plus a small Next.js frontend give you a password-protected UI for launching runs and inspecting the queue.
- **CLI**: every step above is also available headlessly (`python -m viralstudio.cli …`), which is what the Task Scheduler entry uses.

## Manga Story → Video mode

Open <http://localhost:3000/manga> (or use the mode switch on the dashboard) to turn uploaded manga panels into a recap video:

1. **Upload** panel images (JPG/PNG/WebP) plus optional narration and background-music audio.
2. **Arrange** scenes in order and set each panel's duration (2/3/4/5/6/8/10-second presets per shot or for all shots, plus custom values), motion (zoom in, zoom out, pan left/right/up/down, or none), zoom/pan amount, focus point, transition into the shot (none, fade, crossfade, fade white, slide left/right/up/down, or zoom), and manual caption. Duplicate Shot, Set Cut at Playhead, undo/redo, and keyboard shortcuts help refine timing.
3. **Preview** the selected panel or the transition at the playhead in the chosen output frame with its caption, then choose narration/music tracks and volumes.
4. **Export** an H.264 MP4 with AAC audio in Vertical 9:16 (1080×1920), Landscape 16:9 (1920×1080), Square 1:1 (1080×1080), or Portrait 4:5 (1080×1350). Scene durations can fit the narration length; captions can be manual, automatic (local faster-whisper transcription of the narration), or off.

Projects, uploaded assets, captions, posters, rendered videos, and the resumable segment cache are stored locally under `backend/data/manga/<project-id>/`. Rendering runs in the background with progress shown in the Export section. Panels render in hardware-aware parallel chunks (bounded NVENC encoding when available, with CPU x264 fallback). If a render is interrupted, unchanged completed panels are reused when it resumes; the finished MP4 can be previewed, downloaded, or saved to a chosen drive and folder (such as C: or D:) from the same page. When the deployed panel connects to the backend on this PC, allow Chrome's local-network access prompt if it appears.

## Install

ffmpeg/ffprobe are already in `backend/bin/` (libass present, `ass` filter verified).

```powershell
cd backend
# create the venv once (Python 3.12):
python -m venv .venv
# install the package in editable mode (pip also creates .venv if you want it managed here):
.venv\Scripts\pip install -e .
# copy the environment template and fill in the values you need:
copy ..\.env.example ..\.env
```

Everything is run from `backend/` with the venv interpreter:

```powershell
cd backend
$env:PYTHONPATH="src"; .venv\Scripts\python -m viralstudio.cli <command>
```

(Use `PYTHONPATH=src` / `$env:PYTHONPATH='src'` when invoking `python -m` directly.)

## YouTube setup — the 5 manual GCP steps

The code cannot do these for you; each is a one-time manual task in the
[Google Cloud Console](https://console.cloud.google.com):

1. **Enable the YouTube Data API v3** — API Services → Library → "YouTube Data API v3" → Enable. (No cost; quota is metered.)
2. **Create an OAuth Desktop client** — API Services → Credentials → + Create Credentials → OAuth client ID → **Desktop app**. Download the JSON and save it as
   `backend/data/youtube/client_secret.json`.
3. **Request a 50k–100k/day quota increase** — Quotas page → YouTube Data API v3 → request an increase from the default 10,000 units/day. A full batch (15–20 inserts × 1600 units each = 24k–32k) needs it; the staged-flip pattern B keeps the 17:00 moment itself cheap, but inserts still count. Approval can take days — start it early.
4. **Run `setup-auth`** — the one-time browser OAuth flow that writes `backend/data/youtube/token.json` (refresh token). After this, publishing is fully headless:
   ```powershell
   .venv\Scripts\python -m viralstudio.cli setup-auth
   ```
5. **Verify the channel** — run a dry publish and/or upload one test clip; confirm it lands on the right channel and that the cover thumbnail (WebP) and metadata show up. `token.json` is channel-scoped, so this also confirms your OAuth grant works against your channel.

## CLI

All commands run from `backend/` (`$env:PYTHONPATH="src"` first):

```powershell
# full pipeline on a source video
.venv\Scripts\python -m viralstudio.cli run <youtube-url> [--limit N] [--dry-run]

# inspect the day's pending batch
.venv\Scripts\python -m viralstudio.cli status [--date YYYY-MM-DD]

# publish the day's pending clips now (dry-run logs calls without hitting the API)
.venv\Scripts\python -m viralstudio.cli publish [--date today] [--dry-run]

# one-time browser OAuth for YouTube (GCP step 4 above)
.venv\Scripts\python -m viralstudio.cli setup-auth

# set the web panel password (writes ADMIN_PASSWORD_HASH into .env)
.venv\Scripts\python -m viralstudio.cli set-password

# register the daily Windows Task Scheduler task (see below)
.venv\Scripts\python -m viralstudio.cli schedule

# generate clips WITHOUT uploading (safe default; publish separately after)
.venv\Scripts\python -m viralstudio.cli run <youtube-url> --stage-only

# resolve your Instagram user id (for IG_PAGE_ID), then publish Reels
.venv\Scripts\python -m viralstudio.cli resolve-ig
.venv\Scripts\python -m viralstudio.cli publish-ig [--dry-run]

# run the MCP server over stdio (launched automatically by MCP clients)
.venv\Scripts\python -m viralstudio.cli mcp-server
```

Typical daily flow: `run <url>` in the morning → clips are rendered and queued →
Task Scheduler publishes them at 17:00.

## MCP server (connect Claude directly to your accounts)

A stdio MCP server is included at `backend/src/viralstudio/mcp_server.py` and
wired into the repo root via `.mcp.json`. Any MCP host (Claude Desktop,
Claude Code, or a custom agent) can then:

- `generate_reels(url, limit?)` — start the pipeline in the background, returns a job id
- `get_pipeline_status(job_id)` — poll until the batch is rendered
- `list_clips(day?)` — read the queued clips (titles, timing, status, video ids)
- `publish_youtube(day?, dry_run?)` — upload / flip the batch (Data API v3)
- `publish_instagram(day?, dry_run?, base_url?)` — Reels flow (Meta Graph, professional accounts)
- `publish_status(day?)` — merged pending + published view

Because the pipeline runs on the shared background JobQueue, the stdio loop
never blocks on a 20–40 min render; a client just polls `get_pipeline_status`.
Credentials come from `.env` and `backend/data/` — the MCP server itself holds
no secrets.

## Web app

Backend (FastAPI + uvicorn, port 8000) and frontend (Next.js, port 3000):

```powershell
# terminal 1 — API
cd backend
$env:PYTHONPATH="src"; .venv\Scripts\uvicorn viralstudio.app:app --host 127.0.0.1 --port 8000

# terminal 2 — UI
cd frontend
npm install   # first time only
npm run dev   # http://localhost:3000
```

Open <http://localhost:3000>; log in with the password from `set-password`.
CORS is locked to `localhost:3000`, and the API serves security headers on every
response. The API has rate limiting and docs (Swagger) disabled — it's for the panel only.

### Frontend build note

The frontend is pinned to **Tailwind CSS 4.1.18** (with `@tailwindcss/postcss`
4.1.18) and builds with the **webpack** compiler (`next build`, no
`--turbopack`). This combination runs on Node 20.16+. Tailwind 4.3.x and
Turbopack both fail on this machine (an ESM `magic-string` load issue and a
Turbopack spawn error, respectively). Do not "upgrade" Tailwind or add
`--turbopack` back without re-testing the build. Production build:

```powershell
cd frontend
npm run build   # must complete with zero errors
```

## Windows Task Scheduler

A ready-made task XML lives at `tasks/viralstudio_publish.xml` — daily at 17:00
(match `PUBLISH_TIME` in `.env` if you change it), with `WakeToRun` and
`StartWhenAvailable` set. Register it (admin terminal):

```powershell
schtasks /Create /TN "ViralStudio Publish" /XML "$PWD\tasks\viralstudio_publish.xml" /F
```

or just run `.venv\Scripts\python -m viralstudio.cli schedule`, which writes the XML
from current settings and registers it for you. Query/remove with:

```powershell
schtasks /Query /TN "ViralStudio Publish" /XML
schtasks /Delete /TN "ViralStudio Publish" /F
```

### Plain-English limitation: the PC must be on (or asleep) at the publish time

The task is **not** a cloud job — it runs on this computer, and only on this
computer. It will only succeed if the PC is powered on at 17:00:
- fully **off / unplugged** → the publish is skipped for that day. The batch stays
  in the pending queue; you can publish it later manually (`cli publish --date <day>`),
  but the 17:00 moment is missed.
- **asleep** → `WakeToRun=true` wakes it from sleep at 17:00, the task runs, and
  everything works as long as there's power and (for the uploads) internet.
- running on **battery** → the task is configured to be stopped by default, so keep
  the PC plugged in for the publish window.

So: leave the PC on (or at least allowed to sleep — not shut down) around 17:00.

### Why Instagram is a manual bundle, not an API

A personal Instagram account has **no content-publishing API** — Instagram only
grants posting access to business/creator accounts via Meta's (long-gone)
publishing APIs, and even then it is gated and unreliable for individuals. So the
pipeline exports `ig_bundle/` (each clip's MP4 + a ready-to-paste caption/hashtag
text file) and you post it by hand in the Instagram app. The batch is sized to be
quickest to post manually; don't build expectations of automation here.

## Layout

```
backend/src/viralstudio/   pipeline, API, CLI, YouTube client (don't hand-edit while work in flight)
backend/data/             queue/, cache/, manga/, youtube/ OAuth files (local state)
out/                      rendered clips + .ass caption files
ig_bundle/                Instagram export (MP4s + caption .txt)
frontend/                 Next.js panel
tasks/                    Task Scheduler XML
docs/                     deployment + performance docs
```
