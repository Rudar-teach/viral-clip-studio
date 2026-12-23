# Viral Studio — 10 Feature Groups: Implementation Plan

## What we're building

Ten feature groups that turn the app from "it works" into a real editing workstation:
batch actions, progress/toasts, clip preview, search/filter, drag reorder, templates,
keyboard shortcuts, settings, analytics charts, and undo.

## Phase 1 — Foundation (backend endpoints + shared frontend state)

### 1.1 Backend: settings + templates endpoints
- `GET/PATCH /api/settings` — JSON blob stored in `data/settings.json` (defaults: reel_count=15, publish_time="17:00", resolution="1080p", style_mix={})
- `GET/POST /api/templates` — caption templates (name, pattern with {hook} {takeaway} slots)
- `GET/POST /api/style-presets` — style mix presets (name, weights for question/number/bold/refresh)
- `DELETE /api/templates/{id}`, `DELETE /api/style-presets/{id}`
- All stored in `data/settings.json` alongside the settings blob

### 1.2 Backend: batch operations endpoints
- `POST /api/batches/{batch_id}/clips/bulk-delete` — body: `{clip_ids: string[]}`; marks clips deleted (soft delete with `deleted_at` field); batch save
- `POST /api/batches/{batch_id}/clips/bulk-reroll` — body: `{clip_ids: string[], style: string}`; queues reroll for each clip sequentially (reuses existing `clip_ops.reroll`)
- `POST /api/batches/{batch_id}/clips/{clip_id}/copy-caption` — returns `{title, description, hashtags}` as plain text (the existing edit endpoint already returns this; this is a convenience wrapper)
- `PATCH /api/batches/{batch_id}/clips/{clip_id}/order` — body: `{order: number}` to set a clip's `sort_order` for drag reorder

### 1.3 Backend: undo log
- `POST /api/undo` — body: `{action: string, payload: any}`; stores the last 20 actions in `data/undo_log.json`
- `POST /api/undo/last` — reverses the most recent action and returns the restored state

### 1.4 Backend: processing log
- Jobs already track `progress: string[]` — expose it as a streaming endpoint:
  - `GET /api/jobs/{job_id}/log` — returns `{lines: string[], done: boolean}` polling the job's progress array
  - The pipeline already appends lines; we just need the endpoint

## Phase 2 — Frontend: core interaction improvements

### 2.1 ClipCard: select mode + checkbox
- Add `selected` prop + `onToggleSelect` callback
- Checkbox in top-left corner, appears when select mode is active
- Visual state: selected = cyan border, unselected = normal
- ClipGrid gains `selectMode` boolean + `selectedIds: Set<string>` state
- ClipGrid passes `selected` + `onToggleSelect` to each ClipCard

### 2.2 ClipGrid: bulk action bar
- Fixed bar that appears when ≥1 clip is selected
- Actions: Delete selected, Reroll selected (with style dropdown), Copy captions (copies all to clipboard as formatted text), Export selected (zip download — deferred to Phase 3)
- Bar slides in from top with framer-motion `AnimatePresence`

### 2.3 ClipCard: copy caption button
- Small clipboard icon button next to "edit"
- Copies `title\n\ndescription\n\n#hashtag1 #hashtag2` to navigator.clipboard
- Toast confirms "Caption copied"

### 2.4 Toast system
- New `ToastProvider` context + `useToast()` hook
- Position: bottom-right, stack up to 4
- Types: success (green), info (cyan), error (red), warn (orange)
- Auto-dismiss after 4s, manual dismiss with X
- Used everywhere: copy success, batch complete, publish complete, errors

### 2.5 Processing log panel
- New `<ProcessingLog>` component, collapsible
- Polls `GET /api/jobs/{job_id}/log` every 1s while job is running
- Shows last 50 lines in a monospace scrollable box
- Appears below PipelineProgress when a job is active

## Phase 3 — Search, filter, sort, preview

### 3.1 ClipGrid: search + filter + sort bar
- New `<ClipToolbar>` component above the grid:
  - Search input: filters clips whose title/description/hashtags contain the query
  - Score filter: dropdown "All / 7+ / 8+ / 9+"
  - Style filter: dropdown "All / Question / Number / Bold / Listicle / Hook"
  - Sort: dropdown "Score ↓ / Duration ↓ / Position in video ↑ / Title A→Z"
- All filters are client-side (clip data is already in memory)
- Filtered count shown: "Showing 8 of 15 reels"

### 3.2 ClipCard: waveform preview
- On render, the pipeline already extracts audio; we add a tiny waveform
  using the Web Audio API + the clip's MP4 (decode just the audio track)
- Fallback: if audio decode fails, show a flat bar (graceful degradation)
- Waveform height: 20px, cyan tint, rendered on a `<canvas>` in the card footer

### 3.3 Clip preview overlay
- Clicking a clip already toggles video playback inline
- Enhance: show a full-screen overlay with the video centered + keyboard shortcuts (Space to pause, Esc to close)
- This is mostly a CSS/JS enhancement to the existing inline play

## Phase 4 — Drag reorder + calendar drag

### 4.1 ClipGrid: drag-to-reorder
- Use `@dnd-kit/core` (lightweight, accessible) for drag-and-drop
- Drag handle appears on hover (grip icon)
- On drop: call `PATCH /api/batches/{batch_id}/clips/{clip_id}/order`
- Visual: drag shadow, placeholder gap, smooth transition on drop
- Reorder affects publish order (the calendar reads clips in `sort_order`)

