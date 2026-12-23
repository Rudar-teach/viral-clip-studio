/**
 * Shared manga timeline + framing math.
 *
 * The preview uses these functions directly; the FFmpeg renderer in
 * backend/src/viralstudio/manga/render.py mirrors cropWindow() and
 * zoomAt() (same cover-crop, focal clamp, and smoothstep easing) so a
 * scrubbed preview frame matches the exported frame at the same time.
 */

export const MIN_SHOT_SECONDS = 0.5;
export const DEFAULT_ZOOM_AMOUNT = 0.1;
export const OUTPUT_ASPECT = 9 / 16;

export const OUTPUT_FORMATS = [
  { value: "9:16", label: "Vertical 9:16", width: 1080, height: 1920, aspect: 9 / 16 },
  { value: "16:9", label: "Landscape 16:9", width: 1920, height: 1080, aspect: 16 / 9 },
  { value: "1:1", label: "Square 1:1", width: 1080, height: 1080, aspect: 1 },
  { value: "4:5", label: "Portrait 4:5", width: 1080, height: 1350, aspect: 4 / 5 },
] as const;

export type OutputFormat = typeof OUTPUT_FORMATS[number]["value"];

export function outputFormatSpec(value: unknown) {
  return OUTPUT_FORMATS.find((format) => format.value === value) ?? OUTPUT_FORMATS[0];
}

export type ShotMotion =
  | "none" | "zoom_in" | "zoom_out"
  | "pan_left" | "pan_right" | "pan_up" | "pan_down";

export type ShotTransition =
  | "none" | "fade" | "crossfade" | "fade_white"
  | "slide_left" | "slide_right" | "slide_up" | "slide_down" | "zoom";

export interface ShotLike {
  id: string;
  asset_id: string;
  duration: number;
  motion: string;
  zoom_amount?: number;
  focus_x: number;
  focus_y: number;
  transition?: string;
}

const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));
const clamp01 = (v: number) => clamp(Number.isFinite(v) ? v : 0.5, 0, 1);
export const roundMs = (v: number) => Math.round(v * 1000) / 1000;

/** Legacy static/missing motion becomes None; zooms and pans survive. */
export function normalizeMotion(motion: unknown): ShotMotion {
  return (["none", "zoom_in", "zoom_out", "pan_left", "pan_right", "pan_up", "pan_down"] as const)
    .includes(motion as ShotMotion)
    ? motion as ShotMotion
    : "none";
}

export function normalizeTransition(transition: unknown): ShotTransition {
  return (["none", "fade", "crossfade", "fade_white", "slide_left", "slide_right", "slide_up", "slide_down", "zoom"] as const)
    .includes(transition as ShotTransition)
    ? transition as ShotTransition
    : "fade";
}

export function normalizeZoomAmount(amount: unknown): number {
  return typeof amount === "number" && Number.isFinite(amount)
    ? clamp(amount, 0, 0.3)
    : DEFAULT_ZOOM_AMOUNT;
}

/** Smoothstep: starts and ends at rest, so zoom motion eases in and out. */
export function easeInOut(progress: number): number {
  const p = clamp01(progress);
  return p * p * (3 - 2 * p);
}

/** Zoom factor at a shot-local progress in [0, 1]. 1 = cover-crop framing. */
export function zoomAt(motion: string, amount: unknown, progress: number): number {
  const a = normalizeZoomAmount(amount);
  const e = easeInOut(progress);
  if (motion === "zoom_in") return 1 + a * e;
  if (motion === "zoom_out") return 1 + a * (1 - e);
  // Pans hold a constant crop so the frame has headroom to travel across.
  if (motion.startsWith("pan_")) return 1 + a;
  return 1;
}

/**
 * Pan centre offset at a shot-local progress, in visible-frame fractions.
 * Pan Left moves the camera left, so the centre starts right of the focal
 * point and ends the same distance to its left; the other directions mirror.
 */
export function motionOffsetAt(motion: string, amount: unknown, progress: number) {
  const travel = normalizeZoomAmount(amount);
  const e = easeInOut(progress);
  if (motion === "pan_left") return { x: travel * (0.5 - e), y: 0 };
  if (motion === "pan_right") return { x: travel * (e - 0.5), y: 0 };
  if (motion === "pan_up") return { x: 0, y: travel * (0.5 - e) };
  if (motion === "pan_down") return { x: 0, y: travel * (e - 0.5) };
  return { x: 0, y: 0 };
}

