/**
 * Thin API client for the backend.
 */
import { getApiBase } from "./api-base";

export { getApiBase } from "./api-base";

export class AuthError extends Error {}

const AUTH_TOKEN_KEY = "vs_auth_token";

function authToken(): string {
  return typeof localStorage !== "undefined" ? localStorage.getItem(AUTH_TOKEN_KEY) ?? "" : "";
}

function setAuthToken(t: string | null): void {
  if (typeof localStorage === "undefined") return;
  if (t) localStorage.setItem(AUTH_TOKEN_KEY, t);
  else localStorage.removeItem(AUTH_TOKEN_KEY);
}

type AddressSpaceRequestInit = RequestInit & {
  targetAddressSpace?: "loopback" | "local" | "public";
};

/**
 * Fetch the backend with Chrome Local Network Access declared up front.
 * Without targetAddressSpace, the public Vercel page is blocked before the
 * request reaches the loopback/private backend, so CORS/PNA headers alone
 * cannot help. Chrome may ask the user to allow local-network access once.
 */
function fetchApi(input: string, init: RequestInit = {}): Promise<Response> {
  let targetAddressSpace: AddressSpaceRequestInit["targetAddressSpace"];
  try {
    const host = new URL(input).hostname.toLowerCase();
    const parts = host.split(".").map(Number);
    if (host === "localhost" || host.endsWith(".localhost") || host === "127.0.0.1" || host === "::1") {
      targetAddressSpace = "loopback";
    } else if (parts.length === 4 && (parts[0] === 10 || (parts[0] === 192 && parts[1] === 168) || (parts[0] === 172 && parts[1] >= 16 && parts[1] <= 31))) {
      targetAddressSpace = "local";
    }
  } catch {
    /* Relative or malformed URL: let fetch report it as before. */
  }
  return fetch(input, {
    ...init,
    ...(targetAddressSpace ? { targetAddressSpace } : {}),
  } as AddressSpaceRequestInit);
}

/**
 * Passwordless session. The loopback backend mints a signed token with no
 * password step; we cache it locally and re-mint on a 401 so the dashboard
 * always opens straight to the user page.
 */
let refreshing: Promise<void> | null = null;
async function ensureAuth(force = false): Promise<void> {
  if (authToken() && !force) return;
  if (refreshing && !force) return refreshing;
  refreshing = (async () => {
    try {
      const base = getApiBase();
      const res = await fetchApi(`${base}/api/auth/auto-token`, {
        credentials: "include",
        cache: "no-store",
      });
      if (res.ok) {
        const data = await res.json().catch(() => null);
        if (data?.token) setAuthToken(data.token);
      }
    } catch {
      /* offline / wrong host: leave it, the next call will retry */
    } finally {
      refreshing = null;
    }
  })();
  const p = refreshing;
  await p;
}

async function doFetch(path: string, init: RequestInit): Promise<Response> {
  const base = getApiBase();
  return fetchApi(`${base}${path}`, {
    ...init,
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      // Bearer token for cross-origin sessions (the deployed panel: the
      // SameSite cookie can't ride a cross-site fetch, but the same signed
      // token sent in a header authenticates identically).
      ...(authToken() ? { Authorization: `Bearer ${authToken()}` } : {}),
      ...(init.headers ?? {}),
    },
    cache: "no-store",
  });
}

async function req<T>(path: string, init: RequestInit = {}): Promise<T> {
  await ensureAuth();
  let res = await doFetch(path, init);
  if (res.status === 401) {
    // Stale/expired token: re-mint once and retry the same request.
    await ensureAuth(true);
    res = await doFetch(path, init);
  }
  if (res.status === 401) throw new AuthError("not authenticated");
  if (!res.ok) {
    const body = await res.text().catch(() => "");
    throw new Error(`API ${res.status}: ${body || res.statusText}`);
  }
  return res.json() as Promise<T>;
}

async function reqForm<T>(path: string, form: FormData): Promise<T> {
  await ensureAuth();
  const send = () => fetchApi(`${getApiBase()}${path}`, {
    method: "POST",
    body: form,
    credentials: "include",
    headers: authToken() ? { Authorization: `Bearer ${authToken()}` } : {},
    cache: "no-store",
  });
  let res = await send();
  if (res.status === 401) {
    await ensureAuth(true);
    res = await send();
  }
  if (!res.ok) {
    const body = await res.text().catch(() => "");
    throw new Error(`API ${res.status}: ${body || res.statusText}`);
  }
  return res.json() as Promise<T>;
}

