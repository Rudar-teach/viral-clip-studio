"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type ChangeEvent } from "react";
import {
  api,
  type MangaProject,
  type VoiceGenerationMode,
  type VoicePageStatus,
  type VoiceProject,
  type VoiceProjectSummary,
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

interface EditorState {
  title: string;
  script: string;
  voice_description: string;
  gap_seconds: string;
  output_directory: string;
}

const emptyEditor: EditorState = {
  title: "",
  script: "",
  voice_description: "",
  gap_seconds: "0.35",
  output_directory: "",
};

function cleanError(error: unknown): string {
  const message = error instanceof Error ? error.message : String(error);
  const jsonStart = message.indexOf("{");
  if (jsonStart >= 0) {
    try {
      const parsed = JSON.parse(message.slice(jsonStart)) as { detail?: unknown };
      if (typeof parsed.detail === "string") return parsed.detail;
    } catch {
      /* Keep the original message. */
    }
  }
  return message.replace(/^API \d+:\s*/, "");
}

function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds)) return "—";
  const total = Math.round(seconds);
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
}

function statusClass(status: VoicePageStatus | string): string {
  if (status === "done") return "border-ok/60 bg-ok/10 text-ok";
  if (status === "running" || status === "queued") return "border-accent/60 bg-accent/10 text-accent-ink";
  if (status === "error") return "border-error/60 bg-error/10 text-error";
  if (status === "stale" || status === "paused") return "border-warn/60 bg-warn/10 text-warn";
  return "border-line bg-background text-muted";
}

function summaryFromProject(project: VoiceProject): VoiceProjectSummary {
  return {
    id: project.id,
    title: project.title,
    created_at: project.created_at,
    updated_at: project.updated_at,
    page_count: project.pages.length,
    done_count: project.pages.filter((page) => page.status === "done").length,
    failed_count: project.pages.filter((page) => page.status === "error").length,
    job: project.job,
    settings: project.settings,
  };
}