export interface CropWindow {
  /** Visible fraction of the image width/height. */
  vw: number;
  vh: number;
  /** Crop origin in normalized image coordinates, clamped inside the image. */
  ox: number;
  oy: number;
  /** Focal point position inside the visible frame, as fractions. */
  markerX: number;
  markerY: number;
}

/**
 * Cover-crop window for the selected output frame at a zoom factor, centred
 * on the focal point but clamped so it never reveals area outside the image.
 */
export function cropWindow(
  imageWidth: number,
  imageHeight: number,
  zoom: number,
  focusX: number,
  focusY: number,
  outputAspect: number = OUTPUT_ASPECT,
  offsetX: number = 0,
  offsetY: number = 0,
): CropWindow {
  const aspect = imageWidth > 0 && imageHeight > 0 ? imageWidth / imageHeight : outputAspect;
  let baseVw: number;
  let baseVh: number;
  if (aspect > outputAspect) {
    baseVh = 1;
    baseVw = outputAspect / aspect;
  } else {
    baseVw = 1;
    baseVh = aspect / outputAspect;
  }
  const z = Math.max(1, zoom);
  const vw = baseVw / z;
  const vh = baseVh / z;
  const fx = clamp01(focusX);
  const fy = clamp01(focusY);
  // Pan offsets are frame fractions, so scale them by the visible window.
  const centreX = fx + offsetX * vw;
  const centreY = fy + offsetY * vh;
  const ox = clamp(centreX - vw / 2, 0, 1 - vw);
  const oy = clamp(centreY - vh / 2, 0, 1 - vh);
  return { vw, vh, ox, oy, markerX: (fx - ox) / vw, markerY: (fy - oy) / vh };
}

/** Inverse of cropWindow for a click/tap at frame fractions (cx, cy). */
export function focalFromFrameClick(crop: CropWindow, cx: number, cy: number) {
  return {
    focus_x: clamp01(crop.ox + clamp01(cx) * crop.vw),
    focus_y: clamp01(crop.oy + clamp01(cy) * crop.vh),
  };
}

/** Shot durations on the narration timeline (scaled when fitting to audio). */
export function effectiveDurations(
  scenes: Array<{ duration: number }>,
  narrationDuration: number | null | undefined,
  fitToAudio: boolean,
): number[] {
  const durations = scenes.map((s) => Math.max(0, s.duration || 0));
  const total = durations.reduce((sum, d) => sum + d, 0);
  if (!fitToAudio || !narrationDuration || narrationDuration <= 0 || total <= 0) return durations;
  const factor = narrationDuration / total;
  return durations.map((d) => d * factor);
}

export function sceneStarts(durations: number[]): number[] {
  const starts: number[] = [];
  let cursor = 0;
  for (const d of durations) {
    starts.push(cursor);
    cursor += d;
  }
  return starts;
}

export function sceneIndexAtTime(durations: number[], time: number): number {
  if (!durations.length) return -1;
  if (time <= 0) return 0;
  let cursor = 0;
  for (let i = 0; i < durations.length; i += 1) {
    cursor += durations[i];
    if (time < cursor) return i;
  }
  return durations.length - 1;
}

export const TRANSITION_SECONDS = 0.5;

/**
 * A transition is centred on its cut and never longer than either neighbour,
 * so the timeline total, captions, and audio stay exactly where they were.
 */
export function transitionDuration(
  previousDuration: number,
  nextDuration: number,
  transition: unknown,
): number {
  if (normalizeTransition(transition) === "none") return 0;
  const duration = Math.min(TRANSITION_SECONDS, previousDuration, nextDuration);
  return Number.isFinite(duration) && duration > 0 ? duration : 0;
}

export interface TransitionState {
  boundaryIndex: number;
  progress: number;
  duration: number;
  type: ShotTransition;
}