async function reqBlob(path: string): Promise<Blob> {
  await ensureAuth();
  const send = () => fetchApi(`${getApiBase()}${path}`, {
    credentials: "include",
    headers: authToken() ? { Authorization: `Bearer ${authToken()}` } : {},
    cache: "no-store",
  });
  let res = await send();
  if (res.status === 401) {
    await ensureAuth(true);
    res = await send();
  }
  if (!res.ok) {
    const body = await res.text().catch(() => "");
    throw new Error(`API ${res.status}: ${body || res.statusText}`);
  }
  return res.blob();
}

// ------------------------------------------------------------------ shape
export interface Job {
  id: string;
  url: string;
  status: "queued" | "running" | "done" | "error";
  stage: string;
  progress: string[];
  result: { count: number; pending_file: string; ig_bundle: string | null } | null;
  error: string;
  started_at: number;
  finished_at: number | null;
}

export interface Clip {
  id: string;
  file?: string;
  thumb?: string;
  title?: string;
  description?: string;
  hashtags?: string[];
  start?: number;
  end?: number;
  hook?: string;
  why?: string;
  crop_risk?: "low" | "med" | "high";
  score?: number;
  status?: string;
  video_id?: string;
  pinned?: boolean;
  post_at?: string | null;
  deleted_at?: string | null;
  selected?: boolean;       // Phase 1: batch select
  sort_order?: number;      // Phase 3: drag reorder
}

export interface Batch {
  batch_id: string;
  date: string;
  source_url: string;
  source_title: string;
  language: string;
  publish_time: string;
  publish_pattern: "A" | "B";
  ig_bundle: string | null;
  video_id?: string;
  duration?: number;
  clips: Clip[];
}

export interface ClipsResponse {
  date: string | null;
  batch: Batch | null;
}

export interface PublishResultItem { index?: number; video_id?: string; status?: string; }
export interface PublishResult { date: string; pattern: string; dry_run: boolean; results: PublishResultItem[]; }

export interface BatchSummary {
  batch_id: string; date: string; source_url: string; source_title: string;
  publish_time: string; clips: number; statuses: Record<string, number>; updated?: string | null;
}

export interface PerformanceRow {
  clip_id: string; title: string; platform: string; video_id: string;
  status: string; views?: number; likes?: number; comments?: number;
  watch_time_s?: number; ctr?: number; score?: number; learned?: boolean;
}

// ------------------------------------------------------------------- manga
export type MangaMotion =
  | "none" | "zoom_in" | "zoom_out"
  | "pan_left" | "pan_right" | "pan_up" | "pan_down";
export type MangaTransition =
  | "none" | "fade" | "crossfade" | "fade_white"
  | "slide_left" | "slide_right" | "slide_up" | "slide_down" | "zoom";
export type MangaOutputFormat = "9:16" | "16:9" | "1:1" | "4:5";

export interface MangaAsset {
  id: string;
  kind: "image" | "audio";
  filename: string;
  stored_name: string;
  content_type: string;
  size: number;
  width: number | null;
  height: number | null;
  duration: number | null;
  created_at: number;
}

export interface MangaScene {
  id: string;
  asset_id: string;
  duration: number;
  motion: MangaMotion;
  zoom_amount: number;
  caption: string;
  transition: MangaTransition;
  focus_x: number;
  focus_y: number;
  page_number?: number;
}

export interface MangaSettings {
  captions_mode: "manual" | "auto" | "none";
  fit_to_audio: boolean;
  narration_asset_id: string | null;
  music_asset_id: string | null;
  narration_volume: number;
  music_volume: number;
  fps: number;
  output_format: MangaOutputFormat;
}

export interface MangaRender {
  status: "idle" | "queued" | "running" | "done" | "error";
  stage: string;
  progress: number;
  error: string;
  duration: number | null;
  finished_at: number | null;
  output_format?: MangaOutputFormat | null;
  width?: number | null;
  height?: number | null;
  cached_segments?: number;
  total_segments?: number;
}

export interface MangaProject {
  id: string;
  title: string;
  created_at: number;
  updated_at: number;
  assets: MangaAsset[];
  scenes: MangaScene[];
  settings: MangaSettings;
  render: MangaRender;
}