export default function VoicePage() {
  const { toast } = useToast();
  const [summaries, setSummaries] = useState<VoiceProjectSummary[]>([]);
  const [project, setProject] = useState<VoiceProject | null>(null);
  const [editor, setEditor] = useState<EditorState>(emptyEditor);
  const [createForm, setCreateForm] = useState<EditorState>(emptyEditor);
  const [pageDrafts, setPageDrafts] = useState<Record<string, string>>({});
  const [selectedPageIds, setSelectedPageIds] = useState<string[]>([]);
  const [mangaProjects, setMangaProjects] = useState<MangaProject[]>([]);
  const [selectedMangaId, setSelectedMangaId] = useState("");
  const [currentAudio, setCurrentAudio] = useState<{ label: string; url: string } | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [localBackendAvailable, setLocalBackendAvailable] = useState(true);
  const audioUrlsRef = useRef<Record<string, string>>({});
  const jobStatusRef = useRef<string>("idle");

  const active = project?.job.status === "queued" || project?.job.status === "running";
  const dirty = Boolean(project) && (
    editor.title !== project?.title ||
    editor.script !== project?.script ||
    editor.voice_description !== project?.settings.voice_description ||
    editor.gap_seconds !== String(project?.settings.gap_seconds) ||
    editor.output_directory !== project?.settings.output_directory
  );
  const pageDraftDirty = Boolean(project?.pages.some(
    (page) => (pageDrafts[page.id] ?? page.spoken_text) !== page.spoken_text,
  ));
  const allDone = Boolean(project?.pages.length) &&
    project?.pages.every((page) => page.status === "done" && page.audio_path);
  const failedCount = project?.pages.filter((page) => page.status === "error").length ?? 0;
  const progress = project?.job.total
    ? Math.min(100, Math.round((project.job.completed / project.job.total) * 100))
    : 0;

  function applyProject(next: VoiceProject, syncEditor = false) {
    setProject(next);
    jobStatusRef.current = next.job.status;
    const summary = summaryFromProject(next);
    setSummaries((previous) => {
      const exists = previous.some((item) => item.id === next.id);
      const updated = exists
        ? previous.map((item) => item.id === next.id ? summary : item)
        : [summary, ...previous];
      return updated.sort((a, b) => b.updated_at - a.updated_at);
    });
    setSelectedPageIds((previous) => previous.filter(
      (id) => next.pages.some((page) => page.id === id),
    ));
    if (syncEditor) {
      setEditor({
        title: next.title,
        script: next.script,
        voice_description: next.settings.voice_description,
        gap_seconds: String(next.settings.gap_seconds),
        output_directory: next.settings.output_directory,
      });
      setPageDrafts(Object.fromEntries(next.pages.map((page) => [page.id, page.spoken_text])));
      setSelectedPageIds([]);
      setCurrentAudio(null);
    }
  }

  function reportError(nextError: unknown) {
    const message = cleanError(nextError);
    setError(message);
    if (/Failed to fetch|NetworkError|Load failed|ERR_/i.test(message)) {
      setLocalBackendAvailable(false);
    }
    toast(message, "error");
  }

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const [voiceResult, mangaResult] = await Promise.allSettled([
          api.voiceProjects(),
          api.mangaProjects(),
        ]);
        if (cancelled) return;
        if (mangaResult.status === "fulfilled") {
          setMangaProjects(mangaResult.value);
          setSelectedMangaId(mangaResult.value[0]?.id ?? "");
        }
        if (voiceResult.status === "rejected") throw voiceResult.reason;
        setSummaries(voiceResult.value);
        if (voiceResult.value[0]) {
          const first = await api.voiceProject(voiceResult.value[0].id);
          if (!cancelled) applyProject(first, true);
        }
      } catch (nextError) {
        if (!cancelled) reportError(nextError);
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => { cancelled = true; };
    // Initial load only; state setters are stable.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => () => {
    Object.values(audioUrlsRef.current).forEach((url) => URL.revokeObjectURL(url));
  }, []);

  const projectId = project?.id;
  useEffect(() => {
    if (!projectId || !active) return;
    const timer = window.setInterval(async () => {
      try {
        const previousStatus = jobStatusRef.current;
        const next = await api.voiceProject(projectId);
        applyProject(next);
        if ((previousStatus === "queued" || previousStatus === "running") &&
            next.job.status !== "queued" && next.job.status !== "running") {
          if (next.job.status === "done") toast("Voice generation finished.", "success");
          else if (next.job.status === "error") toast("Voice generation needs attention.", "error");
          else toast(`Voice generation ${next.job.status}.`, "info");
        }
      } catch {
        /* Keep polling through transient local-network errors. */
      }
    }, 1500);
    return () => window.clearInterval(timer);
    // applyProject intentionally uses functional state updates.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId, active]);

  async function loadProject(id: string) {
    if (id === project?.id || busy) return;
    setBusy("select");
    setError("");
    try {
      applyProject(await api.voiceProject(id), true);
    } catch (nextError) {
      reportError(nextError);
    } finally {
      setBusy("");
    }
  }

  function parseGap(value: string): number {
    const gap = Number(value);
    if (!Number.isFinite(gap) || gap < 0 || gap > 5) {
      throw new Error("Gap must be between 0 and 5 seconds.");
    }
    return gap;
  }

  async function createProject() {
    setBusy("create");
    setError("");
    try {
      const created = await api.voiceCreateProject({
        title: createForm.title.trim() || undefined,
        script: createForm.script,
        voice_description: createForm.voice_description.trim() || undefined,
        gap_seconds: parseGap(createForm.gap_seconds),
        output_directory: createForm.output_directory.trim() || undefined,
      });
      applyProject(created, true);
      setCreateForm(emptyEditor);
      toast("Voice project created.", "success");
    } catch (nextError) {
      reportError(nextError);
    } finally {
      setBusy("");
    }
  }

  async function saveProject() {
    if (!project) return;
    setBusy("save");
    setError("");
    try {
      const saved = await api.voiceUpdateProject(project.id, {
        title: editor.title,
        script: editor.script,
        settings: {
          voice_description: editor.voice_description,
          gap_seconds: parseGap(editor.gap_seconds),
          output_directory: editor.output_directory,
        },
      });
      applyProject(saved, true);
      toast("Voice project saved.", "success");
    } catch (nextError) {
      reportError(nextError);
    } finally {
      setBusy("");
    }
  }

  async function importScript(event: ChangeEvent<HTMLInputElement>, target: "create" | "editor") {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    try {
      const script = await file.text();
      if (target === "create") {
        setCreateForm((previous) => ({
          ...previous,
          script,
          title: previous.title || file.name.replace(/\.(txt|md)$/i, ""),
        }));
      } else {
        setEditor((previous) => ({ ...previous, script }));
      }
      toast(`Imported ${file.name}.`, "success");
    } catch (nextError) {
      reportError(nextError);
    }
  }

  async function generate(mode: VoiceGenerationMode, pageIds?: string[], preferCpu = false) {
    if (!project) return;
    if (dirty || pageDraftDirty) {
      toast("Save your script and page edits before generating.", "warn");
      return;
    }
    setBusy(`generate-${mode}`);
    setError("");
    try {
      const next = await api.voiceGenerate(project.id, mode, pageIds, preferCpu);
      applyProject(next);
      toast(next.job.status === "done" ? "Voice generation finished." : "Voice generation started.", "success");
    } catch (nextError) {
      reportError(nextError);
    } finally {
      setBusy("");
    }
  }

  async function jobAction(action: "pause" | "resume" | "resume_cpu" | "cancel" | "retry") {
    if (!project) return;
    setBusy(action);
    setError("");
    try {
      const next = action === "pause"
        ? await api.voicePause(project.id)
        : action === "resume" || action === "resume_cpu"
          ? await api.voiceResume(project.id, action === "resume_cpu")
          : action === "cancel"
            ? await api.voiceCancel(project.id)
            : await api.voiceRetryFailed(project.id);
      applyProject(next);
      toast(`Voice generation ${next.job.status}.`, "info");
    } catch (nextError) {
      reportError(nextError);
    } finally {
      setBusy("");
    }
  }

  async function savePage(pageId: string) {
    if (!project) return;
    setBusy(`page-${pageId}`);
    setError("");
    try {
      const next = await api.voiceUpdatePage(project.id, pageId, pageDrafts[pageId] ?? "");
      applyProject(next);
      setPageDrafts(Object.fromEntries(next.pages.map((page) => [page.id, page.spoken_text])));
      toast("Page text saved.", "success");
    } catch (nextError) {
      reportError(nextError);
    } finally {
      setBusy("");
    }
  }

  async function playAudio(key: string, label: string, fetchBlob: () => Promise<Blob>) {
    const existing = audioUrlsRef.current[key];
    if (existing) {
      setCurrentAudio({ label, url: existing });
      return;
    }
    setBusy(`audio-${key}`);
    try {
      const url = URL.createObjectURL(await fetchBlob());
      audioUrlsRef.current[key] = url;
      setCurrentAudio({ label, url });
    } catch (nextError) {
      reportError(nextError);
    } finally {
      setBusy("");
    }
  }

  async function downloadBlob(filename: string, fetchBlob: () => Promise<Blob>) {
    setBusy(`download-${filename}`);
    try {
      const url = URL.createObjectURL(await fetchBlob());
      const link = document.createElement("a");
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (nextError) {
      reportError(nextError);
    } finally {
      setBusy("");
    }
  }

  async function combineNarration() {
    if (!project) return;
    setBusy("combine");
    setError("");
    try {
      applyProject(await api.voiceCombine(project.id));
      toast("Combined narration is ready.", "success");
    } catch (nextError) {
      reportError(nextError);
    } finally {
      setBusy("");
    }
  }

  async function useInManga() {
    if (!project || !selectedMangaId) return;
    setBusy("use-in-manga");
    setError("");
    try {
      const result = await api.voiceUseInManga(project.id, selectedMangaId);
      setMangaProjects((previous) => previous.map(
        (item) => item.id === result.project.id ? result.project : item,
      ));
      applyProject(await api.voiceProject(project.id));
      toast(`Narration added to ${result.project.title}.`, "success");
    } catch (nextError) {
      reportError(nextError);
    } finally {
      setBusy("");
    }
  }

  async function deleteProject() {
    if (!project || active) return;
    if (!window.confirm(`Delete voice project “${project.title}”? Generated audio files will be kept.`)) return;
    setBusy("delete");
    try {
      await api.voiceDeleteProject(project.id);
      const remaining = summaries.filter((item) => item.id !== project.id);
      setSummaries(remaining);
      if (remaining[0]) applyProject(await api.voiceProject(remaining[0].id), true);
      else {
        setProject(null);
        setEditor(emptyEditor);
        setPageDrafts({});
        setSelectedPageIds([]);
        setCurrentAudio(null);
      }
      toast("Voice project deleted. Audio files were kept.", "success");
    } catch (nextError) {
      reportError(nextError);
    } finally {
      setBusy("");
    }
  }

  return (
    <main className="mx-auto w-full max-w-7xl px-4 py-8 sm:px-6">
      <header className="mb-6 flex flex-wrap items-end justify-between gap-4 border-b border-line pb-6">
        <div>
          <p className="data-mono text-xs uppercase tracking-widest text-cyan">Local Hindi narration</p>
          <h1 className="mt-2 font-display text-3xl font-bold">Voice Generation</h1>
          <p className="mt-2 max-w-3xl text-sm text-muted">
            Paste or import a page-by-page script, generate narration locally, then send the combined WAV to a Manga project.
          </p>
        </div>
        <nav className="flex gap-2" aria-label="Studio modes">
          <Link href="/" className={secondaryButton}>Shorts</Link>
          <Link href="/manga" className={secondaryButton}>Manga</Link>
        </nav>
      </header>

      {error && (
        <div role="alert" className="mb-5 rounded-sm border border-error/60 bg-error/10 px-4 py-3 text-sm text-error">
          {error}
        </div>
      )}

      {!localBackendAvailable && (
        <div role="alert" className="mb-5 rounded-sm border border-warn/60 bg-warn/10 px-4 py-3 text-sm text-foreground">
          <h2 className="font-semibold">Open the local app to generate voice</h2>
          <p className="mt-1 text-muted">
            This page could not reach the loopback voice backend on this computer, so generation is disabled here. Start the local backend and frontend, then open{" "}
            <a className="text-cyan hover:underline" href="http://localhost:3000/voice-generation">
              localhost:3000/voice-generation
            </a>.
          </p>
          <p className="mt-1 text-muted">Your script and generated audio stay on this computer and are not sent through Vercel.</p>
        </div>
      )}

      {loading ? (
        <div className="grid gap-4 lg:grid-cols-[320px_1fr]">
          <div className="skeleton h-80" />
          <div className="skeleton h-80" />
        </div>
      ) : (
        <div className="grid items-start gap-5 lg:grid-cols-[320px_minmax(0,1fr)]">
          <aside className="space-y-5">
            <section className="rounded-sm border border-line bg-surface p-4">
              <h2 className="font-display text-lg font-bold">Voice projects</h2>
              <div className="mt-3 space-y-2">
                {summaries.length === 0 && <p className="text-sm text-muted">No voice projects yet.</p>}
                {summaries.map((summary) => (
                  <button
                    key={summary.id}
                    type="button"
                    onClick={() => loadProject(summary.id)}
                    disabled={Boolean(busy)}
                    className={`w-full rounded-sm border px-3 py-2 text-left disabled:opacity-50 ${
                      summary.id === project?.id
                        ? "border-cyan/70 bg-cyan/10"
                        : "border-line bg-background hover:border-cyan/50"
                    }`}
                  >
                    <span className="block truncate text-sm font-semibold">{summary.title}</span>
                    <span className="mt-1 block text-xs text-muted">
                      {summary.done_count}/{summary.page_count} pages done
                      {summary.failed_count ? ` · ${summary.failed_count} failed` : ""}
                      {` · ${summary.job.status}`}
                    </span>
                  </button>
                ))}
              </div>
            </section>

            <section className="rounded-sm border border-line bg-surface p-4">
              <h2 className="font-display text-lg font-bold">New project</h2>
              <div className="mt-3 space-y-3">
                <label className="block text-xs font-semibold uppercase tracking-wide text-muted">
                  Title
                  <input
                    className={`${inputClass} mt-1 normal-case tracking-normal`}
                    value={createForm.title}
                    onChange={(event) => setCreateForm({ ...createForm, title: event.target.value })}
                    placeholder="Chapter narration"
                  />
                </label>
                <label className="block text-xs font-semibold uppercase tracking-wide text-muted">
                  Script
                  <textarea
                    className={`${inputClass} mt-1 min-h-40 normal-case tracking-normal`}
                    value={createForm.script}
                    onChange={(event) => setCreateForm({ ...createForm, script: event.target.value })}
                    placeholder={"Page 1\nपहला पेज...\n\nPage 2\nदूसरा पेज..."}
                  />
                </label>
                <label className="block text-sm text-muted">
                  Import .txt or .md
                  <input
                    type="file"
                    accept=".txt,.md,text/plain,text/markdown"
                    className="mt-1 block w-full text-sm"
                    onChange={(event) => importScript(event, "create")}
                  />
                </label>
                <label className="block text-xs font-semibold uppercase tracking-wide text-muted">
                  Voice description (optional)
                  <textarea
                    className={`${inputClass} mt-1 min-h-20 normal-case tracking-normal`}
                    value={createForm.voice_description}
                    onChange={(event) => setCreateForm({ ...createForm, voice_description: event.target.value })}
                    placeholder="Leave blank for the default Hindi narrator"
                  />
                </label>
                <div className="grid grid-cols-[110px_1fr] gap-2">
                  <label className="block text-xs font-semibold uppercase tracking-wide text-muted">
                    Gap (sec)
                    <input
                      type="number" min="0" max="5" step="0.05"
                      className={`${inputClass} mt-1 normal-case tracking-normal`}
                      value={createForm.gap_seconds}
                      onChange={(event) => setCreateForm({ ...createForm, gap_seconds: event.target.value })}
                    />
                  </label>
                  <label className="block text-xs font-semibold uppercase tracking-wide text-muted">
                    Output folder
                    <input
                      className={`${inputClass} mt-1 normal-case tracking-normal`}
                      value={createForm.output_directory}
                      onChange={(event) => setCreateForm({ ...createForm, output_directory: event.target.value })}
                      placeholder="Blank uses the local default"
                    />
                  </label>
                </div>
                <button type="button" className={`${primaryButton} w-full`} disabled={!localBackendAvailable || Boolean(busy)} onClick={createProject}>
                  {busy === "create" ? "Creating…" : "Create voice project"}
                </button>
              </div>
            </section>
          </aside>

          {!project ? (
            <section className="rounded-sm border border-line bg-surface p-8 text-center">
              <h2 className="font-display text-xl font-bold">Create your first narration project</h2>
              <p className="mx-auto mt-2 max-w-xl text-sm text-muted">
                Use Page 1, Page 2, and similar markers in the script. Speaker labels, timestamps, markdown, and image filenames are cleaned before synthesis.
              </p>
            </section>
          ) : (
            <div className="min-w-0 space-y-5">
              <section className="rounded-sm border border-line bg-surface p-4 sm:p-5">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <h2 className="font-display text-xl font-bold">Script and voice</h2>
                    <p className="mt-1 text-xs text-muted">Model: {project.settings.model_id} · runs locally</p>
                  </div>
                  <button type="button" className={dangerButton} disabled={active || Boolean(busy)} onClick={deleteProject}>
                    Delete project
                  </button>
                </div>
                <div className="mt-4 space-y-3">
                  <label className="block text-xs font-semibold uppercase tracking-wide text-muted">
                    Title
                    <input className={`${inputClass} mt-1 normal-case tracking-normal`} value={editor.title} disabled={active}
                      onChange={(event) => setEditor({ ...editor, title: event.target.value })} />
                  </label>
                  <label className="block text-xs font-semibold uppercase tracking-wide text-muted">
                    Script
                    <textarea className={`${inputClass} mt-1 min-h-56 normal-case tracking-normal`} value={editor.script} disabled={active}
                      onChange={(event) => setEditor({ ...editor, script: event.target.value })} />
                  </label>
                  <label className="block text-sm text-muted">
                    Replace script from .txt or .md
                    <input type="file" accept=".txt,.md,text/plain,text/markdown" disabled={active}
                      className="mt-1 block w-full text-sm" onChange={(event) => importScript(event, "editor")} />
                  </label>
                  <label className="block text-xs font-semibold uppercase tracking-wide text-muted">
                    Voice description
                    <textarea className={`${inputClass} mt-1 min-h-24 normal-case tracking-normal`} value={editor.voice_description} disabled={active}
                      onChange={(event) => setEditor({ ...editor, voice_description: event.target.value })} />
                  </label>
                  <div className="grid gap-3 sm:grid-cols-[140px_1fr]">
                    <label className="block text-xs font-semibold uppercase tracking-wide text-muted">
                      Gap between pages (sec)
                      <input type="number" min="0" max="5" step="0.05" disabled={active}
                        className={`${inputClass} mt-1 normal-case tracking-normal`} value={editor.gap_seconds}
                        onChange={(event) => setEditor({ ...editor, gap_seconds: event.target.value })} />
                    </label>
                    <label className="block text-xs font-semibold uppercase tracking-wide text-muted">
                      Output folder
                      <input className={`${inputClass} mt-1 normal-case tracking-normal`} value={editor.output_directory} disabled={active}
                        onChange={(event) => setEditor({ ...editor, output_directory: event.target.value })} />
                    </label>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <button type="button" className={primaryButton} disabled={!dirty || active || Boolean(busy)} onClick={saveProject}>
                      {busy === "save" ? "Saving…" : "Save script and settings"}
                    </button>
                    {dirty && <span className="text-sm text-warn">Unsaved changes — save before generating.</span>}
                  </div>
                </div>
              </section>

              <section className="rounded-sm border border-line bg-surface p-4 sm:p-5">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <h2 className="font-display text-xl font-bold">Generation</h2>
                    <p className="mt-1 text-sm text-muted">
                      {project.job.stage || "Ready"} · {project.job.completed}/{project.job.total} in current job
                      {project.job.failed ? ` · ${project.job.failed} failed` : ""}
                    </p>
                    <p className="mt-1 text-sm text-muted">
                      Device:{" "}
                      {project.job.device?.startsWith("cuda")
                        ? `GPU${project.job.device_name ? ` — ${project.job.device_name}` : ""}`
                        : project.job.device === "cpu"
                          ? "CPU"
                          : project.job.device_name || "Not started yet"}
                    </p>
                  </div>
                  <span className={`rounded-sm border px-2 py-1 text-xs font-semibold ${statusClass(project.job.status)}`}>
                    {project.job.status}
                  </span>
                </div>
                <div className="mt-3 h-2 overflow-hidden rounded-sm bg-background" aria-label="Generation progress">
                  <div className="h-full bg-accent transition-all" style={{ width: `${progress}%` }} />
                </div>
                {project.job.error && <p className="mt-3 text-sm text-error">{project.job.error}</p>}
                {project.job.combined_error && <p className="mt-3 text-sm text-warn">{project.job.combined_error}</p>}
                <div className="mt-4 flex flex-wrap gap-2">
                  <button type="button" className={primaryButton} disabled={!localBackendAvailable || active || Boolean(busy) || !project.pages.length} onClick={() => generate("sample")}>
                    Generate sample
                  </button>
                  <button type="button" className={secondaryButton} disabled={!localBackendAvailable || active || Boolean(busy) || !project.pages.length} onClick={() => generate("all")}>
                    Generate all pages
                  </button>
                  <button type="button" className={secondaryButton} disabled={!localBackendAvailable || active || Boolean(busy) || selectedPageIds.length === 0} onClick={() => generate("selected", selectedPageIds)}>
                    Generate selected ({selectedPageIds.length})
                  </button>
                  <button type="button" className={secondaryButton} disabled={!localBackendAvailable || active || Boolean(busy) || failedCount === 0} onClick={() => jobAction("retry")}>
                    Retry failed ({failedCount})
                  </button>
                  {active && (
                    <button type="button" className={secondaryButton} disabled={Boolean(busy)} onClick={() => jobAction("pause")}>
                      Pause
                    </button>
                  )}
                  {(project.job.status === "paused" || project.job.status === "error" || project.job.status === "cancelled") && (
                    <button type="button" className={primaryButton} disabled={Boolean(busy)} onClick={() => jobAction("resume")}>
                      Resume
                    </button>
                  )}
                  {(project.job.status === "paused" || project.job.status === "error" || project.job.status === "cancelled") &&
                    /cuda|gpu/i.test(project.job.error || "") && (
                      <button type="button" className={secondaryButton} disabled={Boolean(busy)} onClick={() => jobAction("resume_cpu")}>
                        Retry on CPU
                      </button>
                    )}
                  {(active || project.job.status === "paused") && (
                    <button type="button" className={dangerButton} disabled={Boolean(busy)} onClick={() => jobAction("cancel")}>
                      Cancel
                    </button>
                  )}
                </div>
                {currentAudio && (
                  <div className="mt-4 rounded-sm border border-line bg-background p-3">
                    <p className="mb-2 text-sm font-semibold">{currentAudio.label}</p>
                    <audio key={currentAudio.url} className="w-full" controls autoPlay src={currentAudio.url} />
                  </div>
                )}
              </section>

              <section className="rounded-sm border border-line bg-surface p-4 sm:p-5">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <h2 className="font-display text-xl font-bold">Pages</h2>
                    <p className="mt-1 text-sm text-muted">{project.pages.length} parsed pages. Edit spoken text, select pages, then regenerate only what changed.</p>
                  </div>
                  <div className="flex gap-2">
                    <button type="button" className={secondaryButton} disabled={active || !project.pages.length}
                      onClick={() => setSelectedPageIds(project.pages.map((page) => page.id))}>Select all</button>
                    <button type="button" className={secondaryButton} disabled={active || selectedPageIds.length === 0}
                      onClick={() => setSelectedPageIds([])}>Clear</button>
                  </div>
                </div>
                <div className="mt-4 space-y-3">
                  {project.pages.length === 0 && <p className="text-sm text-muted">Save a script with page markers to create pages.</p>}
                  {project.pages.map((page) => {
                    const draft = pageDrafts[page.id] ?? page.spoken_text;
                    const pageDirty = draft !== page.spoken_text;
                    const audioKey = `page-${page.id}-${page.generated_at ?? "none"}`;
                    return (
                      <article key={page.id} className="rounded-sm border border-line bg-background p-4">
                        <div className="flex flex-wrap items-center justify-between gap-3">
                          <label className="flex items-center gap-2 font-semibold">
                            <input type="checkbox" disabled={active} checked={selectedPageIds.includes(page.id)}
                              onChange={(event) => setSelectedPageIds((previous) => event.target.checked
                                ? [...previous, page.id]
                                : previous.filter((id) => id !== page.id))} />
                            Page {page.page_number}
                          </label>
                          <span className={`rounded-sm border px-2 py-1 text-xs font-semibold ${statusClass(page.status)}`}>{page.status}</span>
                        </div>
                        <textarea
                          aria-label={`Spoken text for page ${page.page_number}`}
                          className={`${inputClass} mt-3 min-h-24 bg-surface`}
                          value={draft}
                          disabled={active}
                          onChange={(event) => setPageDrafts({ ...pageDrafts, [page.id]: event.target.value })}
                        />
                        {page.original_text && page.original_text !== page.spoken_text && (
                          <details className="mt-2 text-sm text-muted">
                            <summary className="cursor-pointer">Original script text</summary>
                            <p className="mt-1 whitespace-pre-wrap">{page.original_text}</p>
                          </details>
                        )}
                        <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted">
                          <span>Duration {formatDuration(page.duration)}</span>
                          <span>Attempts {page.attempts}</span>
                          {page.sample_rate && <span>{page.sample_rate} Hz</span>}
                          {page.audio_filename && <span className="break-all">{page.audio_filename}</span>}
                        </div>
                        {page.error && <p className="mt-2 text-sm text-error">{page.error}</p>}
                        <div className="mt-3 flex flex-wrap gap-2">
                          <button type="button" className={secondaryButton} disabled={!pageDirty || active || Boolean(busy)} onClick={() => savePage(page.id)}>
                            Save page text
                          </button>
                          <button type="button" className={secondaryButton} disabled={active || Boolean(busy) || pageDirty} onClick={() => generate("selected", [page.id])}>
                            Generate this page
                          </button>
                          {page.audio_path && (
                            <>
                              <button type="button" className={secondaryButton} disabled={Boolean(busy)}
                                onClick={() => playAudio(audioKey, `Page ${page.page_number}`, () => api.voicePageAudioBlob(project.id, page.id))}>
                                Play
                              </button>
                              <button type="button" className={secondaryButton} disabled={Boolean(busy)}
                                onClick={() => downloadBlob(page.audio_filename || `${String(page.page_number).padStart(4, "0")}.wav`, () => api.voicePageAudioBlob(project.id, page.id))}>
                                Download WAV
                              </button>
                            </>
                          )}
                        </div>
                      </article>
                    );
                  })}
                </div>
              </section>

              <section className="rounded-sm border border-line bg-surface p-4 sm:p-5">
                <h2 className="font-display text-xl font-bold">Combined narration</h2>
                {project.combined ? (
                  <div className="mt-3 space-y-1 text-sm text-muted">
                    <p className="break-all text-foreground">{project.combined.audio_path}</p>
                    <p className="break-all">Timing: {project.combined.timing_path}</p>
                    <p>Duration {formatDuration(project.combined.total_duration)}{project.combined.stale ? " · stale — recombine after changes" : ""}</p>
                  </div>
                ) : (
                  <p className="mt-2 text-sm text-muted">Generate every page, then combine them with the selected gap and timing CSV.</p>
                )}
                <div className="mt-4 flex flex-wrap gap-2">
                  <button type="button" className={primaryButton}
                    disabled={!allDone || active || Boolean(busy) || Boolean(project.combined && !project.combined.stale)}
                    onClick={combineNarration}>
                    {project.combined?.stale ? "Recombine narration" : "Combine narration"}
                  </button>
                  {project.combined && (
                    <>
                      <button type="button" className={secondaryButton} disabled={Boolean(busy)}
                        onClick={() => playAudio(`combined-${project.combined?.created_at}`, "Combined narration", () => api.voiceCombinedAudioBlob(project.id))}>
                        Play combined
                      </button>
                      <button type="button" className={secondaryButton} disabled={Boolean(busy)}
                        onClick={() => downloadBlob(project.combined?.audio_filename || "narration.wav", () => api.voiceCombinedAudioBlob(project.id))}>
                        Download WAV
                      </button>
                      <button type="button" className={secondaryButton} disabled={Boolean(busy)}
                        onClick={() => downloadBlob(project.combined?.timing_filename || "narration.csv", () => api.voiceCombinedTimingBlob(project.id))}>
                        Download timing CSV
                      </button>
                    </>
                  )}
                </div>
                <div className="mt-5 grid gap-2 border-t border-line pt-4 sm:grid-cols-[1fr_auto] sm:items-end">
                  <label className="block text-xs font-semibold uppercase tracking-wide text-muted">
                    Manga project
                    <select className={`${inputClass} mt-1 normal-case tracking-normal`} value={selectedMangaId}
                      onChange={(event) => setSelectedMangaId(event.target.value)} disabled={mangaProjects.length === 0}>
                      {mangaProjects.length === 0 && <option value="">No Manga projects found</option>}
                      {mangaProjects.map((manga) => (
                        <option key={manga.id} value={manga.id}>{manga.title}</option>
                      ))}
                    </select>
                  </label>
                  <button type="button" className={primaryButton}
                    disabled={!allDone || active || Boolean(busy) || !selectedMangaId || dirty || pageDraftDirty}
                    onClick={useInManga}>
                    Use in Manga
                  </button>
                </div>
                <p className="mt-2 text-xs text-muted">
                  This copies the combined WAV into the Manga project, selects it as narration, and enables fit-to-audio. <Link href="/manga" className="text-cyan hover:underline">Open Manga editor</Link>
                </p>
              </section>
            </div>
          )}
        </div>
      )}
    </main>
  );
}
