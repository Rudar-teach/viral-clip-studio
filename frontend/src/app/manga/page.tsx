"use client";

import Link from "next/link";
import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import {
  api,
  type MangaAsset,
  type MangaMotion,
  type MangaProject,
  type MangaSaveLocation,
  type MangaScene,
  type MangaSettings,
  type MangaTransition,
} from "@/lib/api";
import { useToast } from "@/components/toast-provider";
import {
  cropWindow,
  duplicateShot,
  effectiveDurations,
  focalFromFrameClick,
  motionOffsetAt,
  OUTPUT_FORMATS,
  outputFormatSpec,
  sceneIndexAtTime,
  sceneStarts,
  setCutAtPlayhead,
  transitionAtTime,
  zoomAt,
} from "@/lib/manga-editing";

const MOTIONS: Array<{ value: MangaMotion; label: string }> = [
  { value: "none", label: "None" },
  { value: "zoom_in", label: "Zoom In" },
  { value: "zoom_out", label: "Zoom Out" },
  { value: "pan_left", label: "Pan Left" },
  { value: "pan_right", label: "Pan Right" },
  { value: "pan_up", label: "Pan Up" },
  { value: "pan_down", label: "Pan Down" },
];

const TRANSITIONS: Array<{ value: MangaTransition; label: string }> = [
  { value: "none", label: "None" },
  { value: "fade", label: "Fade" },
  { value: "crossfade", label: "Crossfade" },
  { value: "fade_white", label: "Fade White" },
  { value: "slide_left", label: "Slide Left" },
  { value: "slide_right", label: "Slide Right" },
  { value: "slide_up", label: "Slide Up" },
  { value: "slide_down", label: "Slide Down" },
  { value: "zoom", label: "Zoom" },
];

const DURATION_PRESETS = [2, 3, 4, 5, 6, 8, 10] as const;

interface EditorSnapshot {
  title: string;
  scenes: MangaScene[];
  settings: MangaSettings;
}

function uid(): string {
  return Math.random().toString(16).slice(2, 14);
}

function fmt(seconds: number | null | undefined): string {
  if (!seconds || !Number.isFinite(seconds)) return "0:00";
  const total = Math.round(seconds);
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
}

function formatTimestamp(seconds: number): string {
  const safe = Number.isFinite(seconds) ? Math.max(0, seconds) : 0;
  const minutes = Math.floor(safe / 60);
  const rest = safe - minutes * 60;
  return `${minutes}:${rest.toFixed(3).padStart(6, "0")}`;
}