export interface MangaSaveDrive {
  path: string;
  label: string;
  free_bytes: number | null;
  total_bytes: number | null;
}

export interface MangaSaveLocation {
  directory: string;
  parent: string | null;
  drives: MangaSaveDrive[];
  folders: Array<{ name: string; path: string }>;
  truncated: boolean;
}

export interface MangaSavedOutput {
  path: string;
  directory: string;
  filename: string;
  size: number;
}

// ------------------------------------------------------------------- image generation
export interface ImageGenReference {
  id: string;
  name: string;
  path: string;
  size: number;
  width?: number | null;
  height?: number | null;
  created_at: number;
}

export interface ImageGenItem {
  page_number: number;
  prompt: string;
  status: "pending" | "running" | "done" | "error";
  filename: string;
  path: string;
  source: "generated" | "existing";
  error: string;
  generation_seconds: number | null;
  load_seconds: number | null;
  seed: number | null;
  device: string;
  reference_ids: string[];
  updated_at: number;
  width?: number | null;
  height?: number | null;
}

export interface ImageGenJob {
  status: "idle" | "queued" | "running" | "done" | "error" | "cancelled";
  stage: string;
  current_page: number | null;
  completed: number;
  failed: number;
  total: number;
  started_at: number | null;
  finished_at: number | null;
  error: string;
  first_image_load_seconds: number | null;
  average_generation_seconds: number | null;
}

export interface ImageGenState {
  id: string;
  created_at: number;
  updated_at: number;
  output_directory: string;
  preset: string;
  reference_mode: "none" | "controlnet";
  reference_images: ImageGenReference[];
  control_net_model: string;
  items: ImageGenItem[];
  job: ImageGenJob;
  manga_imports: Record<string, { manga_project_id: string; asset_id: string; scene_caption: string; replaced: boolean; updated_at: number }>;
}

export interface ImageGenComfyStatus {
  comfy_url: string;
  comfy_running: boolean;
  port_open: boolean;
  comfy_root: string;
  comfy_version: string;
  device: string;
  gpu_name: string;
  free_vram_gb: number | null;
  checkpoints: string[];
  presets: Record<string, { id: string; label: string; checkpoint: string; width: number; height: number; steps: number; cfg: number; sampler: string; scheduler: string; free_vram_gb: number }>;
  available_presets: string[];
  default_output_directory: string;
  setup_requirements: Record<string, { name: string; official_url: string; size_bytes?: number; size_label?: string; license: string; license_url?: string; notes?: string; install_to?: string }>;
  blockers: string[];
  ready: boolean;
}

export interface ImageGenStatus {
  comfy: ImageGenComfyStatus;
  state: ImageGenState;
  reference_requirements: {
    nodes: string[];
    weights: string[];
    official_url: string;
    model_url: string;
    clip_url: string;
    license: string;
    notes: string;
  };
}

// ------------------------------------------------------------------- voice
export type VoicePageStatus =
  | "pending" | "queued" | "running" | "done" | "error" | "stale";
export type VoiceJobStatus =
  | "idle" | "queued" | "running" | "paused" | "cancelled" | "done" | "error";
export type VoiceGenerationMode = "sample" | "selected" | "all" | "retry_failed";

export interface VoiceSettings {
  voice_description: string;
  gap_seconds: number;
  output_directory: string;
  model_id: string;
}

export interface VoicePage {
  id: string;
  page_number: number;
  original_text: string;
  spoken_text: string;
  status: VoicePageStatus;
  audio_path: string | null;
  audio_filename: string | null;
  duration: number | null;
  sample_rate: number | null;
  error: string;
  attempts: number;
  generated_at: number | null;
  generated_voice_description: string | null;
}

export interface VoiceJob {
  status: VoiceJobStatus;
  mode: VoiceGenerationMode | null;
  page_ids: string[];
  current_page_id: string | null;
  completed: number;
  failed: number;
  total: number;
  stage: string;
  error: string;
  combined_error: string;
  pause_requested: boolean;
  cancel_requested: boolean;
  started_at: number | null;
  finished_at: number | null;
  heartbeat_at: number | null;
  device: string;
  device_name: string;
}

export interface VoiceCombined {
  audio_path: string;
  audio_filename: string;
  timing_path: string;
  timing_filename: string;
  total_duration: number;
  page_ids: string[];
  created_at: number;
  stale: boolean;
}

