"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState, type ChangeEvent } from "react";
import {
  api,
  type ImageGenItem,
  type ImageGenState,
  type ImageGenStatus,
  type MangaProject,
} from "@/lib/api";
import { useToast } from "@/components/toast-provider";

const inputClass =
  "w-full rounded-sm border border-line bg-background px-3 py-2 text-sm text-foreground placeholder:text-muted disabled:opacity-50";
const primaryButton =
  "rounded-sm border border-accent bg-accent/15 px-3 py-2 text-sm font-semibold text-foreground hover:border-accent disabled:cursor-not-allowed disabled:opacity-40";
const secondaryButton =
  "rounded-sm border border-line bg-surface px-3 py-2 text-sm text-foreground hover:border-cyan/60 disabled:cursor-not-allowed disabled:opacity-40";
const dangerButton =
  "rounded-sm border border-error/60 bg-error/10 px-3 py-2 text-sm text-error hover:border-error disabled:cursor-not-allowed disabled:opacity-40";

interface DraftRow {
  key: string;
  page_number: string;
  prompt: string;
}

function cleanError(error: unknown): string {
  const message = error instanceof Error ? error.message : String(error);
  const jsonStart = message.indexOf("{");
  if (jsonStart >= 0) {
    try {
      const parsed = JSON.parse(message.slice(jsonStart)) as { detail?: unknown };
      if (typeof parsed.detail === "string") return parsed.detail;
    } catch {
      /* keep original */
    }
  }
  return message.replace(/^API \d+:\s*/, "");
}

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes)) return "—";
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} GiB`;
}

function statusClass(status: ImageGenItem["status"]): string {
  if (status === "done") return "border-ok/60 bg-ok/10 text-ok";
  if (status === "running" || status === "pending") return "border-accent/60 bg-accent/10 text-accent-ink";
  return "border-error/60 bg-error/10 text-error";
}

let keyCounter = 0;
function makeRow(page: string, prompt: string): DraftRow {
  keyCounter += 1;
  return { key: `row-${keyCounter}`, page_number: page, prompt };
}

export default function ImageGenerationPage() {
  const { toast } = useToast();
  const [status, setStatus] = useState<ImageGenStatus | null>(null);
  const [state, setState] = useState<ImageGenState | null>(null);
  const [rows, setRows] = useState<DraftRow[]>([makeRow("0001", "")]);
  const [mangaProjects, setMangaProjects] = useState<MangaProject[]>([]);
  const [selectedMangaId, setSelectedMangaId] = useState("");
  const [outputDir, setOutputDir] = useState("");
  const [preset, setPreset] = useState("sdxl_576x1024");
  const [referenceMode, setReferenceMode] = useState<"none" | "controlnet">("none");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const previewRef = useRef<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const next = await api.imageGenStatus();
      setStatus(next);
      setState(next.state);
      setOutputDir((prev) => prev || next.state.output_directory);
      setPreset((prev) => prev || next.state.preset);
      setReferenceMode(next.state.reference_mode);
      setError("");
    } catch (e) {
      setError(cleanError(e));
    }
  }, []);

  useEffect(() => {
    refresh();
    api.mangaProjects().then((list) => {
      setMangaProjects(list);
      if (list.length) setSelectedMangaId((prev) => prev || list[0].id);
    }).catch(() => {});
    const id = window.setInterval(refresh, 4000);
    return () => window.clearInterval(id);
  }, [refresh]);

  const active = state?.job.status === "queued" || state?.job.status === "running";
  const comfy = status?.comfy;
  const items = useMemo(
    () => [...(state?.items ?? [])].sort((a, b) => a.page_number - b.page_number),
    [state?.items],
  );

  function showPreview(page: number) {
    if (previewRef.current) URL.revokeObjectURL(previewRef.current);
    api.imageGenImageBlob(page).then((blob) => {
      const objectUrl = URL.createObjectURL(blob);
      previewRef.current = objectUrl;
      setPreviewUrl(objectUrl);
    }).catch((e) => setError(cleanError(e)));
  }

  async function run(fn: () => Promise<void>, label: string) {
    setBusy(label);
    setError("");
    try {
      await fn();
      await refresh();
    } catch (e) {
      setError(cleanError(e));
    } finally {
      setBusy("");
    }
  }

  function updateRow(key: string, patch: Partial<DraftRow>) {
    setRows((prev) => prev.map((r) => (r.key === key ? { ...r, ...patch } : r)));
  }

  async function addBatch() {
    const parsed = rows
      .map((r) => ({ page_number: r.page_number.trim(), prompt: r.prompt.trim() }))
      .filter((r) => r.page_number || r.prompt);
    if (!parsed.length) throw new Error("Enter at least one page number and prompt");
    await api.imageGenBatch({
      items: parsed,
      output_directory: outputDir,
      preset,
      reference_mode: referenceMode,
    });
    setRows([makeRow("", "")]);
    toast("Panel batch saved", "success");
  }

  async function downloadPanel(page: number, filename: string) {
    const blob = await api.imageGenImageBlob(page);
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
  }

  async function importPanel(page: number, replace = false) {
    if (!selectedMangaId) throw new Error("Choose a Manga project first");
    await api.imageGenUseInManga(page, selectedMangaId, replace);
    toast(`Page ${String(page).padStart(4, "0")} imported into Manga`, "success");
  }

  const sdxl = comfy?.setup_requirements.sdxl_base_1_0;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="font-display text-2xl font-bold tracking-tight">Image Generation</h1>
          <p className="mt-1 text-sm text-muted">
            Local ComfyUI manga panels on your RTX 4060 — no API credits, one panel at a time.
          </p>
        </div>
        <div className="flex gap-2">
          <Link href="/voice-generation" className={secondaryButton}>Voice Generation</Link>
          <Link href="/manga" className={secondaryButton}>Manga Editor</Link>
        </div>
      </div>

      {/* Local GPU / ComfyUI readiness */}
      <section className="rounded-sm border border-line bg-surface p-4">
        <div className="flex flex-wrap items-center gap-3 text-sm">
          <span className={`rounded-sm border px-2 py-0.5 text-xs ${
            comfy?.ready ? "border-ok/60 bg-ok/10 text-ok" : "border-warn/60 bg-warn/10 text-warn"
          }`}>
            {comfy?.ready ? "Ready" : "Setup required"}
          </span>
          <span className="font-medium">ComfyUI {comfy?.comfy_running ? "running" : "not running"}</span>
          <span className="text-muted">127.0.0.1:8188</span>
          <span className="text-muted">{comfy?.gpu_name || "No NVIDIA GPU detected"}</span>
          {comfy?.free_vram_gb != null && (
            <span className="text-muted">{comfy.free_vram_gb} GB free VRAM</span>
          )}
          <button onClick={() => run(refresh, "status")} className={secondaryButton} disabled={Boolean(busy)}>
            Refresh
          </button>
        </div>
        {comfy?.checkpoints.length ? (
          <p className="mt-2 text-xs text-muted">Checkpoints: {comfy.checkpoints.join(", ")}</p>
        ) : null}
        {comfy?.blockers.length ? (
          <div className="mt-3 rounded-sm border border-warn/40 bg-warn/5 p-3 text-xs">
            <p className="font-semibold text-warn">Before generating on the GPU:</p>
            <ul className="mt-1 list-disc space-y-1 pl-5 text-muted">
              {comfy.blockers.map((b) => <li key={b}>{b}</li>)}
            </ul>
            {sdxl && (
              <div className="mt-2 space-y-1">
                <p><span className="font-semibold">SDXL Base 1.0:</span> {sdxl.size_label} — {sdxl.license}</p>
                <a href={sdxl.official_url} target="_blank" rel="noreferrer" className="text-accent underline">
                  Official download: {sdxl.official_url}
                </a>
                <p>Install to <code>ComfyUI/models/checkpoints/</code>. ComfyUI portable: {comfy.setup_requirements.comfyui.official_url} ({comfy.setup_requirements.comfyui.license}).</p>
                <p className="text-warn">Nothing is downloaded or installed automatically. Keep ComfyUI bound to 127.0.0.1.</p>
              </div>
            )}
          </div>
        ) : null}
      </section>

      {/* Settings and references */}
      <section className="grid gap-4 lg:grid-cols-2">
        <div className="rounded-sm border border-line bg-surface p-4 space-y-3">
          <h2 className="font-display text-sm font-bold">Preset &amp; Output</h2>
          <label className="block text-xs text-muted">
            Preset
            <select
              className={`${inputClass} mt-1`}
              value={preset}
              onChange={(e) => setPreset(e.target.value)}
              disabled={active}
            >
              {Object.values(comfy?.presets ?? {}).map((p) => (
                <option key={p.id} value={p.id}>
                  {p.label}{comfy?.available_presets.includes(p.id) ? "" : " (checkpoint missing)"}
                </option>
              ))}
            </select>
          </label>
          <label className="block text-xs text-muted">
            Output directory (never overwrites existing PNGs)
            <input className={`${inputClass} mt-1`} value={outputDir}
                   onChange={(e) => setOutputDir(e.target.value)} disabled={active} />
          </label>
          <label className="block text-xs text-muted">
            Reference mode
            <select
              className={`${inputClass} mt-1`}
              value={referenceMode}
              onChange={(e) => setReferenceMode(e.target.value as "none" | "controlnet")}
              disabled={active}
            >
              <option value="none">None — text-to-image only</option>
              <option value="controlnet">IP-Adapter image conditioning (requires extra weights)</option>
            </select>
          </label>
          {referenceMode === "controlnet" && status?.reference_requirements && (
            <div className="rounded-sm border border-warn/40 bg-warn/5 p-2 text-xs text-muted">
              Requires {status.reference_requirements.nodes.join(", ")} and weights:{" "}
              {status.reference_requirements.weights.join(", ")}.{" "}
              <a href={status.reference_requirements.official_url} target="_blank" rel="noreferrer" className="text-accent underline">
                Official node pack
              </a>. No weights are downloaded automatically.
            </div>
          )}
        </div>

        <div className="rounded-sm border border-line bg-surface p-4 space-y-3">
          <h2 className="font-display text-sm font-bold">Approved character references</h2>
          <p className="text-xs text-muted">
            Originals are copied verbatim, never modified. In reference mode, the image is fed
            through IP-Adapter conditioning — not merely named in the prompt.
          </p>
          <input
            type="file"
            accept="image/png,image/jpeg,image/webp"
            className="text-xs text-muted"
            disabled={Boolean(busy) || active}
            onChange={(e: ChangeEvent<HTMLInputElement>) => {
              const file = e.target.files?.[0];
              if (!file) return;
              run(async () => {
                await api.imageGenAddReference(file);
                toast("Reference art added", "success");
              }, "reference");
              e.target.value = "";
            }}
          />
          <div className="flex flex-wrap gap-2">
            {(state?.reference_images ?? []).map((ref) => (
              <div key={ref.id} className="flex items-center gap-2 rounded-sm border border-line bg-background p-1 text-xs">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img src={api.imageGenReferenceUrl(ref.id)} alt={ref.name} className="h-10 w-10 object-contain" />
                <span className="max-w-32 truncate">{ref.name}</span>
                <button
                  className="text-error"
                  disabled={active}
                  onClick={() => run(async () => { await api.imageGenRemoveReference(ref.id); }, "remove")}
                >
                  ×
                </button>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* Batch editor */}
      <section className="rounded-sm border border-line bg-surface p-4 space-y-3">
        <h2 className="font-display text-sm font-bold">Panel batch (one job at a time, resumable)</h2>
        <p className="text-xs text-muted">
          Page numbers become <code>0001.png</code>, <code>0002.png</code>, etc. in the output directory.
          Duplicate page numbers are rejected; existing files are never overwritten.
        </p>
        <div className="space-y-2">
          {rows.map((row) => (
            <div key={row.key} className="flex gap-2">
              <input
                className={`${inputClass} w-28`}
                placeholder="0001"
                value={row.page_number}
                onChange={(e) => updateRow(row.key, { page_number: e.target.value })}
                disabled={active}
              />
              <input
                className={inputClass}
                placeholder="Scene prompt — no captions or speech bubbles"
                value={row.prompt}
                onChange={(e) => updateRow(row.key, { prompt: e.target.value })}
                disabled={active}
              />
              <button
                className={secondaryButton}
                disabled={rows.length === 1 || active}
                onClick={() => setRows((prev) => prev.filter((r) => r.key !== row.key))}
              >
                −
              </button>
            </div>
          ))}
        </div>
        <div className="flex flex-wrap gap-2">
          <button className={secondaryButton} disabled={active}
                  onClick={() => setRows((prev) => [...prev, makeRow(String((Number(prev[prev.length - 1]?.page_number) || 0) + 1).padStart(4, "0"), "")])}>
            + Add row
          </button>
          <button className={primaryButton} disabled={Boolean(busy) || active}
                  onClick={() => run(addBatch, "batch")}>Save batch</button>
          <button className={primaryButton} disabled={Boolean(busy) || active || !comfy?.ready}
                  onClick={() => run(async () => { await api.imageGenGenerate(false); }, "generate")}>
            Generate
          </button>
          <button className={secondaryButton} disabled={Boolean(busy) || active || !comfy?.ready}
                  onClick={() => run(async () => { await api.imageGenGenerate(true); }, "resume")}>
            Resume
          </button>
          {active && (
            <button className={dangerButton} disabled={Boolean(busy)}
                    onClick={() => run(async () => { await api.imageGenCancel(); }, "cancel")}>
              Cancel
            </button>
          )}
          <button className={secondaryButton} disabled={Boolean(busy) || active}
                  onClick={() => run(async () => { await api.imageGenClearBatch(); setRows([makeRow("0001", "")]); }, "clear")}>
            Clear queue
          </button>
        </div>
      </section>

      {/* Job progress */}
      {state?.job && (
        <section className="rounded-sm border border-line bg-surface p-4 text-sm">
          <div className="flex flex-wrap items-center gap-3">
            <span className="font-semibold">{state.job.status}</span>
            <span className="text-muted">{state.job.stage}</span>
            <span className="ml-auto text-muted">
              {state.job.completed}/{state.job.total} done · {state.job.failed} failed
            </span>
          </div>
          {state.job.total > 0 && (
            <div className="mt-2 h-2 w-full overflow-hidden rounded-sm bg-background">
              <div className="h-full bg-accent transition-all"
                   style={{ width: `${Math.round(((state.job.completed + state.job.failed) / state.job.total) * 100)}%` }} />
            </div>
          )}
          <div className="mt-2 flex flex-wrap gap-4 text-xs text-muted">
            <span>First image load: {state.job.first_image_load_seconds != null ? `${state.job.first_image_load_seconds} s` : "—"}</span>
            <span>Avg after load: {state.job.average_generation_seconds != null ? `${state.job.average_generation_seconds} s` : "—"}</span>
          </div>
          {state.job.error && <p className="mt-2 text-xs text-error">{state.job.error}</p>}
        </section>
      )}

      {/* Manga import target */}
      <section className="rounded-sm border border-line bg-surface p-4 flex flex-wrap items-center gap-3 text-sm">
        <span className="font-semibold">Use in Manga target:</span>
        <select className={`${inputClass} max-w-xs`} value={selectedMangaId}
                onChange={(e) => setSelectedMangaId(e.target.value)}>
          {mangaProjects.map((p) => <option key={p.id} value={p.id}>{p.title}</option>)}
        </select>
        <span className="text-xs text-muted">Narration and timing are preserved. Occupied slots ask before replacing.</span>
      </section>

      {/* Preview + item list */}
      <div className="grid gap-4 lg:grid-cols-[260px_1fr]">
        <aside className="rounded-sm border border-line bg-surface p-4">
          <h2 className="font-display text-sm font-bold">Preview</h2>
          {previewUrl ? (
            /* eslint-disable-next-line @next/next/no-img-element */
            <img src={previewUrl} alt="Generated panel preview" className="mt-3 w-full rounded-sm border border-line" />
          ) : (
            <p className="mt-3 text-xs text-muted">Click an eye icon to preview a completed panel.</p>
          )}
        </aside>
        <div className="rounded-sm border border-line bg-surface p-4 space-y-2">
          <h2 className="font-display text-sm font-bold">Panels</h2>
          {items.length === 0 && <p className="text-xs text-muted">No panels queued yet.</p>}
          {items.map((item) => (
            <div key={item.page_number} className="flex flex-wrap items-center gap-2 rounded-sm border border-line bg-background p-2 text-xs">
              <span className="font-mono font-semibold">{String(item.page_number).padStart(4, "0")}.png</span>
              <span className={`rounded-sm border px-1.5 py-0.5 ${statusClass(item.status)}`}>{item.status}</span>
              {item.width && item.height && <span className="text-muted">{item.width}×{item.height}</span>}
              {item.generation_seconds != null && <span className="text-muted">{item.generation_seconds}s</span>}
              {item.load_seconds != null && <span className="text-muted">load {item.load_seconds}s</span>}
              <span className="max-w-md truncate text-muted" title={item.prompt}>{item.prompt}</span>
              <div className="ml-auto flex gap-1">
                {item.status === "done" && (
                  <>
                    <button className={secondaryButton} onClick={() => showPreview(item.page_number)}>Preview</button>
                    <button className={secondaryButton} onClick={() => run(() => downloadPanel(item.page_number, item.filename), "download")}>Download</button>
                    <button className={primaryButton} onClick={() => run(() => importPanel(item.page_number), "import")}>Use in Manga</button>
                  </>
                )}
                {item.status === "error" && (
                  <button className={secondaryButton} disabled={active}
                          onClick={() => run(async () => { await api.imageGenRetryPage(item.page_number); }, "retry")}>
                    Retry page
                  </button>
                )}
              </div>
              {item.error && <p className="w-full text-error">{item.error}</p>}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