### 4.2 PostCalendar: drag-to-assign
- Each calendar slot is a draggable chip
- Drop zone on each clip card (when a slot is being dragged)
- Visual feedback: clip card highlights cyan when a slot hovers over it
- On drop: updates the clip's `post_at` via the existing schedule endpoint

## Phase 5 — Templates + settings

### 5.1 Caption templates
- New `<TemplateManager>` component (modal)
- List existing templates with edit/delete
- Add new: name + pattern textarea (supports {hook}, {takeaway}, {hashtags} placeholders)
- Apply button on each clip card: "Use template →" dropdown
- Applied template fills title/description/hashtags in the editor

### 5.2 Style presets
- New `<StylePresetManager>` component (modal)
- Sliders for each style type (question %, number %, bold %, listicle %, hook %) — total always 100%
- Save as preset with a name
- "Use preset" dropdown in the URL input area (applies to next run)
- Stored in settings blob

### 5.3 Settings page (`/settings`)
- New page with sections:
  - Defaults: reel count, publish time, resolution
  - Caption templates (list + manage)
  - Style presets (list + manage)
  - API keys: YouTube, Instagram (stored encrypted in settings, passed to env at startup — or just stored in settings.json for local use)
  - About: version, data folder path
- Settings are loaded on mount and saved via the API

## Phase 6 — Keyboard shortcuts + polish

### 6.1 Keyboard shortcut system
- New `useKeyboardShortcuts()` hook
- Context-aware:
  - Grid view: ←/→ navigate clips, Space preview, E edit, D delete (with confirm), R reroll
  - Editor open: S save, Esc close, Tab next field
  - Calendar: ←/→ move selected slot by 1 hour
- Shortcut help overlay: press `?` to see all shortcuts
- Visual: subtle key icon badges on buttons that have shortcuts

### 6.2 Performance charts
- Replace the table in PerformancePanel with a `<LineChart>` (recharts, already a dependency)
- One line per reel: views over time
- Top 3 performers get a gold border in the clip grid (persistent highlight)
- A/B comparison: if a clip was rerolled, show both versions' stats on the same chart

## Phase 7 — Undo / action log

### 7.1 Action log
- New `<ActionLog>` component (slide-in panel, right side)
- Shows last 10 actions with timestamps
- Each action has an "Undo" button
- Actions tracked: delete clip, reroll clip, edit clip, reorder clip, delete template, etc.
- Undo reverses the action (e.g., restore a deleted clip, revert a reroll)

## File changes summary

### Backend (new endpoints in `routes.py`)
- `GET/PATCH /api/settings`
- `GET/POST /api/templates`, `DELETE /api/templates/{id}`
- `GET/POST /api/style-presets`, `DELETE /api/style-presets/{id}`
- `POST /api/batches/{id}/clips/bulk-delete`
- `POST /api/batches/{id}/clips/bulk-reroll`
- `POST /api/batches/{id}/clips/{id}/copy-caption`
- `PATCH /api/batches/{id}/clips/{id}/order`
- `POST /api/undo`, `POST /api/undo/last`
- `GET /api/jobs/{id}/log`

### Backend (new modules)
- `backend/src/viralstudio/settings.py` — settings + templates + presets storage
- `backend/src/viralstudio/undo.py` — undo log with reverse actions

### Frontend (new components)
- `frontend/src/components/toast-provider.tsx` — toast context + hook
- `frontend/src/components/toast.tsx` — toast item component
- `frontend/src/components/clip-toolbar.tsx` — search/filter/sort bar
- `frontend/src/components/bulk-action-bar.tsx` — selected-clips action bar
- `frontend/src/components/processing-log.tsx` — collapsible log panel
- `frontend/src/components/template-manager.tsx` — caption template CRUD modal
- `frontend/src/components/style-preset-manager.tsx` — style preset CRUD modal
- `frontend/src/components/action-log.tsx` — undo history panel
- `frontend/src/components/settings-page.tsx` — settings page content
- `frontend/src/app/settings/page.tsx` — settings route
- `frontend/src/hooks/use-keyboard-shortcuts.ts` — shortcut system

### Frontend (modified components)
- `clip-card.tsx` — select checkbox, copy caption button, waveform canvas, drag handle, gold border for top performers
- `clip-grid.tsx` — select mode, bulk actions, drag reorder, toolbar, filtered rendering
- `page.tsx` — wire up all new components, toast provider wrapper
- `api.ts` — add new API methods
- `clip-editor.tsx` — template apply dropdown
- `performance-panel.tsx` — replace table with line charts

### Frontend (new dependency)
- `@dnd-kit/core` + `@dnd-kit/sortable` — drag and drop
- `recharts` — charts (likely already in package.json)

## Build order (incremental, each phase is shippable)

1. Phase 1 (backend endpoints) — no UI change, all new routes
2. Phase 2 (batch actions + toasts + log) — immediate usability win
3. Phase 3 (search/filter + waveform) — makes 15+ clip grids manageable
4. Phase 4 (drag reorder + calendar drag) — workflow polish
5. Phase 5 (templates + settings) — power user features
6. Phase 6 (keyboard shortcuts + charts) — pro feel
7. Phase 7 (undo log) — safety net

Each phase is independently testable and usable.