export interface VoiceProject {
  id: string;
  title: string;
  script: string;
  created_at: number;
  updated_at: number;
  settings: VoiceSettings;
  pages: VoicePage[];
  job: VoiceJob;
  combined: VoiceCombined | null;
}

export interface VoiceProjectSummary {
  id: string;
  title: string;
  created_at: number;
  updated_at: number;
  page_count: number;
  done_count: number;
  failed_count: number;
  job: VoiceJob;
  settings: VoiceSettings;
}

export interface VoiceCreateProjectInput {
  title?: string;
  script?: string;
  voice_description?: string;
  gap_seconds?: number;
  output_directory?: string;
}

export interface VoiceUpdateProjectInput {
  title?: string;
  script?: string;
  settings?: Partial<Pick<VoiceSettings, "voice_description" | "gap_seconds" | "output_directory">>;
}

export interface VoiceUseInMangaResult {
  asset: MangaAsset;
  project: MangaProject;
  combined: VoiceCombined;
}

/** Older projects may lack zoom fields or carry legacy pan/static motion. */
function normalizeMangaProject(project: MangaProject): MangaProject {
  const clamp01 = (v: unknown) =>
    typeof v === "number" && Number.isFinite(v) ? Math.min(1, Math.max(0, v)) : 0.5;
  return {
    ...project,
    settings: {
      captions_mode: project.settings?.captions_mode ?? "manual",
      fit_to_audio: project.settings?.fit_to_audio ?? true,
      narration_asset_id: project.settings?.narration_asset_id ?? null,
      music_asset_id: project.settings?.music_asset_id ?? null,
      narration_volume: project.settings?.narration_volume ?? 1,
      music_volume: project.settings?.music_volume ?? 0.18,
      fps: project.settings?.fps ?? 30,
      output_format: (["9:16", "16:9", "1:1", "4:5"] as const).includes(
        project.settings?.output_format as MangaOutputFormat,
      ) ? project.settings.output_format : "9:16",
    },
    scenes: (project.scenes ?? []).map((scene) => ({
      ...scene,
      motion: (["none", "zoom_in", "zoom_out", "pan_left", "pan_right", "pan_up", "pan_down"] as const).includes(scene.motion as MangaMotion) ? scene.motion : "none",
      transition: (["none", "fade", "crossfade", "fade_white", "slide_left", "slide_right", "slide_up", "slide_down", "zoom"] as const).includes(scene.transition as MangaTransition) ? scene.transition : "fade",
      zoom_amount:
        typeof scene.zoom_amount === "number" && Number.isFinite(scene.zoom_amount)
          ? Math.min(0.3, Math.max(0, scene.zoom_amount))
          : 0.1,
      focus_x: clamp01(scene.focus_x),
      focus_y: clamp01(scene.focus_y),
    })),
  };
}

// ---------------------------------------------------------------- settings
export interface Settings {
  reel_count: number;
  publish_time: string;
  resolution: string;
  style_mix?: Record<string, number>;
  templates?: unknown[];
  style_presets?: unknown[];
  ig?: { caption_template?: string };
  meta_app?: { client_id?: string; client_secret?: string };
  [k: string]: unknown;
}