function formatBytes(bytes: number | null | undefined): string {
  if (bytes == null || !Number.isFinite(bytes)) return "";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(value >= 10 || unit === 0 ? 0 : 1)} ${units[unit]}`;
}

function newScene(assetId: string): MangaScene {
  return {
    id: uid(), asset_id: assetId, duration: 4, motion: "none", zoom_amount: 0.1,
    caption: "", transition: "fade", focus_x: 0.5, focus_y: 0.5,
  };
}

export default function MangaPage() {
  const { toast } = useToast();
  const [projects, setProjects] = useState<MangaProject[]>([]);
  const [project, setProject] = useState<MangaProject | null>(null);
  const [newTitle, setNewTitle] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [dirty, setDirty] = useState(false);
  const [selectedSceneId, setSelectedSceneId] = useState<string | null>(null);
  const [assetUrls, setAssetUrls] = useState<Record<string, string>>({});
  const [outputUrl, setOutputUrl] = useState("");
  const [saveLocation, setSaveLocation] = useState<MangaSaveLocation | null>(null);
  const [savePathInput, setSavePathInput] = useState("");
  const [saveFilename, setSaveFilename] = useState("");
  const [savedOutputPath, setSavedOutputPath] = useState("");
  const [saveLocationLoading, setSaveLocationLoading] = useState(false);
  const [saveLocationError, setSaveLocationError] = useState("");
  const saveLocationRequestRef = useRef(0);
  const [playhead, setPlayhead] = useState(0);
  const [selectedBoundary, setSelectedBoundary] = useState<number | null>(null);
  const [narrationUrl, setNarrationUrl] = useState("");
  const [musicUrl, setMusicUrl] = useState("");
  const [playing, setPlaying] = useState(false);
  const [timelinePlaying, setTimelinePlaying] = useState(false);
  const assetUrlsRef = useRef<Record<string, string>>({});
  const outputUrlRef = useRef("");
  const narrationUrlRef = useRef("");
  const musicUrlRef = useRef("");
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const musicAudioRef = useRef<HTMLAudioElement | null>(null);
  const playheadRef = useRef(0);
  const timelineDurationsRef = useRef<number[]>([]);
  const scenesRef = useRef<MangaScene[]>([]);
  const [, setHistoryVersion] = useState(0);
  const undoStackRef = useRef<EditorSnapshot[]>([]);
  const redoStackRef = useRef<EditorSnapshot[]>([]);
  const lastHistoryRef = useRef<{ group: string; time: number }>({ group: "", time: 0 });
  const applyingHistoryRef = useRef(false);
  const projectRef = useRef<MangaProject | null>(null);
  const editRevisionRef = useRef(0);
  const saveQueueRef = useRef<Promise<void>>(Promise.resolve());

  useEffect(() => { projectRef.current = project; }, [project]);

  const imageAssets = useMemo(
    () => project?.assets.filter((a) => a.kind === "image") ?? [], [project],
  );
  const audioAssets = useMemo(
    () => project?.assets.filter((a) => a.kind === "audio") ?? [], [project],
  );
  const scenes = project?.scenes ?? [];
  const settings = project?.settings;
  const outputFormat = outputFormatSpec(settings?.output_format);
  const renderedFormat = outputFormatSpec(project?.render.output_format);
  const previewMaxWidth = outputFormat.value === "16:9" ? 720
    : outputFormat.value === "1:1" ? 520
    : outputFormat.value === "4:5" ? 430 : 349;
  const narration = audioAssets.find((a) => a.id === settings?.narration_asset_id);
  const music = audioAssets.find((a) => a.id === settings?.music_asset_id);
  const selectedScene = scenes.find((s) => s.id === selectedSceneId) ?? scenes[0];
  const rendering = project?.render.status === "queued" || project?.render.status === "running";
  const timelineDurations = effectiveDurations(
    scenes, narration?.duration, Boolean(settings?.fit_to_audio),
  );
  const timelineStarts = sceneStarts(timelineDurations);
  const timelineTotal = timelineDurations.reduce((sum, d) => sum + d, 0);
  const selectedSceneIndex = Math.max(0, scenes.findIndex((s) => s.id === selectedScene?.id));
  const selectedAsset = imageAssets.find((a) => a.id === selectedScene?.asset_id);
  const previewStart = timelineStarts[selectedSceneIndex] ?? 0;
  const previewDuration = timelineDurations[selectedSceneIndex] ?? selectedScene?.duration ?? 0;
  const previewFps = settings?.fps ?? 30;
  const previewFrames = Math.max(1, Math.round(previewDuration * previewFps));
  const previewFrame = previewDuration > 0
    ? Math.min(previewFrames - 1, Math.max(0, Math.floor((playhead - previewStart) * previewFps)))
    : 0;
  const previewProgress = previewFrames > 1 ? previewFrame / (previewFrames - 1) : 0;
  const previewZoom = selectedScene
    ? zoomAt(selectedScene.motion, selectedScene.zoom_amount, previewProgress)
    : 1;
  const previewOffset = selectedScene
    ? motionOffsetAt(selectedScene.motion, selectedScene.zoom_amount, previewProgress)
    : { x: 0, y: 0 };
  const previewCrop = cropWindow(
    selectedAsset?.width ?? outputFormat.width,
    selectedAsset?.height ?? outputFormat.height,
    previewZoom,
    selectedScene?.focus_x ?? 0.5,
    selectedScene?.focus_y ?? 0.5,
    outputFormat.aspect,
    previewOffset.x,
    previewOffset.y,
  );
  const transitionState = transitionAtTime(
    timelineDurations,
    scenes.map((scene) => scene.transition),
    playhead,
  );

  function previewLayer(
    scene: MangaScene,
    index: number,
    progress: number,
    role: "current" | "outgoing" | "incoming",
  ) {
    const asset = imageAssets.find((item) => item.id === scene.asset_id);
    const zoom = zoomAt(scene.motion, scene.zoom_amount, progress);
    const offset = motionOffsetAt(scene.motion, scene.zoom_amount, progress);
    return {
      scene,
      index,
      role,
      crop: cropWindow(
        asset?.width ?? outputFormat.width,
        asset?.height ?? outputFormat.height,
        zoom,
        scene.focus_x,
        scene.focus_y,
        outputFormat.aspect,
        offset.x,
        offset.y,
      ),
    };
  }

  const previewLayers = transitionState
    && scenes[transitionState.boundaryIndex]
    && scenes[transitionState.boundaryIndex + 1]
    ? [
        previewLayer(
          scenes[transitionState.boundaryIndex],
          transitionState.boundaryIndex,
          1,
          "outgoing",
        ),
        previewLayer(
          scenes[transitionState.boundaryIndex + 1],
          transitionState.boundaryIndex + 1,
          0,
          "incoming",
        ),
      ]
    : selectedScene
      ? [previewLayer(selectedScene, selectedSceneIndex, previewProgress, "current")]
      : [];

  function transitionLayerStyle(
    role: "current" | "outgoing" | "incoming",
  ): React.CSSProperties {
    if (!transitionState || role === "current") return { zIndex: 1 };
    const p = transitionState.progress;
    const incoming = role === "incoming";
    switch (transitionState.type) {
      case "fade":
      case "fade_white":
        return {
          opacity: incoming ? (p < 0.5 ? 0 : 1) : (p < 0.5 ? 1 : 0),
          zIndex: incoming ? 2 : 1,
        };
      case "crossfade":
        return { opacity: incoming ? p : 1, zIndex: incoming ? 2 : 1 };
      case "slide_left":
        return {
          transform: `translateX(${incoming ? (1 - p) * 100 : -p * 100}%)`,
          zIndex: incoming ? 2 : 1,
        };
      case "slide_right":
        return {
          transform: `translateX(${incoming ? -(1 - p) * 100 : p * 100}%)`,
          zIndex: incoming ? 2 : 1,
        };
      case "slide_up":
        return {
          transform: `translateY(${incoming ? (1 - p) * 100 : -p * 100}%)`,
          zIndex: incoming ? 2 : 1,
        };
      case "slide_down":
        return {
          transform: `translateY(${incoming ? -(1 - p) * 100 : p * 100}%)`,
          zIndex: incoming ? 2 : 1,
        };
      case "zoom":
        return {
          opacity: incoming ? p : 1 - p,
          transform: `scale(${incoming ? 0.8 + p * 0.2 : 1 + p * 0.2})`,
          zIndex: incoming ? 2 : 1,
        };
      default:
        return { zIndex: incoming ? 2 : 1 };
    }
  }

  useEffect(() => { playheadRef.current = playhead; }, [playhead]);
  useEffect(() => { timelineDurationsRef.current = timelineDurations; }, [timelineDurations]);
  useEffect(() => { scenesRef.current = scenes; }, [scenes]);

  // Full timeline preview clock. It runs even without narration, keeps the
  // selected shot/caption in step, and gently resyncs music if it drifts.
  useEffect(() => {
    if (!timelinePlaying || timelineTotal <= 0) return;
    let last = performance.now();
    const timer = window.setInterval(() => {
      const now = performance.now();
      const elapsed = (now - last) / 1000;
      last = now;
      let candidate = playheadRef.current + elapsed;
      const narrationAudio = audioRef.current;
      if (narrationAudio && narrationUrl && !narrationAudio.paused) {
        candidate = Math.max(candidate, Math.min(narrationAudio.currentTime, timelineTotal));
      }
      const next = Math.min(timelineTotal, candidate);
      playheadRef.current = next;
      setPlayhead(next);
      const index = sceneIndexAtTime(timelineDurationsRef.current, next);
      const scene = scenesRef.current[index];
      if (scene) setSelectedSceneId(scene.id);
      const musicAudio = musicAudioRef.current;
      if (musicAudio && musicUrl && music?.duration && !musicAudio.paused) {
        const expected = next % music.duration;
        if (Math.abs(musicAudio.currentTime - expected) > 0.35) {
          musicAudio.currentTime = expected;
        }
      }
      if (next >= timelineTotal) {
        audioRef.current?.pause();
        musicAudioRef.current?.pause();
        setTimelinePlaying(false);
      }
    }, 50);
    return () => window.clearInterval(timer);
  }, [timelinePlaying, timelineTotal, narrationUrl, musicUrl, music?.duration]);

  useEffect(() => {
    if (audioRef.current) {
      audioRef.current.volume = Math.min(1, settings?.narration_volume ?? 1);
    }
    if (musicAudioRef.current) {
      musicAudioRef.current.volume = settings?.music_volume ?? 0.18;
    }
  }, [settings?.narration_volume, settings?.music_volume, narrationUrl, musicUrl]);

  function replaceInList(next: MangaProject) {
    setProjects((prev) => [next, ...prev.filter((p) => p.id !== next.id)]);
  }

  function clearOutput() {
    if (outputUrlRef.current) URL.revokeObjectURL(outputUrlRef.current);
    outputUrlRef.current = "";
    setOutputUrl("");
  }

  async function loadSaveLocation(path?: string) {
    const request = ++saveLocationRequestRef.current;
    setSaveLocationLoading(true);
    setSaveLocationError("");
    try {
      const location = await api.mangaSaveLocation(path);
      if (request !== saveLocationRequestRef.current) return;
      setSaveLocation(location);
      setSavePathInput(location.directory);
    } catch (err) {
      if (request !== saveLocationRequestRef.current) return;
      setSaveLocationError(err instanceof Error ? err.message : "Could not open that folder.");
    } finally {
      if (request === saveLocationRequestRef.current) setSaveLocationLoading(false);
    }
  }

  useEffect(() => {
    void loadSaveLocation();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!project) return;
    setSaveFilename(`${project.title || "manga-recap"}.mp4`);
    setSavedOutputPath("");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [project?.id]);

  async function saveOutputToLocation() {
    if (!project || !saveLocation) return;
    await runBusy("Saving video…", async () => {
      const saved = await api.mangaSaveOutput(
        project.id,
        saveLocation.directory,
        saveFilename.trim() || `${project.title || "manga-recap"}.mp4`,
      );
      setSaveFilename(saved.filename);
      setSavedOutputPath(saved.path);
      toast(`Saved to ${saved.path}`, "success");
    });
  }

  useEffect(() => {
    (async () => {
      try {
        const list = await api.mangaProjects();
        setProjects(list);
        if (list[0]) setProject(list[0]);
      } catch (e) {
        setError(e instanceof Error ? e.message : "Could not load manga projects.");
      } finally {
        setLoading(false);
      }
    })();
  }, []);

  useEffect(() => { assetUrlsRef.current = assetUrls; }, [assetUrls]);
  useEffect(() => () => {
    Object.values(assetUrlsRef.current).forEach((url) => URL.revokeObjectURL(url));
    if (outputUrlRef.current) URL.revokeObjectURL(outputUrlRef.current);
    if (narrationUrlRef.current) URL.revokeObjectURL(narrationUrlRef.current);
    if (musicUrlRef.current) URL.revokeObjectURL(musicUrlRef.current);
  }, []);

  // Authenticated panel thumbnails (blob URLs, since <img> cannot send a token).
  useEffect(() => {
    if (!project) return;
    const missing = project.assets.filter(
      (a) => a.kind === "image" && !(a.id in assetUrls),
    );
    if (!missing.length) return;
    let cancelled = false;
    Promise.all(missing.map(async (asset) => {
      try {
        const blob = await api.mangaAssetBlob(project.id, asset.id);
        return [asset.id, URL.createObjectURL(blob)] as const;
      } catch {
        return [asset.id, ""] as const;
      }
    })).then((pairs) => {
      if (!cancelled) setAssetUrls((prev) => ({ ...prev, ...Object.fromEntries(pairs) }));
    });
    return () => { cancelled = true; };
  }, [project, assetUrls]);

  // Load the finished render for preview/download.
  useEffect(() => {
    if (!project || project.render.status !== "done") return;
    let cancelled = false;
    api.mangaOutputBlob(project.id).then((blob) => {
      if (cancelled) return;
      if (outputUrlRef.current) URL.revokeObjectURL(outputUrlRef.current);
      const url = URL.createObjectURL(blob);
      outputUrlRef.current = url;
      setOutputUrl(url);
    }).catch(() => { if (!cancelled) setOutputUrl(""); });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [project?.id, project?.render.status, project?.render.finished_at]);

  useEffect(() => {
    setPlayhead(0);
    playheadRef.current = 0;
    setSelectedBoundary(null);
    setPlaying(false);
    setTimelinePlaying(false);
    audioRef.current?.pause();
    musicAudioRef.current?.pause();
    clearHistory();
  }, [project?.id]);

  // Authenticated narration audio for the Arrange playhead.
  useEffect(() => {
    let cancelled = false;
    const projectId = project?.id;
    const assetId = narration?.id;
    if (!projectId || !assetId) {
      if (narrationUrlRef.current) URL.revokeObjectURL(narrationUrlRef.current);
      narrationUrlRef.current = "";
      setNarrationUrl("");
      return;
    }
    api.mangaAssetBlob(projectId, assetId).then((blob) => {
      if (cancelled) return;
      if (narrationUrlRef.current) URL.revokeObjectURL(narrationUrlRef.current);
      const url = URL.createObjectURL(blob);
      narrationUrlRef.current = url;
      setNarrationUrl(url);
    }).catch(() => { if (!cancelled) setNarrationUrl(""); });
    return () => { cancelled = true; };
  }, [project?.id, narration?.id]);

  // Authenticated background music for full timeline preview.
  useEffect(() => {
    let cancelled = false;
    const projectId = project?.id;
    const assetId = music?.id;
    if (!projectId || !assetId) {
      if (musicUrlRef.current) URL.revokeObjectURL(musicUrlRef.current);
      musicUrlRef.current = "";
      setMusicUrl("");
      return;
    }
    api.mangaAssetBlob(projectId, assetId).then((blob) => {
      if (cancelled) return;
      if (musicUrlRef.current) URL.revokeObjectURL(musicUrlRef.current);
      const url = URL.createObjectURL(blob);
      musicUrlRef.current = url;
      setMusicUrl(url);
    }).catch(() => { if (!cancelled) setMusicUrl(""); });
    return () => { cancelled = true; };
  }, [project?.id, music?.id]);

  // Poll render progress without clobbering unsaved scene edits.
  useEffect(() => {
    if (!project || !rendering) return;
    const id = project.id;
    const timer = window.setInterval(async () => {
      try {
        const { render } = await api.mangaRenderStatus(id);
        setProject((prev) => prev && prev.id === id ? { ...prev, render } : prev);
        if (render.status === "done") toast("Manga video rendered.", "success");
        if (render.status === "error") toast("Render failed. See Export for details.", "error");
      } catch { /* keep polling; transient network errors are expected */ }
    }, 1500);
    return () => window.clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [project?.id, rendering]);

  // Saves run one at a time, in the order the edits were made, so a slow
  // earlier PATCH can never land after (and overwrite) a newer one.
  function enqueueSave<T>(task: () => Promise<T>): Promise<T> {
    const run = saveQueueRef.current.then(task, task);
    saveQueueRef.current = run.then(() => undefined, () => undefined);
    return run;
  }

  // Apply a save response without clobbering edits made while it was in
  // flight. Returns true when local state still matches what was saved.
  function applySavedProject(saved: MangaProject, revision: number): boolean {
    const local = projectRef.current;
    if (!local || local.id !== saved.id) {
      replaceInList(saved);
      return editRevisionRef.current === revision;
    }
    if (editRevisionRef.current === revision) {
      const merged = { ...saved, render: local.render };
      projectRef.current = merged;
      setProject(merged);
      replaceInList(merged);
      setDirty(false);
      return true;
    }
    const merged = {
      ...saved,
      title: local.title,
      scenes: local.scenes,
      settings: local.settings,
      render: local.render,
    };
    projectRef.current = merged;
    setProject(merged);
    replaceInList(merged);
    setDirty(true);
    return false;
  }

  async function saveProject(): Promise<MangaProject | null> {
    const current = projectRef.current ?? project;
    if (!current) return null;
    return enqueueSave(async () => {
      let saved: MangaProject | null = null;
      // Re-save if editing continued while a save was in flight, so
      // callers (upload/render) never act on a stale server copy.
      for (let attempt = 0; attempt < 5; attempt++) {
        const local = projectRef.current;
        const latest = local && local.id === current.id ? local : current;
        const revision = editRevisionRef.current;
        saved = await api.mangaUpdateProject(current.id, {
          title: latest.title, scenes: latest.scenes, settings: latest.settings,
        });
        const stable = applySavedProject(saved, revision);
        if (stable || projectRef.current?.id !== current.id) break;
      }
      return saved;
    });
  }

  async function runBusy(label: string, fn: () => Promise<void>) {
    setBusy(label);
    setError("");
    try { await fn(); }
    catch (e) {
      const message = e instanceof Error ? e.message : "Something went wrong.";
      setError(message);
      toast(message, "error");
    } finally { setBusy(""); }
  }

  function cloneValue<T>(value: T): T {
    return JSON.parse(JSON.stringify(value)) as T;
  }

  function snapshotProject(current: MangaProject): EditorSnapshot {
    return cloneValue({
      title: current.title,
      scenes: current.scenes,
      settings: current.settings,
    });
  }

  function clearHistory() {
    undoStackRef.current = [];
    redoStackRef.current = [];
    lastHistoryRef.current = { group: "", time: 0 };
    setHistoryVersion((version) => version + 1);
  }

  function recordHistory(prev: MangaProject, group: string) {
    if (applyingHistoryRef.current) return;
    const now = Date.now();
    const last = lastHistoryRef.current;
    // Typing and slider drags arrive as many small patches. Coalesce one
    // continuous gesture into a single undo step.
    if (group && last.group === group && now - last.time < 1000) {
      last.time = now;
      return;
    }
    undoStackRef.current.push(snapshotProject(prev));
    if (undoStackRef.current.length > 100) undoStackRef.current.shift();
    redoStackRef.current = [];
    lastHistoryRef.current = { group, time: now };
    setHistoryVersion((version) => version + 1);
  }

  function patchProject(patch: Partial<MangaProject>, historyGroup?: string) {
    const prev = projectRef.current ?? project;
    if (!prev) {
      editRevisionRef.current += 1;
      setDirty(true);
      return;
    }
    const next = { ...prev, ...patch };
    const before = snapshotProject(prev);
    const after = snapshotProject(next);
    const editorChanged = JSON.stringify(before) !== JSON.stringify(after);
    const editorOnly = Object.keys(patch).every(
      (key) => key === "title" || key === "scenes" || key === "settings",
    );
    if (editorOnly && !editorChanged) return;
    if (editorChanged) {
      const group = historyGroup
        ?? (patch.title !== undefined
          ? "title"
          : patch.settings !== undefined
            ? "settings"
            : `scenes:${Date.now()}-${Math.random()}`);
      recordHistory(prev, group);
    }
    editRevisionRef.current += 1;
    projectRef.current = next;
    setProject(next);
    setDirty(true);
  }

  function patchSettings(patch: Partial<MangaSettings>) {
    const prev = projectRef.current ?? project;
    if (!prev) return;
    patchProject(
      { settings: { ...prev.settings, ...patch } },
      `settings:${Object.keys(patch).sort().join(",")}`,
    );
  }

  function patchScene(id: string, patch: Partial<MangaScene>) {
    const prev = projectRef.current ?? project;
    if (!prev) return;
    patchProject(
      { scenes: prev.scenes.map((s) => s.id === id ? { ...s, ...patch } : s) },
      `scene:${id}:${Object.keys(patch).sort().join(",")}`,
    );
  }

  async function commitScenes(nextScenes: MangaScene[], success?: string) {
    const current = projectRef.current ?? project;
    if (!current) return;
    patchProject(
      { scenes: nextScenes },
      `commit:${Date.now()}-${Math.random()}`,
    );
    const revision = editRevisionRef.current;
    await enqueueSave(async () => {
      const local = projectRef.current;
      const base = local && local.id === current.id ? local : current;
      try {
        const saved = await api.mangaUpdateProject(current.id, {
          title: base.title, scenes: nextScenes, settings: base.settings,
        });
        applySavedProject(saved, revision);
        if (success) toast(success, "success");
      } catch (e) {
        const message = e instanceof Error ? e.message : "Could not save the edit.";
        setError(message);
        toast(message, "error");
      }
    });
  }

  // Commit one field of one shot, built from the latest local state so a
  // control handler never saves a stale scene list.
  function commitScenePatch(id: string, patch: Partial<MangaScene>) {
    const prev = projectRef.current ?? project;
    if (!prev) return;
    void commitScenes(prev.scenes.map((s) => s.id === id ? { ...s, ...patch } : s));
  }

  function applyHistorySnapshot(snapshot: EditorSnapshot) {
    const prev = projectRef.current ?? project;
    if (!prev) return;
    const previousIndex = prev.scenes.findIndex((scene) => scene.id === selectedSceneId);
    applyingHistoryRef.current = true;
    editRevisionRef.current += 1;
    const next: MangaProject = {
      ...prev,
      title: snapshot.title,
      scenes: cloneValue(snapshot.scenes),
      settings: cloneValue(snapshot.settings),
    };
    projectRef.current = next;
    setProject(next);
    setDirty(true);
    setSelectedBoundary(null);
    if (!next.scenes.some((scene) => scene.id === selectedSceneId)) {
      const fallbackIndex = Math.min(
        Math.max(previousIndex, 0),
        Math.max(next.scenes.length - 1, 0),
      );
      setSelectedSceneId(next.scenes[fallbackIndex]?.id ?? null);
    }
    setTimelinePlaying(false);
    audioRef.current?.pause();
    musicAudioRef.current?.pause();
    applyingHistoryRef.current = false;
    lastHistoryRef.current = { group: "", time: 0 };
    void saveProject().catch((e) => {
      const message = e instanceof Error ? e.message : "Could not save the undo/redo change.";
      setError(message);
      toast(message, "error");
    });
  }

  function undoEdit() {
    const current = projectRef.current ?? project;
    const target = undoStackRef.current.pop();
    if (!current || !target) return;
    redoStackRef.current.push(snapshotProject(current));
    setHistoryVersion((version) => version + 1);
    applyHistorySnapshot(target);
  }

  function redoEdit() {
    const current = projectRef.current ?? project;
    const target = redoStackRef.current.pop();
    if (!current || !target) return;
    undoStackRef.current.push(snapshotProject(current));
    setHistoryVersion((version) => version + 1);
    applyHistorySnapshot(target);
  }

  function seekTo(time: number, selectSceneAtTime = true) {
    const clamped = Math.min(Math.max(0, time), Math.max(0, timelineTotal));
    playheadRef.current = clamped;
    setPlayhead(clamped);
    if (audioRef.current && narrationUrl) {
      audioRef.current.currentTime = Math.min(clamped, narration?.duration ?? clamped);
    }
    if (musicAudioRef.current && musicUrl && music?.duration) {
      musicAudioRef.current.currentTime = clamped % music.duration;
    }
    if (selectSceneAtTime) {
      const index = sceneIndexAtTime(timelineDurations, clamped);
      if (scenes[index]) setSelectedSceneId(scenes[index].id);
    }
  }

  function selectScene(index: number) {
    if (!scenes[index]) return;
    setSelectedSceneId(scenes[index].id);
    seekTo(timelineStarts[index] ?? 0, false);
  }

  function toggleNarration() {
    const audio = audioRef.current;
    if (!audio || !narrationUrl) return;
    if (audio.paused) {
      audio.currentTime = Math.min(playhead, narration?.duration ?? playhead);
      void audio.play();
    } else {
      audio.pause();
    }
  }

  function toggleTimelinePreview() {
    if (timelinePlaying) {
      setTimelinePlaying(false);
      audioRef.current?.pause();
      musicAudioRef.current?.pause();
      return;
    }
    if (!scenes.length || timelineTotal <= 0) return;
    const start = playheadRef.current >= timelineTotal ? 0 : playheadRef.current;
    seekTo(start);
    setTimelinePlaying(true);
    if (audioRef.current && narrationUrl && start < (narration?.duration ?? 0)) {
      audioRef.current.volume = Math.min(1, settings?.narration_volume ?? 1);
      audioRef.current.currentTime = start;
      void audioRef.current.play().catch(() => {});
    }
    if (musicAudioRef.current && musicUrl && music?.duration) {
      musicAudioRef.current.volume = settings?.music_volume ?? 0.18;
      musicAudioRef.current.currentTime = start % music.duration;
      void musicAudioRef.current.play().catch(() => {});
    }
  }

  function moveScene(index: number, dir: -1 | 1) {
    const target = index + dir;
    if (target < 0 || target >= scenes.length) return;
    const next = [...scenes];
    [next[index], next[target]] = [next[target], next[index]];
    setSelectedBoundary(null);
    void commitScenes(next);
  }

  function handleDuplicateShot(index: number) {
    const result = duplicateShot(scenes, index, timelineDurations, uid);
    if (result.error || !result.scenes) {
      setError(result.error ?? "Could not duplicate that shot.");
      toast(result.error ?? "Could not duplicate that shot.", "error");
      return;
    }
    setError("");
    setSelectedBoundary(index);
    setSelectedSceneId(result.scenes[index + 1].id);
    void commitScenes(result.scenes, `Shot ${index + 1} duplicated; its time range was split at the midpoint.`);
  }

  function handleRemoveShot(index: number) {
    const next = scenes.filter((_, i) => i !== index);
    setSelectedBoundary(null);
    if (selectedScene?.id === scenes[index]?.id) {
      setSelectedSceneId(next[Math.min(index, next.length - 1)]?.id ?? null);
    }
    void commitScenes(next, `Shot ${index + 1} removed. The uploaded image was kept.`);
  }

  // Editor keyboard shortcuts. Re-registering each render keeps the handler
  // bound to the latest scenes, selection, and playback state.
  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      const target = event.target as HTMLElement | null;
      const editable = !!target?.closest(
        'input, textarea, select, [contenteditable="true"]',
      );
      const modifier = event.ctrlKey || event.metaKey;
      const key = event.key.toLowerCase();

      if (modifier && key === "z") {
        if (busy) return;
        if (event.shiftKey) {
          if (!redoStackRef.current.length) return;
          event.preventDefault();
          redoEdit();
        } else {
          if (!undoStackRef.current.length) return;
          event.preventDefault();
          undoEdit();
        }
        return;
      }
      if (modifier && key === "y") {
        if (busy || !redoStackRef.current.length) return;
        event.preventDefault();
        redoEdit();
        return;
      }
      if (modifier && key === "s") {
        event.preventDefault();
        if (project && dirty && !busy) {
          void saveProject().catch((e) => {
            const message = e instanceof Error ? e.message : "Could not save changes.";
            setError(message);
            toast(message, "error");
          });
        }
        return;
      }
      if (editable || modifier || event.altKey) return;

      if (event.key === " " || event.key === "Spacebar") {
        if (target?.closest("button, a")) return;
        event.preventDefault();
        toggleTimelinePreview();
      } else if (event.key === "ArrowLeft") {
        event.preventDefault();
        seekTo(playheadRef.current - (event.shiftKey ? 1 : 5));
      } else if (event.key === "ArrowRight") {
        event.preventDefault();
        seekTo(playheadRef.current + (event.shiftKey ? 1 : 5));
      } else if (event.key === "Home") {
        event.preventDefault();
        seekTo(0);
      } else if (event.key === "End") {
        event.preventDefault();
        seekTo(timelineTotal);
      } else if (key === "[") {
        selectScene(selectedSceneIndex - 1);
      } else if (key === "]") {
        selectScene(selectedSceneIndex + 1);
      } else if (key === "d" && selectedScene && !busy) {
        handleDuplicateShot(selectedSceneIndex);
      } else if (
        (event.key === "Delete" || event.key === "Backspace")
        && selectedScene
        && !busy
      ) {
        event.preventDefault();
        handleRemoveShot(selectedSceneIndex);
      }
    }

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  });

  function handleSetCutAtPlayhead() {
    if (selectedBoundary === null) {
      setError("Select the boundary between two shots first. Timeline unchanged.");
      return;
    }
    const result = setCutAtPlayhead(scenes, selectedBoundary, playhead, timelineDurations);
    if (result.error || !result.scenes) {
      setError(result.error ?? "Could not move that cut.");
      toast(result.error ?? "Could not move that cut.", "error");
      return;
    }
    setError("");
    void commitScenes(result.scenes, `Cut after shot ${selectedBoundary + 1} set to ${formatTimestamp(playhead)}.`);
  }

  function handlePreviewFocalClick(event: React.MouseEvent<HTMLDivElement>) {
    if (!selectedScene || timelinePlaying || transitionState) return;
    const rect = event.currentTarget.getBoundingClientRect();
    const focal = focalFromFrameClick(
      previewCrop,
      (event.clientX - rect.left) / rect.width,
      (event.clientY - rect.top) / rect.height,
    );
    void commitScenes(scenes.map((s) => s.id === selectedScene.id ? { ...s, ...focal } : s));
  }

  function resetFocalPoint() {
    if (!selectedScene) return;
    void commitScenes(scenes.map((s) => s.id === selectedScene.id
      ? { ...s, focus_x: 0.5, focus_y: 0.5 } : s));
  }

  async function ensureSavedProject(): Promise<MangaProject> {
    if (project) return (await saveProject()) ?? project;
    const created = await api.mangaCreateProject(newTitle.trim());
    setProject(created);
    replaceInList(created);
    setNewTitle("");
    return created;
  }

  async function uploadImages(files: FileList | null) {
    if (!files?.length) return;
    await runBusy("Uploading panels…", async () => {
      let current = await ensureSavedProject();
      const added: MangaAsset[] = [];
      for (const file of Array.from(files)) {
        const res = await api.mangaUploadAsset(current.id, "image", file);
        current = res.project;
        added.push(res.asset);
      }
      current = await api.mangaUpdateProject(current.id, {
        title: current.title,
        scenes: [...current.scenes, ...added.map((a) => newScene(a.id))],
        settings: current.settings,
      });
      setProject(current);
      replaceInList(current);
      setDirty(false);
      clearHistory();
      toast(`${added.length} panel${added.length === 1 ? "" : "s"} added.`, "success");
    });
  }

  async function uploadAudio(file: File | undefined, role: "narration" | "music") {
    if (!file) return;
    await runBusy(`Uploading ${role}…`, async () => {
      let current = await ensureSavedProject();
      const res = await api.mangaUploadAsset(current.id, "audio", file);
      current = await api.mangaUpdateProject(res.project.id, {
        title: res.project.title,
        scenes: res.project.scenes,
        settings: {
          ...res.project.settings,
          [role === "narration" ? "narration_asset_id" : "music_asset_id"]: res.asset.id,
        },
      });
      setProject(current);
      replaceInList(current);
      setDirty(false);
      toast(`${role === "narration" ? "Narration" : "Music"} uploaded.`, "success");
    });
  }

  async function deleteAsset(asset: MangaAsset) {
    const uses = scenes.filter((s) => s.asset_id === asset.id).length;
    const warning = asset.kind === "image" && uses > 1
      ? `Delete ${asset.filename}? It is used by ${uses} shots, and deleting the file removes all of them. Removing one shot does not delete the image.`
      : `Delete ${asset.filename}? Scenes using it will be removed.`;
    if (!window.confirm(warning)) return;
    await runBusy("Deleting asset…", async () => {
      const saved = await ensureSavedProject();
      const updated = await api.mangaDeleteAsset(saved.id, asset.id);
      setProject(updated);
      replaceInList(updated);
      setDirty(false);
    });
  }

  async function startRender() {
    await runBusy("Starting render…", async () => {
      const saved = await saveProject();
      if (!saved) return;
      clearOutput();
      const { render } = await api.mangaStartRender(saved.id);
      setProject({ ...saved, render });
      toast("Render started.", "info");
    });
  }

  async function downloadOutput() {
    if (!project) return;
    await runBusy("Preparing download…", async () => {
      let url = outputUrl;
      let temporary = false;
      if (!url) {
        url = URL.createObjectURL(await api.mangaOutputBlob(project.id));
        temporary = true;
      }
      const a = document.createElement("a");
      a.href = url;
      a.download = `${project.title || "manga-recap"}.mp4`;
      a.click();
      if (temporary) window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    });
  }

  const inputClass = "h-10 rounded-sm border border-line bg-background px-3 text-sm";
  const labelClass = "flex flex-col gap-1 text-xs text-muted";
  const sectionClass = "rounded-lg border border-line bg-surface p-4 sm:p-5";

  return (
    <div className="flex flex-col gap-6">
      <header className="flex flex-wrap items-end justify-between gap-4 border-b border-line pb-6">
        <div>
          <p className="text-xs font-semibold uppercase tracking-wide text-cyan">Manga Story → Video</p>
          <h1 className="mt-1 font-display text-2xl font-bold tracking-tight">Manga recap</h1>
          <p className="mt-1 max-w-2xl text-sm text-muted">
            Upload panels, arrange the story, add narration and music, then export a {outputFormat.width}×{outputFormat.height} MP4.
          </p>
        </div>
        <div className="flex gap-2">
          <button type="button" disabled={!!busy || undoStackRef.current.length === 0} onClick={undoEdit} title="Undo (Ctrl/⌘+Z)" aria-label="Undo" className="rounded-sm border border-line px-3 py-2 text-sm text-muted hover:text-foreground disabled:opacity-40">Undo</button>
          <button type="button" disabled={!!busy || redoStackRef.current.length === 0} onClick={redoEdit} title="Redo (Ctrl/⌘+Shift+Z)" aria-label="Redo" className="rounded-sm border border-line px-3 py-2 text-sm text-muted hover:text-foreground disabled:opacity-40">Redo</button>
          <button type="button" disabled={!project || !dirty || !!busy}
            onClick={() => runBusy("Saving…", async () => { await saveProject(); toast("Project saved.", "success"); })}
            className="rounded-sm border border-line px-4 py-2 text-sm text-muted hover:text-foreground disabled:opacity-40">
            {dirty ? "Save changes" : "Saved"}
          </button>
          <Link href="/" className="rounded-sm border border-line px-4 py-2 text-sm text-muted hover:text-foreground">
            YouTube → Shorts
          </Link>
        </div>
      </header>

      {error && <p role="alert" className="rounded-sm border border-error/40 bg-error/10 px-3 py-2 text-sm text-error">{error}</p>}
      {busy && <p aria-live="polite" className="text-sm text-cyan">{busy}</p>}

      <div className="grid gap-6 lg:grid-cols-[260px_minmax(0,1fr)]">
        <aside className={sectionClass}>
          <h2 className="font-display text-base font-bold">Projects</h2>
          <div className="mt-3 flex gap-2">
            <input value={newTitle} onChange={(e) => setNewTitle(e.target.value)}
              placeholder="New project title" aria-label="New project title" className={`${inputClass} min-w-0 flex-1`} />
            <button type="button" disabled={!!busy}
              onClick={() => runBusy("Creating project…", async () => {
                const created = await api.mangaCreateProject(newTitle.trim());
                setProject(created); replaceInList(created); setNewTitle(""); setDirty(false); clearOutput();
              })}
              className="rounded-sm bg-accent px-3 text-sm font-semibold text-background disabled:opacity-40">New</button>
          </div>
          <div className="mt-4 flex flex-col gap-2">
            {loading && <p className="text-sm text-muted">Loading projects…</p>}
            {!loading && projects.length === 0 && <p className="text-sm text-muted">No projects yet. Upload panels to create one.</p>}
            {projects.map((p) => (
              <button key={p.id} type="button" disabled={!!busy}
                onClick={() => runBusy("Loading project…", async () => {
                  if (dirty && !window.confirm("Discard unsaved changes?")) return;
                  const fresh = await api.mangaProject(p.id);
                  setProject(fresh); setDirty(false); clearOutput();
                })}
                className={`rounded-sm border px-3 py-2 text-left ${p.id === project?.id ? "border-cyan bg-cyan/10" : "border-line hover:border-cyan/50"}`}>
                <span className="block truncate text-sm font-medium">{p.title}</span>
                <span className="mt-0.5 block text-xs text-muted">{p.scenes.length} scenes · {p.render.status}</span>
              </button>
            ))}
          </div>
          {project && (
            <button type="button" disabled={!!busy || rendering}
              onClick={() => runBusy("Deleting project…", async () => {
                if (!window.confirm(`Delete “${project.title}” and its uploaded files?`)) return;
                await api.mangaDeleteProject(project.id);
                const rest = projects.filter((p) => p.id !== project.id);
                setProjects(rest); setProject(rest[0] ?? null); setDirty(false); clearOutput();
              })}
              className="mt-4 text-xs text-error hover:underline disabled:opacity-40">Delete current project</button>
          )}
        </aside>

        <main className="flex min-w-0 flex-col gap-6">
          <section className={sectionClass}>
            <h2 className="font-display text-lg font-bold">1. Upload</h2>
            <label className={`${labelClass} mt-4`}>
              Project title
              <input value={project?.title ?? newTitle}
                onChange={(e) => project ? patchProject({ title: e.target.value }) : setNewTitle(e.target.value)}
                placeholder="Untitled manga recap" className={inputClass} />
            </label>
            <div className="mt-4 grid gap-3 md:grid-cols-3">
              <label className="rounded-sm border border-dashed border-line p-4 text-sm">
                <span className="font-medium">Manga panels</span>
                <span className="mt-1 block text-xs text-muted">JPG, PNG or WebP, up to 25 MB each. Multiple files keep upload order.</span>
                <input type="file" multiple disabled={!!busy}
                  accept=".jpg,.jpeg,.png,.webp,image/jpeg,image/png,image/webp"
                  onChange={(e) => { void uploadImages(e.target.files); e.target.value = ""; }}
                  className="mt-3 block w-full text-xs" />
              </label>
              <label className="rounded-sm border border-dashed border-line p-4 text-sm">
                <span className="font-medium">Narration</span>
                <span className="mt-1 block text-xs text-muted">MP3, WAV, M4A, AAC, OGG or FLAC.</span>
                <input type="file" disabled={!!busy} accept=".mp3,.wav,.m4a,.aac,.ogg,.flac,audio/*"
                  onChange={(e) => { void uploadAudio(e.target.files?.[0], "narration"); e.target.value = ""; }}
                  className="mt-3 block w-full text-xs" />
              </label>
              <label className="rounded-sm border border-dashed border-line p-4 text-sm">
                <span className="font-medium">Background music</span>
                <span className="mt-1 block text-xs text-muted">Loops under the narration and fades out.</span>
                <input type="file" disabled={!!busy} accept=".mp3,.wav,.m4a,.aac,.ogg,.flac,audio/*"
                  onChange={(e) => { void uploadAudio(e.target.files?.[0], "music"); e.target.value = ""; }}
                  className="mt-3 block w-full text-xs" />
              </label>
            </div>
            {audioAssets.length > 0 && (
              <ul className="mt-4 flex flex-col gap-2 text-sm">
                {audioAssets.map((asset) => (
                  <li key={asset.id} className="flex items-center justify-between gap-3 rounded-sm border border-line px-3 py-2">
                    <span className="min-w-0 truncate">{asset.filename} <span className="text-muted">· {fmt(asset.duration)}</span></span>
                    <button type="button" disabled={!!busy} onClick={() => void deleteAsset(asset)}
                      className="shrink-0 text-xs text-error hover:underline disabled:opacity-40">Delete</button>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className={sectionClass}>
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <h2 className="font-display text-lg font-bold">2. Arrange</h2>
              <p className="text-xs text-muted">{scenes.length} shots · {formatTimestamp(timelineTotal)} total{narration && settings?.fit_to_audio ? " (fitted to narration)" : ""}</p>
            </div>
            <p className="mt-2 text-xs text-muted">Shortcuts: Ctrl/⌘+Z undo · Ctrl/⌘+Shift+Z redo · Space play/pause · ←/→ seek · [ ] change shot · D duplicate · Delete remove · Ctrl/⌘+S save.</p>
            {scenes.length > 0 && (
              <div className="mt-4 rounded-sm border border-line bg-background p-3">
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
                  <span className="font-medium text-foreground">Narration playhead</span>
                  <span>{formatTimestamp(playhead)} / {formatTimestamp(timelineTotal)}</span>
                </div>
                <div className="mt-2 flex items-center gap-3">
                  <button type="button" disabled={!narrationUrl} onClick={toggleNarration}
                    className="rounded-sm border border-line px-3 py-2 text-xs disabled:opacity-40">
                    {playing ? "Pause" : "Play"}
                  </button>
                  <input aria-label="Narration playhead" type="range" min={0}
                    max={Math.max(0.001, timelineTotal)} step={0.001}
                    value={Math.min(playhead, timelineTotal)}
                    onChange={(e) => seekTo(Number(e.target.value))} className="min-w-0 flex-1" />
                </div>
                {narrationUrl ? (
                  <audio ref={audioRef} src={narrationUrl} preload="metadata" className="hidden"
                    onPlay={() => setPlaying(true)} onPause={() => setPlaying(false)}
                    onEnded={() => setPlaying(false)}
                    onTimeUpdate={(e) => {
                      const time = e.currentTarget.currentTime;
                      setPlayhead(time);
                      const index = sceneIndexAtTime(timelineDurations, time);
                      if (scenes[index] && scenes[index].id !== selectedSceneId) {
                        setSelectedSceneId(scenes[index].id);
                      }
                    }} />
                ) : (
                  <p className="mt-2 text-xs text-muted">Upload and select narration to play it here. The scrubber still previews shot framing and cut timing.</p>
                )}
                {selectedBoundary !== null && scenes[selectedBoundary + 1] && (
                  <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-line pt-3 text-xs">
                    <span>Cut after shot {selectedBoundary + 1}: currently {formatTimestamp(timelineStarts[selectedBoundary + 1] ?? 0)} · playhead {formatTimestamp(playhead)}</span>
                    <button type="button" onClick={handleSetCutAtPlayhead}
                      className="rounded-sm bg-accent px-3 py-2 font-semibold text-background">Set Cut at Playhead</button>
                    <button type="button" onClick={() => setSelectedBoundary(null)}
                      className="rounded-sm border border-line px-3 py-2">Clear boundary</button>
                  </div>
                )}
              </div>
            )}
            {scenes.length > 0 && (
              <div className="mt-4 flex flex-wrap items-center gap-2 text-xs">
                <span className="font-medium text-muted">Set all shots:</span>
                {DURATION_PRESETS.map((seconds) => (
                  <button key={seconds} type="button"
                    aria-pressed={scenes.every((scene) => scene.duration === seconds)}
                    onClick={() => void commitScenes(
                      scenes.map((scene) => ({ ...scene, duration: seconds })),
                      `All shots set to ${seconds} seconds.`,
                    )}
                    className={`rounded-sm border px-2.5 py-1.5 ${scenes.every((scene) => scene.duration === seconds) ? "border-cyan bg-cyan/10" : "border-line hover:border-cyan/50"}`}>
                    {seconds}s
                  </button>
                ))}
                <span className="text-muted">Custom durations still work per shot{narration && settings?.fit_to_audio ? "; narration fitting scales them proportionally" : ""}.</span>
              </div>
            )}
            {scenes.length === 0 ? (
              <p className="mt-4 rounded-sm border border-dashed border-line p-8 text-center text-sm text-muted">Upload panels and each one becomes a scene here.</p>
            ) : (
              <ol className="mt-4 flex flex-col gap-3">
                {scenes.map((scene, index) => {
                  const asset = imageAssets.find((a) => a.id === scene.asset_id);
                  return (
                    <Fragment key={scene.id}>
                    <li className={`grid gap-3 rounded-sm border p-3 sm:grid-cols-[96px_minmax(0,1fr)] ${selectedScene?.id === scene.id ? "border-cyan" : "border-line"}`}>
                      <button type="button" onClick={() => selectScene(index)} className="text-left">
                        {assetUrls[scene.asset_id]
                          ? <img src={assetUrls[scene.asset_id]} alt={asset?.filename ?? `Scene ${index + 1}`} style={{ aspectRatio: outputFormat.value.replace(":", " / ") }} className="w-24 rounded-sm object-cover" />
                          : <span style={{ aspectRatio: outputFormat.value.replace(":", " / ") }} className="flex w-24 items-center justify-center rounded-sm bg-background text-xs text-muted">Loading</span>}
                        <span className="mt-1 block truncate text-xs text-muted">{index + 1}. {asset?.filename}</span>
                        <span className="block text-xs text-muted">{formatTimestamp(timelineStarts[index] ?? 0)}–{formatTimestamp((timelineStarts[index] ?? 0) + (timelineDurations[index] ?? 0))}</span>
                      </button>
                      <div className="flex min-w-0 flex-col gap-3">
                        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
                          <label className={labelClass}>Duration (seconds)
                            <input type="number" min={0.5} max={60} step={0.1} value={scene.duration}
                              onChange={(e) => patchScene(scene.id, { duration: Number(e.target.value) || 0.5 })}
                              onBlur={(e) => commitScenePatch(scene.id, { duration: Number(e.currentTarget.value) || 0.5 })} className={inputClass} />
                          </label>
                          <label className={labelClass}>Motion
                            <select value={scene.motion} onChange={(e) => void commitScenes(scenes.map((s) => s.id === scene.id ? { ...s, motion: e.target.value as MangaMotion } : s))} className={inputClass}>
                              {MOTIONS.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
                            </select>
                          </label>
                          <label className={labelClass}>{scene.motion.startsWith("pan_") ? "Pan amount" : "Zoom amount"} · {Math.round((scene.zoom_amount ?? 0.1) * 100)}%
                            <input type="range" min={0} max={0.3} step={0.01} value={scene.zoom_amount ?? 0.1}
                              disabled={scene.motion === "none"}
                              onChange={(e) => patchScene(scene.id, { zoom_amount: Number(e.target.value) })}
                              onPointerUp={(e) => commitScenePatch(scene.id, { zoom_amount: Number(e.currentTarget.value) })}
                              onKeyUp={(e) => commitScenePatch(scene.id, { zoom_amount: Number(e.currentTarget.value) })}
                              onBlur={(e) => commitScenePatch(scene.id, { zoom_amount: Number(e.currentTarget.value) })} className="mt-3" />
                          </label>
                          <label className={labelClass}>Transition into shot
                            <select value={scene.transition} disabled={index === 0}
                              title={index === 0 ? "The first shot has no incoming transition" : "Transition from the previous shot into this one"}
                              onChange={(e) => void commitScenes(scenes.map((s) => s.id === scene.id ? { ...s, transition: e.target.value as MangaTransition } : s))} className={inputClass}>
                              {TRANSITIONS.map((transition) => <option key={transition.value} value={transition.value}>{transition.label}</option>)}
                            </select>
                          </label>
                          <div className="flex flex-wrap items-end gap-1">
                            <button type="button" disabled={index === 0} onClick={() => moveScene(index, -1)} className="rounded-sm border border-line px-2 py-2 text-xs disabled:opacity-30">↑</button>
                            <button type="button" disabled={index === scenes.length - 1} onClick={() => moveScene(index, 1)} className="rounded-sm border border-line px-2 py-2 text-xs disabled:opacity-30">↓</button>
                            <button type="button" onClick={() => handleDuplicateShot(index)} className="rounded-sm border border-line px-2 py-2 text-xs">Duplicate Shot</button>
                            <button type="button" onClick={() => handleRemoveShot(index)} className="rounded-sm border border-line px-2 py-2 text-xs text-error">Remove Shot</button>
                          </div>
                        </div>
                        <div className="flex flex-wrap items-center gap-1.5 text-xs">
                          <span className="mr-1 text-muted">Duration presets</span>
                          {DURATION_PRESETS.map((seconds) => (
                            <button key={seconds} type="button" aria-pressed={scene.duration === seconds}
                              onClick={() => commitScenePatch(scene.id, { duration: seconds })}
                              className={`rounded-sm border px-2 py-1 ${scene.duration === seconds ? "border-cyan bg-cyan/10" : "border-line hover:border-cyan/50"}`}>
                              {seconds}s
                            </button>
                          ))}
                        </div>
                        <label className={labelClass}>Caption for this scene (manual mode)
                          <textarea value={scene.caption} rows={2} maxLength={500}
                            onChange={(e) => patchScene(scene.id, { caption: e.target.value })}
                            onBlur={(e) => commitScenePatch(scene.id, { caption: e.currentTarget.value })}
                            placeholder="What is happening in this panel?"
                            className="rounded-sm border border-line bg-background px-3 py-2 text-sm" />
                        </label>
                        <div className="grid gap-3 sm:grid-cols-2">
                          <label className={labelClass}>Focus X · {Math.round(scene.focus_x * 100)}%
                            <input type="range" min={0} max={1} step={0.01} value={scene.focus_x} onChange={(e) => patchScene(scene.id, { focus_x: Number(e.target.value) })} onPointerUp={(e) => commitScenePatch(scene.id, { focus_x: Number(e.currentTarget.value) })} onKeyUp={(e) => commitScenePatch(scene.id, { focus_x: Number(e.currentTarget.value) })} onBlur={(e) => commitScenePatch(scene.id, { focus_x: Number(e.currentTarget.value) })} />
                          </label>
                          <label className={labelClass}>Focus Y · {Math.round(scene.focus_y * 100)}%
                            <input type="range" min={0} max={1} step={0.01} value={scene.focus_y} onChange={(e) => patchScene(scene.id, { focus_y: Number(e.target.value) })} onPointerUp={(e) => commitScenePatch(scene.id, { focus_y: Number(e.currentTarget.value) })} onKeyUp={(e) => commitScenePatch(scene.id, { focus_y: Number(e.currentTarget.value) })} onBlur={(e) => commitScenePatch(scene.id, { focus_y: Number(e.currentTarget.value) })} />
                          </label>
                        </div>
                        {asset && <button type="button" disabled={!!busy} onClick={() => void deleteAsset(asset)} className="self-start text-xs text-error hover:underline disabled:opacity-40">Delete this panel file</button>}
                      </div>
                    </li>
                    {index < scenes.length - 1 && (
                      <li className={`flex flex-wrap items-center gap-2 rounded-sm border px-3 py-2 text-xs ${selectedBoundary === index ? "border-accent bg-accent/10" : "border-line"}`}>
                        <button type="button" aria-pressed={selectedBoundary === index}
                          onClick={() => setSelectedBoundary(index)} className="font-medium">
                          Cut after shot {index + 1} · {formatTimestamp(timelineStarts[index + 1] ?? 0)}
                        </button>
                        <span className="text-muted">{TRANSITIONS.find((transition) => transition.value === scenes[index + 1]?.transition)?.label} into shot {index + 2}</span>
                        {selectedBoundary === index && (
                          <>
                            <span className="text-muted">Playhead {formatTimestamp(playhead)}</span>
                            <button type="button" onClick={handleSetCutAtPlayhead}
                              className="rounded-sm bg-accent px-3 py-1.5 font-semibold text-background">Set Cut at Playhead</button>
                          </>
                        )}
                      </li>
                    )}
                    </Fragment>
                  );
                })}
              </ol>
            )}
          </section>

          <div className="grid gap-6 xl:grid-cols-2">
            <section className={sectionClass}>
              <h2 className="font-display text-lg font-bold">3. Preview</h2>
              {selectedScene ? (
                <>
                  <div role="button" tabIndex={0} title="Click or tap to set the focal point"
                    aria-label="Preview. Click or tap to set the focal point."
                    onClick={handlePreviewFocalClick}
                    style={{ aspectRatio: outputFormat.value.replace(":", " / "), maxWidth: previewMaxWidth }}
                    className="relative mx-auto mt-4 w-full cursor-crosshair overflow-hidden rounded-sm bg-black">
                    {previewLayers.map((layer) => assetUrls[layer.scene.asset_id] && (
                      <div key={`${layer.scene.id}-${layer.role}`} aria-hidden={layer.role !== "current"}
                        className="pointer-events-none absolute inset-0 overflow-hidden"
                        style={transitionLayerStyle(layer.role)}>
                        <img src={assetUrls[layer.scene.asset_id]} alt={layer.role === "current" ? "Selected shot preview" : ""} draggable={false}
                          className="pointer-events-none absolute max-w-none select-none"
                          style={{
                            width: `${100 / layer.crop.vw}%`,
                            height: `${100 / layer.crop.vh}%`,
                            left: `${-layer.crop.ox / layer.crop.vw * 100}%`,
                            top: `${-layer.crop.oy / layer.crop.vh * 100}%`,
                          }} />
                      </div>
                    ))}
                    {transitionState && (transitionState.type === "fade" || transitionState.type === "fade_white") && (
                      <span aria-hidden="true" className="pointer-events-none absolute inset-0 z-[3]"
                        style={{
                          backgroundColor: transitionState.type === "fade_white" ? "white" : "black",
                          opacity: transitionState.progress < 0.5
                            ? transitionState.progress * 2
                            : (1 - transitionState.progress) * 2,
                        }} />
                    )}
                    {!transitionState && (
                      <span aria-hidden="true" className="pointer-events-none absolute z-10 h-5 w-5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-white shadow-[0_0_0_2px_rgba(0,0,0,0.75)]"
                        style={{ left: `${previewCrop.markerX * 100}%`, top: `${previewCrop.markerY * 100}%` }} />
                    )}
                    {settings?.captions_mode === "manual" && selectedScene.caption && (
                      <p style={{ bottom: outputFormat.aspect > 1 ? "2rem" : "4rem" }} className="pointer-events-none absolute inset-x-4 z-20 text-center font-display text-xl font-bold text-white [text-shadow:0_2px_8px_rgba(0,0,0,0.9)]">{selectedScene.caption}</p>
                    )}
                    <span className="pointer-events-none absolute left-3 top-3 z-20 rounded-sm bg-black/70 px-2 py-1 text-xs text-white">
                      {transitionState
                        ? `Transition · ${TRANSITIONS.find((transition) => transition.value === transitionState.type)?.label} · ${Math.round(transitionState.progress * 100)}% · ${formatTimestamp(playhead)}`
                        : `Shot ${selectedSceneIndex + 1} · ${MOTIONS.find((m) => m.value === selectedScene.motion)?.label} · ${Math.round(previewZoom * 100)}% · ${formatTimestamp(playhead)}`}
                    </span>
                  </div>
                  <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
                    <span>Focal point {Math.round(selectedScene.focus_x * 100)}%, {Math.round(selectedScene.focus_y * 100)}%. Click or tap the preview to move it.</span>
                    <button type="button" onClick={resetFocalPoint} className="rounded-sm border border-line px-3 py-2 text-foreground">Reset to Center</button>
                  </div>
                  <div className="mt-3 flex gap-2 overflow-x-auto pb-1">
                    {scenes.map((scene, index) => (
                      <button key={scene.id} type="button" onClick={() => selectScene(index)}
                        className={`shrink-0 rounded-sm border p-1 text-xs ${selectedScene.id === scene.id ? "border-cyan" : "border-line"}`}>
                        {assetUrls[scene.asset_id] && <img src={assetUrls[scene.asset_id]} alt="" style={{ aspectRatio: outputFormat.value.replace(":", " / ") }} className="w-12 rounded-sm object-cover" />}
                        <span className="mt-1 block">{index + 1} · {formatTimestamp(timelineDurations[index] ?? scene.duration)}</span>
                      </button>
                    ))}
                  </div>
                  <div className="mt-3 rounded-sm border border-line bg-background p-3">
                    <div className="flex flex-wrap items-center gap-2">
                      <button type="button" disabled={!scenes.length || timelineTotal <= 0}
                        onClick={toggleTimelinePreview}
                        className="rounded-sm bg-accent px-4 py-2 text-sm font-semibold text-background disabled:opacity-40">
                        {timelinePlaying ? "Pause preview" : "Play full timeline"}
                      </button>
                      <button type="button" disabled={!scenes.length}
                        onClick={() => seekTo(0)}
                        className="rounded-sm border border-line px-3 py-2 text-sm text-muted hover:text-foreground disabled:opacity-40">
                        Restart
                      </button>
                      <span className="text-xs text-muted">{formatTimestamp(playhead)} / {formatTimestamp(timelineTotal)}</span>
                    </div>
                    <input type="range" min={0} max={timelineTotal || 0} step={0.01}
                      value={Math.min(playhead, timelineTotal)}
                      onChange={(e) => seekTo(Number(e.target.value))}
                      aria-label="Timeline preview position" className="mt-2 w-full" />
                    <audio ref={musicAudioRef} src={musicUrl || undefined} loop preload="auto" />
                    <p className="mt-1 text-xs text-muted">Plays every shot in order with narration, music, motion, transitions, and captions. Pause before click-to-set focal point.</p>
                  </div>
                  <p className="mt-2 text-xs text-muted">Preview framing follows the timeline playhead using the same eased zoom, focal point, and clamped cover crop as the MP4 renderer. Captions follow the current shot.</p>
                </>
              ) : <p className="mt-4 text-sm text-muted">Add a panel to preview the selected frame.</p>}
            </section>

            <section className={sectionClass}>
              <h2 className="font-display text-lg font-bold">Audio and captions</h2>
              {settings ? (
                <div className="mt-4 flex flex-col gap-4">
                  <div>
                    <p className="text-xs text-muted">Output format</p>
                    <div className="mt-1 grid grid-cols-2 gap-2 sm:grid-cols-4">
                      {OUTPUT_FORMATS.map((format) => (
                        <button key={format.value} type="button" aria-pressed={settings.output_format === format.value}
                          onClick={() => patchSettings({ output_format: format.value })}
                          className={`rounded-sm border px-3 py-2 text-sm ${settings.output_format === format.value ? "border-cyan bg-cyan/10" : "border-line text-muted"}`}>
                          {format.label}
                          <span className="block text-xs text-muted">{format.width}×{format.height}</span>
                        </button>
                      ))}
                    </div>
                    <p className="mt-2 text-xs text-muted">Preview, focal crop, captions, and export use this frame. Completed unchanged panels are cached, so an interrupted render can resume.</p>
                  </div>
                  <div className="grid gap-3 sm:grid-cols-2">
                    <label className={labelClass}>Narration track
                      <select value={settings.narration_asset_id ?? ""} onChange={(e) => patchSettings({ narration_asset_id: e.target.value || null })} className={inputClass}>
                        <option value="">None</option>
                        {audioAssets.map((a) => <option key={a.id} value={a.id}>{a.filename} ({fmt(a.duration)})</option>)}
                      </select>
                    </label>
                    <label className={labelClass}>Music track
                      <select value={settings.music_asset_id ?? ""} onChange={(e) => patchSettings({ music_asset_id: e.target.value || null })} className={inputClass}>
                        <option value="">None</option>
                        {audioAssets.map((a) => <option key={a.id} value={a.id}>{a.filename} ({fmt(a.duration)})</option>)}
                      </select>
                    </label>
                  </div>
                  <label className="flex items-center gap-2 text-sm">
                    <input type="checkbox" checked={settings.fit_to_audio} disabled={!narration}
                      onChange={(e) => patchSettings({ fit_to_audio: e.target.checked })} />
                    Fit scene durations to narration length
                  </label>
                  <div>
                    <p className="text-xs text-muted">Captions</p>
                    <div className="mt-1 grid grid-cols-3 gap-2">
                      {(["manual", "auto", "none"] as const).map((mode) => (
                        <button key={mode} type="button" onClick={() => patchSettings({ captions_mode: mode })}
                          className={`rounded-sm border px-3 py-2 text-sm capitalize ${settings.captions_mode === mode ? "border-cyan bg-cyan/10" : "border-line text-muted"}`}>{mode}</button>
                      ))}
                    </div>
                    <p className="mt-2 text-xs text-muted">
                      {settings.captions_mode === "manual" && "Uses the caption written on each scene."}
                      {settings.captions_mode === "auto" && (narration ? "Transcribes the narration locally with faster-whisper and burns timed captions." : "Auto captions need a narration track.")}
                      {settings.captions_mode === "none" && "Exports without burned-in captions."}
                    </p>
                  </div>
                  <label className={labelClass}>Narration volume · {Math.round(settings.narration_volume * 100)}%
                    <input type="range" min={0} max={1.5} step={0.05} value={settings.narration_volume} onChange={(e) => patchSettings({ narration_volume: Number(e.target.value) })} />
                  </label>
                  <label className={labelClass}>Music volume · {Math.round(settings.music_volume * 100)}%
                    <input type="range" min={0} max={1} step={0.01} value={settings.music_volume} onChange={(e) => patchSettings({ music_volume: Number(e.target.value) })} />
                  </label>
                  <label className={labelClass}>Frame rate
                    <select value={settings.fps} onChange={(e) => patchSettings({ fps: Number(e.target.value) })} className={inputClass}>
                      <option value={24}>24 fps</option><option value={30}>30 fps</option><option value={60}>60 fps</option>
                    </select>
                  </label>
                </div>
              ) : <p className="mt-4 text-sm text-muted">Create or upload to a project first.</p>}
            </section>
          </div>

          <section className={sectionClass}>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="font-display text-lg font-bold">4. Export</h2>
                <p className="mt-1 text-sm text-muted">{outputFormat.label} · {outputFormat.width}×{outputFormat.height} H.264 MP4 with AAC audio. Interrupted renders reuse completed unchanged panels.</p>
              </div>
              <div className="flex gap-2">
                <button type="button" disabled={!project || scenes.length === 0 || !!busy || rendering}
                  onClick={() => void startRender()}
                  className="rounded-sm bg-accent px-5 py-2.5 text-sm font-semibold text-background disabled:opacity-40">
                  {rendering ? "Rendering…" : project?.render.status === "error" ? "Resume render" : "Render video"}
                </button>
                <button type="button" disabled={!project || project.render.status !== "done" || !!busy}
                  onClick={() => void downloadOutput()}
                  className="rounded-sm border border-line px-5 py-2.5 text-sm disabled:opacity-40">Download MP4</button>
              </div>
            </div>
            <div className="mt-5 rounded-sm border border-line bg-background/60 p-4">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <h3 className="font-display text-base font-bold">Save video location</h3>
                  <p className="mt-1 text-sm text-muted">Choose a drive such as C: or D:, open a folder, then save the finished MP4 there.</p>
                </div>
                {saveLocationLoading && <span className="text-xs text-cyan">Loading folders…</span>}
              </div>

              {saveLocation && saveLocation.drives.length > 0 && (
                <div className="mt-4 flex flex-wrap gap-2" aria-label="Available drives">
                  {saveLocation.drives.map((drive) => {
                    const selected = saveLocation.directory.toLowerCase().startsWith(drive.path.toLowerCase());
                    return (
                      <button key={drive.path} type="button" disabled={saveLocationLoading}
                        onClick={() => void loadSaveLocation(drive.path)}
                        className={`rounded-sm border px-4 py-2 text-left text-sm disabled:opacity-40 ${selected ? "border-cyan bg-cyan/10" : "border-line text-muted hover:text-foreground"}`}>
                        <span className="font-semibold text-foreground">{drive.label}</span>
                        {drive.free_bytes != null && <span className="ml-2 text-xs">{formatBytes(drive.free_bytes)} free</span>}
                      </button>
                    );
                  })}
                </div>
              )}

              <div className="mt-4">
                <p className="text-xs text-muted">Current folder</p>
                <p className="mt-1 break-all font-mono text-sm">{saveLocation?.directory || "Loading…"}</p>
              </div>

              <div className="mt-3 flex flex-wrap gap-2">
                <button type="button" disabled={!saveLocation?.parent || saveLocationLoading}
                  onClick={() => saveLocation?.parent && void loadSaveLocation(saveLocation.parent)}
                  className="rounded-sm border border-line px-3 py-2 text-sm disabled:opacity-40">Up one folder</button>
                <input value={savePathInput} onChange={(e) => setSavePathInput(e.target.value)}
                  onKeyDown={(e) => { if (e.key === "Enter") void loadSaveLocation(savePathInput.trim()); }}
                  placeholder="Or type a folder path on C: or D:" aria-label="Folder path"
                  className={`${inputClass} min-w-64 flex-1 font-mono`} />
                <button type="button" disabled={!savePathInput.trim() || saveLocationLoading}
                  onClick={() => void loadSaveLocation(savePathInput.trim())}
                  className="rounded-sm border border-line px-3 py-2 text-sm disabled:opacity-40">Open folder</button>
              </div>

              {saveLocationError && <p role="alert" className="mt-3 rounded-sm border border-error/40 bg-error/10 px-3 py-2 text-sm text-error">{saveLocationError}</p>}

              {saveLocation && (
                <div className="mt-4 max-h-56 overflow-auto rounded-sm border border-line p-2">
                  {saveLocation.folders.length > 0 ? (
                    <div className="grid gap-1 sm:grid-cols-2">
                      {saveLocation.folders.map((folder) => (
                        <button key={folder.path} type="button" title={folder.path} disabled={saveLocationLoading}
                          onClick={() => void loadSaveLocation(folder.path)}
                          className="truncate rounded-sm px-3 py-2 text-left text-sm text-muted hover:bg-surface hover:text-foreground disabled:opacity-40">
                          ▸ {folder.name}
                        </button>
                      ))}
                    </div>
                  ) : <p className="px-2 py-3 text-sm text-muted">No folders inside this folder.</p>}
                  {saveLocation.truncated && <p className="px-2 pt-2 text-xs text-muted">Showing the first 500 folders. Type a folder path above to open another folder directly.</p>}
                </div>
              )}

              <div className="mt-4 flex flex-wrap items-end gap-2">
                <label className={`${labelClass} min-w-64 flex-1`}>File name
                  <input value={saveFilename} onChange={(e) => setSaveFilename(e.target.value)}
                    placeholder="manga-recap.mp4" className={inputClass} />
                </label>
                <button type="button"
                  disabled={!project || project.render.status !== "done" || !saveLocation || saveLocationLoading || !!busy}
                  onClick={() => void saveOutputToLocation()}
                  className="h-10 rounded-sm bg-accent px-5 text-sm font-semibold text-background disabled:opacity-40">
                  Save video here
                </button>
              </div>
              {(!project || project.render.status !== "done") && (
                <p className="mt-2 text-xs text-muted">Render the video first, then save it to the selected folder.</p>
              )}
              {savedOutputPath && (
                <p className="mt-3 break-all text-sm text-ok">Saved to <span className="font-mono">{savedOutputPath}</span></p>
              )}
            </div>
            {project && project.render.status !== "idle" && (
              <div className="mt-4">
                <div className="flex justify-between text-xs text-muted">
                  <span>{project.render.stage || project.render.status}</span><span>{project.render.progress}%</span>
                </div>
                <div className="mt-1 h-2 overflow-hidden rounded-sm bg-background">
                  <div className="h-full bg-cyan transition-all" style={{ width: `${project.render.progress}%` }} />
                </div>
                {project.render.status === "done" && (
                  <p className="mt-2 text-sm text-ok">
                    Rendered {fmt(project.render.duration)} video
                    {project.render.width && project.render.height ? ` at ${project.render.width}×${project.render.height}` : ""}
                    {project.render.total_segments ? ` · ${project.render.cached_segments ?? 0}/${project.render.total_segments} panels reused from cache` : ""}.
                  </p>
                )}
                {project.render.error && <pre className="mt-2 max-h-40 overflow-auto whitespace-pre-wrap rounded-sm border border-error/30 bg-error/5 p-3 text-xs text-error">{project.render.error}</pre>}
              </div>
            )}
            {outputUrl && (
              <video controls playsInline src={outputUrl}
                style={{ aspectRatio: renderedFormat.value.replace(":", " / "), width: `min(100%, ${renderedFormat.aspect < 1 ? 405 : 720}px)` }}
                className="mx-auto mt-5 max-h-[720px] rounded-sm bg-black" />
            )}
          </section>
        </main>
      </div>
    </div>
  );
}