/** The transition covering a timeline time, if any. Types come from the incoming shot. */
export function transitionAtTime(
  durations: number[],
  transitions: readonly unknown[],
  time: number,
): TransitionState | null {
  const starts = sceneStarts(durations);
  let best: (TransitionState & { distance: number }) | null = null;
  for (let i = 0; i < durations.length - 1; i += 1) {
    const boundary = starts[i] + durations[i];
    const type = normalizeTransition(transitions[i + 1]);
    const duration = transitionDuration(durations[i], durations[i + 1], type);
    if (!duration) continue;
    const start = boundary - duration / 2;
    if (time < start || time > start + duration) continue;
    const distance = Math.abs(time - boundary);
    if (!best || distance < best.distance) {
      best = {
        boundaryIndex: i,
        progress: (time - start) / duration,
        duration,
        type,
        distance,
      };
    }
  }
  if (!best) return null;
  return {
    boundaryIndex: best.boundaryIndex,
    progress: best.progress,
    duration: best.duration,
    type: best.type,
  };
}

/** Round durations to ms while preserving the total (last shot absorbs <1ms). */
function roundedDurations(durations: number[]): number[] {
  const rounded = durations.map(roundMs);
  const diff = roundMs(durations.reduce((a, b) => a + b, 0) - rounded.reduce((a, b) => a + b, 0));
  if (diff !== 0 && rounded.length) {
    const last = rounded.length - 1;
    if (rounded[last] + diff >= 0.1) rounded[last] = roundMs(rounded[last] + diff);
  }
  return rounded;
}

export type EditResult<T> = { scenes: T[]; error?: undefined } | { scenes?: undefined; error: string };

/**
 * Duplicate a shot in place: the copy references the same image, gets its
 * own settings, and the pair splits the original time range at its
 * midpoint so later cuts and the total length do not move.
 */
export function duplicateShot<T extends ShotLike>(
  scenes: T[],
  index: number,
  durations: number[],
  makeId: () => string,
): EditResult<T> {
  const original = scenes[index];
  const span = durations[index];
  if (!original || span === undefined) return { error: "That shot no longer exists. Timeline unchanged." };
  if (span < MIN_SHOT_SECONDS * 2) {
    return {
      error: `Shot ${index + 1} is ${span.toFixed(2)}s long, too short to split into two shots of at least ${MIN_SHOT_SECONDS.toFixed(1)}s each. Lengthen it first; the timeline is unchanged.`,
    };
  }
  const candidate = [
    ...durations.slice(0, index),
    span / 2,
    span - span / 2,
    ...durations.slice(index + 1),
  ];
  const next = roundedDurations(candidate);
  const out: T[] = [];
  scenes.forEach((scene, i) => {
    if (i === index) {
      out.push({ ...scene, duration: next[index] });
      // The copy continues the same panel, so it must not inherit the
      // transition that led into the original shot.
      out.push({ ...scene, id: makeId(), duration: next[index + 1], transition: "none" } as T);
    } else {
      out.push({ ...scene, duration: next[i < index ? i : i + 1] });
    }
  });
  return { scenes: out };
}

/**
 * Move only the boundary between shots boundaryIndex and boundaryIndex+1
 * to the playhead. Both neighbours keep at least MIN_SHOT_SECONDS; every
 * other boundary and the total length stay put.
 */
export function setCutAtPlayhead<T extends ShotLike>(
  scenes: T[],
  boundaryIndex: number,
  playhead: number,
  durations: number[],
): EditResult<T> {
  if (boundaryIndex < 0 || boundaryIndex >= scenes.length - 1) {
    return { error: "Select the boundary between two shots first. Timeline unchanged." };
  }
  const starts = sceneStarts(durations);
  const start = starts[boundaryIndex];
  const end = starts[boundaryIndex + 1] + durations[boundaryIndex + 1];
  const minTime = start + MIN_SHOT_SECONDS;
  const maxTime = end - MIN_SHOT_SECONDS;
  if (!Number.isFinite(playhead) || playhead < minTime || playhead > maxTime) {
    return {
      error: `Playhead at ${Number.isFinite(playhead) ? playhead.toFixed(3) : "?"}s is outside the valid range ${minTime.toFixed(3)}s to ${maxTime.toFixed(3)}s for the cut after shot ${boundaryIndex + 1} (each shot needs at least ${MIN_SHOT_SECONDS.toFixed(1)}s). Timeline unchanged.`,
    };
  }
  const candidate = [...durations];
  candidate[boundaryIndex] = playhead - start;
  candidate[boundaryIndex + 1] = end - playhead;
  const next = roundedDurations(candidate);
  return { scenes: scenes.map((scene, i) => ({ ...scene, duration: next[i] })) };
}