// ----------------------------------------------------------------- calls
export const api = {
  health: () => req<{ ok: boolean }>("/api/health"),
  logout: () => req("/api/auth/logout", { method: "POST" }),

  // run
  run: (url: string, limit?: number) => req<{ job_id: string }>("/api/run", {
    method: "POST", body: JSON.stringify({ url, limit: limit ?? undefined }),
  }),
  jobs: () => req<Job[]>("/api/jobs"),
  job: (id: string) => req<Job>(`/api/jobs/${id}`),
  jobLog: (id: string) => req<{ lines: string[]; done: boolean }>(`/api/jobs/${id}/log`),

  // clips
  clips: (day = "today", batchId?: string | null) =>
    req<ClipsResponse>(`/api/clips?date=${day}${batchId ? `&batch=${batchId}` : ""}`),
  clipFileUrl: (id: string, batch?: string) =>
    `${getApiBase()}/api/clips/${id}/file${batch ? `?batch=${batch}` : ""}`,
  clipThumbUrl: (id: string, batch?: string) =>
    `${getApiBase()}/api/clips/${id}/thumb${batch ? `?batch=${batch}` : ""}`,

  // Save all reels of a batch to the device (ZIP: mp4 + thumb + srt +
  // captions + manifest). Returns a blob so the browser can save it.
  async exportBatchZip(batchId: string): Promise<Blob> {
    const res = await fetchApi(`${getApiBase()}/api/batches/${batchId}/export`, {
      credentials: "include",
      headers: authToken() ? { Authorization: `Bearer ${authToken()}` } : {},
      cache: "no-store",
    });
    if (!res.ok) {
      const body = await res.text().catch(() => "");
      throw new Error(`Export failed ${res.status}: ${body || res.statusText}`);
    }
    const blob = await res.blob();
    const m = res.headers.get("Content-Disposition")?.match(/filename="([^"]+)"/);
    ;(blob as Blob & { name?: string }).name = m ? m[1] : `reels_${batchId}.zip`;
    return blob;
  },

  // multi
  batches: (day = "today") =>
    req<{ day: string; batches: BatchSummary[] }>(`/api/batches?day=${day}`),
  runMulti: (items: { url: string; limit?: number }[]) =>
    req<{ job_ids: string[]; jobs: Job[]; skipped: string[] }>("/api/run-multi", {
      method: "POST", body: JSON.stringify({ items }),
    }),

  // heat / pins
  heat: (videoId: string) => req<{
    video_id: string; heat: { start: number; end: number; score: number }[];
    pins: { start: number; end: number; label: string }[];
    skips: { start: number; end: number; label: string }[];
    applied: Record<string, number>;
  }>(`/api/heat/${videoId}`),
  setPins: (videoId: string, pins: { start: number; end: number; label: string }[],
            skips: { start: number; end: number; label: string }[]) =>
    req<{ pins: number; skips: number }>("/api/video/" + videoId + "/pins", {
      method: "POST", body: JSON.stringify({ video_id: videoId, pins, skips }),
    }),

  // per-clip ops
  reroll: (batchId: string, clipId: string, style: string) =>
    req<{ title: string; description: string; hashtags: string[] }>(
      `/api/batches/${batchId}/clips/${clipId}/reroll?style=${style}`,
      { method: "POST" },
    ),
  editClip: (batchId: string, clipId: string,
             body: Partial<{ title: string; description: string; hashtags: string[];
                             start: number; end: number }>) =>
    req<{ clip: Clip }>("/api/batches/" + batchId + "/clips/" + clipId, {
      method: "PATCH", body: JSON.stringify(body),
    }),
  copyCaption: (batchId: string, clipId: string) =>
    req<{ text: string }>(`/api/batches/${batchId}/clips/${clipId}/copy-caption`),

  // bulk
  bulkDelete: (batchId: string, clipIds: string[]) =>
    req<{ deleted: number }>(`/api/batches/${batchId}/clips/bulk-delete`, {
      method: "POST", body: JSON.stringify({ clip_ids: clipIds }),
    }),
  bulkReroll: (batchId: string, body: { clip_ids: string[]; style: string }) =>
    req<{ results: Array<{ id: string; ok: boolean }> }>(`/api/batches/${batchId}/clips/bulk-reroll`, {
      method: "POST", body: JSON.stringify(body),
    }),

  // order
  setClipOrder: (batchId: string, clipId: string, order: number) =>
    req<{ ok: boolean }>(`/api/batches/${batchId}/clips/${clipId}/order`, {
      method: "PATCH", body: JSON.stringify({ order }),
    }),

  // schedule
  setSchedule: (batchId: string, schedule: Record<string, string>) =>
    req<{ scheduled: number }>("/api/batches/" + batchId + "/schedule", {
      method: "POST", body: JSON.stringify({ schedule }),
    }),

  // publish
  publish: (date: string, dry_run: boolean) => req<PublishResult>("/api/publish", {
    method: "POST", body: JSON.stringify({ date, dry_run }),
  }),
  publishIg: (date: string, dry_run: boolean, baseUrl: string,
              captionTemplate?: string) =>
    req<PublishResult & { template?: string }>("/api/publish/instagram", {
      method: "POST",
      body: JSON.stringify({
        date, dry_run, base_url: baseUrl,
        ...(captionTemplate !== undefined ? { caption_template: captionTemplate } : {}),
      }),
    }),

  // instagram auth (panel-saved credentials)
  igAuth: () => req<{
    configured: boolean;
    pages: Array<{ page_id: string; page_name: string; ig_user_id: string;
                   ig_username: string | null; ig_followers: number | null }>;
    selected_page_id: string;
    ig_user_id: string;
    updated_at: number | null;
  }>("/api/ig/auth"),
  igAuthSaveToken: (token: string) => req<{ configured: boolean }>(
    "/api/ig/auth/token",
    { method: "POST", body: JSON.stringify({ token }) },
  ),
  /** Meta's official "sign in" URL (log in with your Instagram ID). */
  igSignIn: () => req<{ url: string | null; configured: boolean }>("/api/ig/auth/signin"),
  /** Upload ONE reel - the live one-by-one progress uses this. */
  igPublishClip: (batchId: string, clipId: string, baseUrl: string,
                   captionTemplate?: string) =>
    req<{ clip_id: string; index: number; status: string; reel_id?: string }>(
      `/api/ig/publish/clip?batch_id=${batchId}&clip_id=${clipId}`,
      { method: "POST", body: JSON.stringify({ base_url: baseUrl,
          ...(captionTemplate !== undefined ? { caption_template: captionTemplate } : {}) }),
      },
    ),
  igAuthSelectPage: (pageId: string) => req<{ configured: boolean }>(
    "/api/ig/auth/page",
    { method: "POST", body: JSON.stringify({ page_id: pageId }) },
  ),
  igAuthClear: () => req<{ configured: boolean }>("/api/ig/auth/clear", { method: "POST" }),

  // performance
  performance: (batchId: string, refresh?: boolean) =>
    req<{ clips: PerformanceRow[]; updated_at: string | null; note: string }>(
      `/api/batches/${batchId}/performance${refresh ? "?refresh=1" : ""}`,
    ),

  // trends
  trends: (geo = "US", apply?: string) =>
    req<{ geo: string; trends: { id: string; title: string; related: string[] }[];
          pinned: string[]; applied?: string }>(
      `/api/trends?geo=${geo}${apply ? `&apply=${encodeURIComponent(apply)}` : ""}`,
    ),

  // settings
  getSettings: () => req<Settings>("/api/settings"),
  patchSettings: (partial: Partial<Settings>) =>
    req<Settings>("/api/settings", {
      method: "PATCH", body: JSON.stringify(partial),
    }),

  /** The saved Instagram caption template ('' when none). */
  igCaptionTemplate: async () => (await api.getSettings()).ig?.caption_template ?? "",

  // video download page
  dlQualities: (url: string) =>
    req<{ video_id: string; title: string; duration: number; uploader: string;
          heights: number[];
          tiers: Array<{ key: string; label: string; available: boolean; size_mb?: number }> }>(
      "/api/download/qualities?" + new URLSearchParams({ url }),
    ),
  dlStart: (url: string, tier: string) =>
    req<{ job_id: string }>("/api/download/start", {
      method: "POST", body: JSON.stringify({ url, tier }),
    }),
  dlStatus: (id: string) =>
    req<{ id: string; status: string; progress: number; filename: string; error: string }>(
      `/api/download/${id}`,
    ),
  /** Fetch the finished download as a Blob (same pattern as the ZIP export). */
  dlFile: async (id: string): Promise<Blob> => {
    const base = getApiBase();
    const res = await fetchApi(`${base}/api/download/${id}/file`, {
      credentials: "include",
      headers: authToken() ? { Authorization: `Bearer ${authToken()}` } : {},
      cache: "no-store",
    });
    if (!res.ok) throw new Error(`Download file not ready (${res.status})`);
    return res.blob();
  },

  // templates
  listTemplates: () =>
    req<{ templates: Array<{ id: string; name: string; pattern: string }> }>("/api/templates"),
  createTemplate: (name: string, pattern: string) =>
    req<{ id: string; name: string; pattern: string }>("/api/templates", {
      method: "POST", body: JSON.stringify({ name, pattern }),
    }),
  deleteTemplate: (id: string) =>
    req<{ deleted: boolean }>(`/api/templates/${id}`, { method: "DELETE" }),

  // style presets
  listStylePresets: () =>
    req<{ presets: Array<{ id: string; name: string; weights: Record<string, number> }> }>("/api/style-presets"),
  createStylePreset: (name: string, weights: Record<string, number>) =>
    req<{ id: string; name: string; weights: Record<string, number> }>("/api/style-presets", {
      method: "POST", body: JSON.stringify({ name, weights }),
    }),
  deleteStylePreset: (id: string) =>
    req<{ deleted: boolean }>(`/api/style-presets/${id}`, { method: "DELETE" }),

  // manga story -> video
  mangaProjects: () => req<MangaProject[]>("/api/manga/projects")
    .then((list) => list.map(normalizeMangaProject)),
  mangaCreateProject: (title = "") => req<MangaProject>("/api/manga/projects", {
    method: "POST", body: JSON.stringify({ title }),
  }).then(normalizeMangaProject),
  mangaProject: (id: string) => req<MangaProject>(`/api/manga/projects/${id}`)
    .then(normalizeMangaProject),
  mangaUpdateProject: (
    id: string,
    patch: Partial<Pick<MangaProject, "title" | "scenes" | "settings">>,
  ) => req<MangaProject>(`/api/manga/projects/${id}`, {
    method: "PATCH", body: JSON.stringify(patch),
  }).then(normalizeMangaProject),
  mangaDeleteProject: (id: string) => req<{ ok: boolean }>(`/api/manga/projects/${id}`, {
    method: "DELETE",
  }),
  mangaUploadAsset: (id: string, kind: "image" | "audio", file: File) => {
    const form = new FormData();
    form.append("kind", kind);
    form.append("file", file);
    return reqForm<{ asset: MangaAsset; project: MangaProject }>(
      `/api/manga/projects/${id}/assets`, form,
    ).then((res) => ({ ...res, project: normalizeMangaProject(res.project) }));
  },
  mangaDeleteAsset: (id: string, assetId: string) =>
    req<MangaProject>(`/api/manga/projects/${id}/assets/${assetId}`, { method: "DELETE" })
      .then(normalizeMangaProject),
  mangaAssetBlob: (id: string, assetId: string) =>
    reqBlob(`/api/manga/projects/${id}/assets/${assetId}/file`),
  mangaStartRender: (id: string) => req<{ render: MangaRender }>(
    `/api/manga/projects/${id}/render`, { method: "POST" },
  ),
  mangaRenderStatus: (id: string) => req<{ render: MangaRender }>(
    `/api/manga/projects/${id}/render`,
  ),
  mangaOutputBlob: (id: string) => reqBlob(`/api/manga/projects/${id}/output`),
  mangaSaveLocation: (path?: string) => req<MangaSaveLocation>(
    `/api/manga/save-locations${path ? `?path=${encodeURIComponent(path)}` : ""}`,
  ),
  mangaSaveOutput: (id: string, directory: string, filename: string) =>
    req<MangaSavedOutput>(`/api/manga/projects/${id}/save-output`, {
      method: "POST", body: JSON.stringify({ directory, filename }),
    }),

  // local Hindi voice generation
  voiceProjects: () => req<VoiceProjectSummary[]>("/api/voice/projects"),
  voiceCreateProject: (input: VoiceCreateProjectInput = {}) =>
    req<VoiceProject>("/api/voice/projects", {
      method: "POST", body: JSON.stringify(input),
    }),
  voiceProject: (id: string) => req<VoiceProject>(`/api/voice/projects/${id}`),
  voiceUpdateProject: (id: string, patch: VoiceUpdateProjectInput) =>
    req<VoiceProject>(`/api/voice/projects/${id}`, {
      method: "PATCH", body: JSON.stringify(patch),
    }),
  voiceDeleteProject: (id: string) =>
    req<{ ok: boolean; audio_kept: boolean }>(`/api/voice/projects/${id}`, {
      method: "DELETE",
    }),
  voiceUpdatePage: (id: string, pageId: string, spokenText: string) =>
    req<VoiceProject>(`/api/voice/projects/${id}/pages/${pageId}`, {
      method: "PATCH", body: JSON.stringify({ spoken_text: spokenText }),
    }),
  voiceGenerate: (id: string, mode: VoiceGenerationMode, pageIds?: string[], preferCpu = false) =>
    req<VoiceProject>(`/api/voice/projects/${id}/generate`, {
      method: "POST", body: JSON.stringify({ mode, page_ids: pageIds, prefer_cpu: preferCpu }),
    }),
  voicePause: (id: string) => req<VoiceProject>(`/api/voice/projects/${id}/pause`, {
    method: "POST",
  }),
  voiceResume: (id: string, preferCpu = false) => req<VoiceProject>(`/api/voice/projects/${id}/resume`, {
    method: "POST", body: JSON.stringify({ prefer_cpu: preferCpu }),
  }),
  voiceCancel: (id: string) => req<VoiceProject>(`/api/voice/projects/${id}/cancel`, {
    method: "POST",
  }),
  voiceRetryFailed: (id: string) =>
    req<VoiceProject>(`/api/voice/projects/${id}/retry-failed`, { method: "POST" }),
  voiceCombine: (id: string, force = false) =>
    req<VoiceProject>(`/api/voice/projects/${id}/combine`, {
      method: "POST", body: JSON.stringify({ force }),
    }),
  voiceUseInManga: (id: string, mangaProjectId: string) =>
    req<VoiceUseInMangaResult>(`/api/voice/projects/${id}/use-in-manga`, {
      method: "POST", body: JSON.stringify({ manga_project_id: mangaProjectId }),
    }).then((res) => ({ ...res, project: normalizeMangaProject(res.project) })),
  voicePageAudioBlob: (id: string, pageId: string) =>
    reqBlob(`/api/voice/projects/${id}/pages/${pageId}/audio`),
  voiceCombinedAudioBlob: (id: string) =>
    reqBlob(`/api/voice/projects/${id}/combined/audio`),
  voiceCombinedTimingBlob: (id: string) =>
    reqBlob(`/api/voice/projects/${id}/combined/timing`),

  // local ComfyUI manga panel image generation
  imageGenStatus: () => req<ImageGenStatus>("/api/image-gen/status"),
  imageGenSettings: (patch: Partial<{ output_directory: string; preset: string; reference_mode: string; control_net_model: string }>) =>
    req<ImageGenState>("/api/image-gen/settings", {
      method: "PATCH", body: JSON.stringify(patch),
    }),
  imageGenAddReference: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return reqForm<{ reference: ImageGenReference; state: ImageGenState }>("/api/image-gen/references", form);
  },
  imageGenRemoveReference: (id: string) =>
    req<{ state: ImageGenState }>(`/api/image-gen/references/${id}`, { method: "DELETE" }),
  imageGenReferenceUrl: (id: string) => `${getApiBase()}/api/image-gen/references/${id}/file`,
  imageGenBatch: (input: { items: Array<{ page_number: number | string; prompt: string }>; output_directory?: string; preset?: string; reference_mode?: string; reference_ids?: string[] }) =>
    req<{ state: ImageGenState; added: number; total: number }>("/api/image-gen/batch", {
      method: "POST", body: JSON.stringify(input),
    }),
  imageGenClearBatch: () =>
    req<{ state: ImageGenState }>("/api/image-gen/batch", { method: "DELETE" }),
  imageGenGenerate: (resume = false) =>
    req<{ state: ImageGenState }>("/api/image-gen/generate", {
      method: "POST", body: JSON.stringify({ resume }),
    }),
  imageGenCancel: () =>
    req<{ state: ImageGenState }>("/api/image-gen/cancel", { method: "POST" }),
  imageGenRetryPage: (page: number) =>
    req<{ state: ImageGenState }>(`/api/image-gen/pages/${page}/retry`, { method: "POST" }),
  imageGenImageBlob: (page: number) =>
    reqBlob(`/api/image-gen/pages/${page}/image`),
  imageGenUseInManga: (page: number, mangaProjectId: string, replace = false) =>
    req<{ asset: MangaAsset; project: MangaProject; replaced: boolean }>(
      `/api/image-gen/pages/${page}/use-in-manga`,
      { method: "POST", body: JSON.stringify({ manga_project_id: mangaProjectId, replace }) },
    ).then((res) => ({ ...res, project: normalizeMangaProject(res.project) })),

  // undo
  pushUndo: (action: string, type: string, payload: Record<string, unknown>) =>
    req<{ ok: boolean }>("/api/undo", {
      method: "POST", body: JSON.stringify({ action, type, payload }),
    }),
  undoLast: () =>
    req<{ entry: { action: string; type: string; payload: Record<string, unknown> } | null }>("/api/undo/last", {
      method: "POST",
    }),
};

/** A small in-memory dedup for GETs on the same path. */
const inflight = new Map<string, Promise<unknown>>();
export function dedupe<T>(key: string, fn: () => Promise<T>): Promise<T> {
  if (inflight.has(key)) return inflight.get(key) as Promise<T>;
  const p = fn().finally(() => inflight.delete(key));
  inflight.set(key, p);
  return p;
}
