"use client";

import { useState } from "react";
import { motion } from "framer-motion";
import { api } from "@/lib/api";
import { press } from "@/lib/motion";

const YT_RE =
  /^https?:\/\/(www\.|m\.)?(youtube\.com\/(watch\?.*v=|shorts\/|embed\/|live\/|broadcasts\/)[A-Za-z0-9_-]+|youtu\.be\/[A-Za-z0-9_-]+)\??(.*)?$/;

type Tier = { key: string; label: string; available: boolean; size_mb?: number };
type Qualities = {
  video_id: string;
  title: string;
  duration: number;
  uploader: string;
  heights: number[];
  tiers: Tier[];
};
type DlJob = {
  id: string; status: string; progress: number;
  filename: string; error: string;
};

function fmtDur(s: number) {
  if (!s) return "";
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  return (h ? `${h}:` : "") + `${m}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
}

export default function DownloadPage() {
  const [url, setUrl] = useState("");
  const [q, setQ] = useState<Qualities | null>(null);
  const [tier, setTier] = useState("best");
  const [busy, setBusy] = useState("");   // "info" | "downloading"
  const [job, setJob] = useState<DlJob | null>(null);
  const [err, setErr] = useState("");

  async function fetchInfo() {
    if (!YT_RE.test(url)) {
      setErr("Enter a valid YouTube link (watch, shorts, youtu.be, or live).");
      return;
    }
    setBusy("info"); setErr(""); setQ(null); setJob(null);
    try {
      const r = await api.dlQualities(url);
      setQ(r);
      // preselect the highest available non-best video tier, else best.
      const pick = [...(r.tiers ?? [])].reverse()
        .find((t) => t.available && t.key !== "best") ?? null;
      setTier(pick ? pick.key : "best");
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Could not read this video.");
    } finally {
      setBusy("");
    }
  }

  async function startDownload() {
    if (!q) return;
    setBusy("downloading"); setErr("");
    try {
      const { job_id } = await api.dlStart(url, tier);
      await poll(job_id);
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Could not start the download.");
      setBusy("");
    }
  }

  async function poll(id: string) {
    while (true) {
      const j = await api.dlStatus(id);
      setJob(j);
      if (j.status === "done" || j.status === "error") {
        if (j.status === "error") setErr(j.error || "Download failed.");
        setBusy("");
        break;
      }
      await new Promise((r) => setTimeout(r, 1500));
    }
  }

  async function downloadFile() {
    if (!job?.filename) return;
    try {
      const blob = await api.dlFile(job.id);
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = job.filename;
      a.click();
      URL.revokeObjectURL(a.href);
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Could not fetch the file.");
    }
  }

  return (
    <div className="mx-auto flex max-w-2xl flex-col gap-6">
      <div>
        <h1 className="font-display text-2xl font-bold">Download video</h1>
        <p className="mt-1 text-sm text-muted">
          Paste a YouTube link, choose a quality, and save it to your device —
          no clipping, just the source file.
        </p>
      </div>

      <div className="flex flex-col gap-2">
        <div className="flex gap-2">
          <input
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="https://youtube.com/watch?v=...  or  https://youtu.be/..."
            className="h-11 flex-1 rounded-sm border border-line bg-surface px-3 text-sm placeholder:text-muted/50"
          />
          <motion.button
            whileTap={press}
            onClick={fetchInfo}
            disabled={busy === "info" || !url}
            className="h-11 rounded-sm bg-accent px-4 text-sm font-semibold text-background disabled:opacity-40"
          >
            {busy === "info" ? "Reading…" : "Show qualities"}
          </motion.button>
        </div>
        {err && <p className="text-xs text-error">{err}</p>}
      </div>

      {q && (
        <div className="rounded-lg border border-line bg-surface p-4">
          <div className="relative h-32 overflow-hidden rounded-lg border border-line bg-foreground/90 mb-3">
            <div className="absolute inset-0 bg-black/40" />
            <div className="absolute inset-0 flex items-end p-3">
              <h2 className="text-lg font-display font-bold text-foreground drop-shadow-md">{q.title}</h2>
            </div>
          </div>
          <p className="mb-3 text-xs text-muted">
            {q.uploader && `${q.uploader} · `}{fmtDur(q.duration)}
            {q.heights.length > 0 && ` · up to ${Math.max(...q.heights)}p`}
          </p>

          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {q.tiers.filter((t) => t.available).map((t) => (
              <button
                key={t.key}
                onClick={() => setTier(t.key)}
                aria-pressed={tier === t.key}
                className={
                  "flex flex-col gap-1.5 rounded-lg border p-3 text-left text-sm transition-all " +
                  (tier === t.key
                    ? "border-amber bg-amber/10 text-foreground shadow-[0_0_0_2px_var(--amber)]"
                    : "border-line bg-background text-muted hover:border-accent/50")
                }
              >
                <span className="font-semibold">{t.label}</span>
                {typeof t.size_mb === "number" && t.size_mb > 0 && (
                  <span className="data-mono text-[11px] text-muted">≈{t.size_mb} MB</span>
                )}
              </button>
            ))}
          </div>

          <motion.button
            whileTap={press}
            onClick={startDownload}
            disabled={busy === "downloading"}
            className="mt-4 rounded-sm bg-accent px-4 py-2 text-sm font-semibold text-background disabled:opacity-40"
          >
            {busy === "downloading" ? "Downloading…" : `Download ${q.tiers.find((t) => t.key === tier)?.label}`}
          </motion.button>
        </div>
      )}

      {job && (job.status === "downloading" || job.status === "done" || job.status === "error") && (
        <div className="rounded-lg border border-line bg-surface p-4">
          {job.status === "downloading" && (
            <>
              <div className="mb-2 flex items-center justify-between text-xs">
                <span className="font-medium">Downloading {job.filename}…</span>
                <span className="text-muted">{job.progress}%</span>
              </div>
              <div className="h-2 overflow-hidden rounded-full bg-background">
                <div
                  className="h-full bg-accent transition-all"
                  style={{ width: `${job.progress}%` }}
                />
              </div>
              <p className="mt-2 text-[11px] text-muted">
                The file saves on this computer. Keep this tab open; when it
                hits 100% a download button appears.
              </p>
            </>
          )}
          {job.status === "done" && (
            <>
              <p className="mb-3 text-sm font-medium text-ok">
                ✅ {job.filename} is ready.
              </p>
              <motion.button
                whileTap={press}
                onClick={downloadFile}
                className="rounded-sm bg-accent px-4 py-2 text-sm font-semibold text-background"
              >
                Download to device
              </motion.button>
            </>
          )}
          {job.status === "error" && (
            <p className="text-sm text-error">{job.error || "Download failed."}</p>
          )}
        </div>
      )}
    </div>
  );
}
