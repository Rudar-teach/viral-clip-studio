"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { motion } from "framer-motion";
import { api, type Job, type Batch, type Clip } from "@/lib/api";
import {
  PipelineProgress,
  ClipGrid,
  PostCalendar,
  ClipEditor,
  PerformancePanel,
  UrlInput,
  MultiUrlInput,
  TrendTicker,
  ProjectsRail,
  Timeline,
  PublishControls,
} from "@/components";


export default function Dashboard() {
  const [activeJob, setActiveJob] = useState<Job | null>(null);
  const [jobIds, setJobIds] = useState<string[]>([]);
  const [batch, setBatch] = useState<Batch | null>(null);
  const [selectedBatchId, setSelectedBatchId] = useState<string | null>(null);
  const [editingClip, setEditingClip] = useState<Clip | null>(null);
  const [clipsError, setClipsError] = useState("");
  const pollRef = useRef<number | null>(null);

  const loadBatch = useCallback(
    (batchId?: string | null) => {
      api.clips("today", batchId).then((r) => {
        setBatch(r.batch);
        if (r.batch) setSelectedBatchId(r.batch.batch_id);
      }).catch(() => setClipsError("Could not load the batch."));
    },
    [],
  );

  // On load: today's first batch + any running jobs.
  useEffect(() => {
    (async () => {
      try {
        await loadBatch(selectedBatchId);
        const jobs = await api.jobs();
        const active = jobs.filter((j) => j.status === "running" || j.status === "queued");
        if (active.length) startPolling(active.map((j) => j.id));
      } catch {
        /* backend unreachable (not running / wrong host): show empty state */
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const startPolling = useCallback(
    (ids: string[]) => {
      setJobIds(ids);
      if (pollRef.current) window.clearInterval(pollRef.current);
      const tick = async () => {
        const still: string[] = [];
        let changed = false;
        for (const id of ids) {
          try {
            const j = await api.job(id);
            if (id === ids[0] || activeJob === null) setActiveJob(j);
            if (j.status === "running" || j.status === "queued") still.push(id);
            else changed = true;
          } catch {
            still.push(id);
          }
        }
        if (changed) loadBatch(selectedBatchId);
        if (still.length === 0) {
          if (pollRef.current) window.clearInterval(pollRef.current);
          setJobIds([]);
          setActiveJob(null);
        }
      };
      tick();
      pollRef.current = window.setInterval(tick, 2000);
      return () => {
        if (pollRef.current) window.clearInterval(pollRef.current);
      };
    },
    [activeJob, loadBatch, selectedBatchId],
  );

  const onRun = useCallback(
    async (url: string, limit: number) => {
      const { job_id } = await api.run(url, limit);
      setActiveJob({
        id: job_id, url, status: "queued", stage: "", progress: [],
        result: null, error: "", started_at: Date.now() / 1000, finished_at: null,
      });
      startPolling([job_id]);
    },
    [startPolling],
  );

  const onQueued = useCallback(
    (res: { job_ids: string[] }) => {
      if (res.job_ids.length) startPolling(res.job_ids);
    },
    [startPolling],
  );

  const onSelectBatch = useCallback(
    (batchId: string) => loadBatch(batchId),
    [loadBatch],
  );

  const refreshClips = useCallback(() => loadBatch(selectedBatchId), [loadBatch, selectedBatchId]);

  const [exporting, setExporting] = useState(false);
  const saveToDevice = useCallback(async () => {
    if (!selectedBatchId) return;
    setExporting(true);
    try {
      const blob = await api.exportBatchZip(selectedBatchId);
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = (blob as Blob & { name?: string }).name || "reels.zip";
      a.click();
      URL.revokeObjectURL(a.href);
    } catch (e) {
      console.error("export failed", e);
    } finally {
      setExporting(false);
    }
  }, [selectedBatchId]);

  const running = jobIds.length > 0;

  return (
    <motion.div
      initial={{ opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.2 }}
    >
      <nav aria-label="Mode" className="mb-6 grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
        <Link href="/" aria-current="page" className="rounded-sm border border-accent bg-accent/10 px-4 py-3">
          <span className="block font-display text-sm font-bold">YouTube → Shorts</span>
          <span className="mt-1 block text-xs text-muted">Cut captioned vertical reels from a video link.</span>
        </Link>
        <Link href="/manga" className="rounded-sm border border-line bg-surface px-4 py-3 hover:border-cyan/60">
          <span className="block font-display text-sm font-bold">Manga Story → Video</span>
          <span className="mt-1 block text-xs text-muted">Arrange panels, narration and music into a vertical recap.</span>
        </Link>
        <Link href="/voice-generation" className="rounded-sm border border-line bg-surface px-4 py-3 hover:border-cyan/60">
          <span className="block font-display text-sm font-bold">Voice Generation</span>
          <span className="mt-1 block text-xs text-muted">Generate local Hindi narration for manga pages.</span>
        </Link>
        <Link href="/image-generation" className="rounded-sm border border-line bg-surface px-4 py-3 hover:border-cyan/60">
          <span className="block font-display text-sm font-bold">Image Generation</span>
          <span className="mt-1 block text-xs text-muted">Generate local manga panels with ComfyUI.</span>
        </Link>
      </nav>

      <section className="mb-8 flex flex-col gap-4 border-b border-line pb-8">
        <UrlInput onRun={onRun} busy={running} />
        <MultiUrlInput onQueued={onQueued} disabled={running} />
      </section>

      <TrendTicker />

      {running && activeJob && <PipelineProgress job={activeJob} />}

      {activeJob?.status === "error" && (
        <div className="mb-8 rounded-lg border border-error/30 bg-error/5 p-4 text-sm">
          <p className="font-medium text-error">Run failed</p>
          <pre className="mt-2 max-h-48 overflow-auto whitespace-pre-wrap text-xs text-muted">
            {activeJob.error}
          </pre>
        </div>
      )}

      <section className="mt-8 flex flex-col gap-6">
        <ProjectsRail onSelect={onSelectBatch} selected={selectedBatchId} onChanged={refreshClips} />

        {clipsError && <p className="text-sm text-error">{clipsError}</p>}

        {batch && batch.clips.length > 0 ? (
          <>
            <Timeline batch={batch} />
            <div>
              <div className="mb-4 flex items-baseline justify-between">
                <h2 className="font-display text-xl font-bold tracking-tight">
                  Reels
                  <span className="ml-2 font-sans text-sm font-normal text-muted">
                    {batch.clips.length}
                  </span>
                </h2>
                <div className="flex gap-2">
                  <button
                    onClick={saveToDevice}
                    disabled={exporting}
                    className="rounded-sm bg-accent px-3 py-1.5 text-sm font-semibold text-background disabled:opacity-40"
                    title="Download every reel (video + captions + hashtags) as one ZIP"
                  >
                    {exporting ? "Preparing ZIP..." : "Save all to device"}
                  </button>
                  <button
                    onClick={refreshClips}
                    className="rounded-sm border border-line bg-surface px-3 py-1.5 text-sm text-muted hover:text-foreground"
                  >
                    Refresh
                  </button>
                </div>
              </div>
              <ClipGrid
                clips={batch.clips}
                batch={batch}
                onEdit={(c) => setEditingClip(c)}
                activeJobId={activeJob?.id}
              />
            </div>
            <PostCalendar batch={batch} clips={batch.clips} onChanged={refreshClips} />
            <PublishControls batch={batch} onChanged={refreshClips} />
            <PerformancePanel batch={batch} />
          </>
        ) : (
          !running && (
            <div className="rounded-lg border border-dashed border-line bg-surface p-10 text-center text-sm text-muted">
              No reels yet for this batch. Paste a link above and run the pipeline.
            </div>
          )
        )}
      </section>

      {editingClip && batch && (
        <ClipEditor
          clip={editingClip}
          batch={batch}
          onClose={() => setEditingClip(null)}
          onSaved={(c) => {
            setBatch((b) =>
              b ? { ...b, clips: b.clips.map((x) => (x.id === c.id ? { ...x, ...c } : x)) } : b,
            );
          }}
        />
      )}
    </motion.div>
  );
}
