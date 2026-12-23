"use client";

import { useCallback, useEffect, useState } from "react";
import { motion } from "framer-motion";
import { api, type Batch } from "@/lib/api";
import { press } from "@/lib/motion";
import { InstagramAuth } from "./instagram-auth";

interface PublishResult {
  index?: number;
  video_id?: string;
  status?: string;
}

export function PublishControls({
  batch,
  onChanged,
}: {
  batch: Batch;
  onChanged: () => Promise<void> | void;
}) {
  const [busy, setBusy] = useState(false);
  const [busyIg, setBusyIg] = useState(false);
  const [result, setResult] = useState<{
    platform: "youtube" | "instagram";
    pattern?: string;
    dry_run: boolean;
    results: PublishResult[];
  } | null>(null);
  const [error, setError] = useState("");

  // Instagram connection state + caption template, so "Upload to Instagram"
  // can either publish or open the link-the-account panel inline.
  const [igLinked, setIgLinked] = useState(false);
  const [igLinkedChecked, setIgLinkedChecked] = useState(false);
  const [showIgAuth, setShowIgAuth] = useState(false);
  const [template, setTemplate] = useState("");

  useEffect(() => {
    api.igAuth().then((s) => setIgLinked(s.configured)).catch(() => {});
    setIgLinkedChecked(true);
    api.getSettings().then((s) => setTemplate(s.ig?.caption_template ?? "")).catch(() => {});
  }, []);

  const refreshIgLinked = useCallback(() => {
    api.igAuth().then((s) => setIgLinked(s.configured)).catch(() => {});
  }, []);

  const patternLabel =
    batch.publish_pattern === "B"
      ? "Staged flip (private now, public at the scheduled time)"
      : "Burst public (all public at once)";

  async function doPublish(dryRun: boolean) {
    setBusy(true);
    setError("");
    setResult(null);
    try {
      const res = await api.publish(batch.date, dryRun);
      setResult({
        platform: "youtube",
        pattern: res.pattern ?? batch.publish_pattern,
        dry_run: res.dry_run ?? dryRun,
        results: res.results ?? [],
      });
      await onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : "YouTube publish request failed.");
    } finally {
      setBusy(false);
    }
  }

  // One-by-one live upload: reel 1 posts, then reel 2, ... so the panel
  // shows "reel 5 of 20 - uploading" instead of a black-box wait.
  const [igUploads, setIgUploads] = useState<Array<{ id: string; index: number; status: string }>>([]);
  const [igCurrent, setIgCurrent] = useState(-1);

  async function doPublishIg(dryRun: boolean) {
    setBusyIg(true);
    setError("");
    setResult(null);
    // Meta fetches each clip by URL, so point it at this backend's clip file
    // endpoint. On a real public deploy, set PUBLISH_BASE_URL in the backend.
    const base =
      (typeof window !== "undefined" &&
        (window.localStorage.getItem("VIRALSTUDIO_BASE_URL") as string)) ||
      "http://127.0.0.1:8000";
    const tmpl = template.trim() || undefined;
    if (dryRun) {
      try {
        const res = await api.publishIg(batch.date, true, base, tmpl);
        setResult({
          platform: "instagram",
          dry_run: true,
          results: res.results ?? [],
        });
      } catch (e) {
        setError(e instanceof Error ? e.message : "Instagram dry-run failed.");
      } finally {
        setBusyIg(false);
      }
      return;
    }
    setIgUploads([]);
    const local: Array<{ id: string; index: number; status: string }> = [];
    try {
      for (let i = 0; i < batch.clips.length; i++) {
        const clip = batch.clips[i];
        setIgCurrent(i);
        try {
          const r = await api.igPublishClip(batch.batch_id, clip.id, base, tmpl);
          local.push({ id: clip.id, index: i, status: r.status });
        } catch (e) {
          local.push({ id: clip.id, index: i,
                       status: `error: ${e instanceof Error ? e.message.slice(0, 80) : "failed"}` });
        }
        setIgUploads(local.slice());
      }
      const ok = local.filter((u) => u.status === "public").length;
      setResult({
        platform: "instagram",
        dry_run: false,
        results: local.map((u) => ({ index: u.index, status: u.status })),
      });
      if (ok < local.length)
        setError(`${local.length - ok} of ${local.length} reels failed - see the list below.`);
      await onChanged();
    } finally {
      setIgCurrent(-1);
      setBusyIg(false);
    }
  }

  const pendingFlip = batch.clips.filter((c) => c.status === "private").length;
  const scheduledCount = batch.clips.filter((c) => c.post_at).length;
  const igBusy = busyIg;
  const ytBusy = busy;

  return (
    <section
      aria-label="Upload destinations"
      className="mt-8 rounded-lg border border-line bg-surface p-5"
    >
      <div className="mb-4 flex flex-col gap-1">
        <h3 className="font-display text-lg font-bold tracking-tight">
          Where to upload
        </h3>
        <p className="text-xs text-muted">
          {batch.clips.length} reels are staged. Pick one, or both.
        </p>
      </div>

      {error && <p className="mb-4 rounded-md border border-error/30 bg-error/5 p-3 text-sm text-error">{error}</p>}

      {result && (
        <div className="mb-4 rounded-md border border-line bg-background p-3">
          <p className="mb-2 text-xs font-semibold capitalize">
            {result.platform}: {result.dry_run ? "dry run, no uploads made" : "published"}
            {" - "}
            {result.results.length} clips
          </p>
          {result.results.length > 0 && (
            <ul className="space-y-1 text-xs">
              {result.results.map((r, i) => (
                <li key={i} className="flex justify-between font-mono">
                  <span className="text-muted">clip #{r.index ?? i}</span>
                  <span>{r.video_id ?? "-"}</span>
                  <span className={r.status === "public" ? "text-ok" : "text-muted"}>
                    {r.status}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {/* -------------------------------------------------- YouTube option */}
      <div className="rounded-md border border-line p-4">
        <div className="mb-1 flex flex-wrap items-baseline gap-x-2">
          <span className="font-display text-base font-bold tracking-tight">
            YouTube
          </span>
          <span className="text-xs text-muted">{patternLabel}</span>
        </div>
        <p className="mb-3 text-xs text-muted">
          {scheduledCount > 0
            ? `${scheduledCount} reels have their own slot - each flips public when its time comes (the rest wait until ${batch.publish_time}).`
            : pendingFlip > 0
              ? `${pendingFlip} reels staged private - they go public together at ${batch.publish_time}.`
              : "Uploads the staged batch to your channel."}
        </p>
        <div className="flex flex-wrap gap-2">
          <motion.button
            whileTap={press}
            disabled={ytBusy}
            onClick={() => doPublish(true)}
            className="rounded-sm border border-line bg-surface px-4 py-2 text-sm font-medium text-foreground disabled:opacity-40"
          >
            Dry-run
          </motion.button>
          <motion.button
            whileTap={press}
            disabled={ytBusy}
            onClick={() => doPublish(false)}
            className="rounded-sm bg-ok px-4 py-2 text-sm font-semibold text-background disabled:opacity-40"
          >
            {ytBusy ? "Publishing..." : "Upload to YouTube"}
          </motion.button>
        </div>
      </div>

      {/* -------------------------------------------------- Instagram option */}
      <div className="mt-3 rounded-md border border-line p-4">
        <div className="mb-1 flex flex-wrap items-baseline gap-x-2">
          <span className="font-display text-base font-bold tracking-tight">
            Instagram
          </span>
          <span className="text-xs text-muted">
            {igLinked
              ? "Reels via your linked account"
              : igLinkedChecked
                ? "Not connected yet - clicking below opens the connection panel"
                : "Checking connection..."}
          </span>
        </div>
        <p className="mb-3 text-xs text-muted">
          Uploads every staged reel to your Instagram account with its caption
          and hashtags.
          {batch.ig_bundle ? " A manual bundle is also ready: ig_bundle.zip." : ""}
        </p>

        {/* Caption template: reshape every reel's caption before upload. */}
        <label className="mb-3 flex flex-col gap-1">
          <span className="text-[11px] text-muted">
            Caption template (optional - placeholders:{" "}
            <code className="font-mono">{`{hook} {takeaway} {hashtags}`}</code>)
          </span>
          <textarea
            value={template}
            onChange={(e) => setTemplate(e.target.value)}
            onBlur={() => api.patchSettings({ ig: { caption_template: template } }).catch(() => {})}
            placeholder="🔥 {hook} - watch till the end! {hashtags}"
            rows={2}
            className="rounded-sm border border-line bg-background px-2 py-1.5 text-xs focus:border-cyan focus:outline-none"
          />
        </label>

        <div className="flex flex-wrap items-center gap-2">
          <motion.button
            whileTap={press}
            disabled={igBusy}
            onClick={() => (igLinked ? doPublishIg(false) : setShowIgAuth(true))}
            className="rounded-sm bg-ok px-4 py-2 text-sm font-semibold text-background disabled:opacity-40"
          >
            {igBusy ? "Uploading..." : "Upload to Instagram"}
          </motion.button>
          {igLinked && (
            <motion.button
              whileTap={press}
              disabled={igBusy}
              onClick={() => doPublishIg(true)}
              className="rounded-sm border border-line bg-surface px-4 py-2 text-sm font-medium text-foreground disabled:opacity-40"
            >
              Dry-run
            </motion.button>
          )}
          {igLinked && (
            <button
              onClick={() => setShowIgAuth((v) => !v)}
              className="text-xs text-cyan underline-offset-2 hover:underline"
            >
              {showIgAuth ? "Hide connection" : "Change page / connection"}
            </button>
          )}
        </div>

        {/* Live one-by-one upload progress: reel 1 ✓, reel 2 uploading, ... */}
        {(igBusy || igUploads.length > 0) && igLinked && (
          <div className="mt-4 rounded-md border border-line bg-background p-3">
            <p className="mb-2 text-[11px] font-semibold uppercase tracking-wide text-muted">
              Uploading {igUploads.length}/{batch.clips.length} reels
            </p>
            <ul className="max-h-44 space-y-1 overflow-auto">
              {batch.clips.map((c, i) => {
                const done = igUploads.find((u) => u.id === c.id);
                const isCurrent = igCurrent === i;
                return (
                  <li key={c.id} className="flex items-center gap-2 text-xs">
                    <span className="w-5 text-[10px] text-muted tabular-nums">
                      {i + 1}
                    </span>
                    {done ? (
                      <span className={done.status === "public" ? "text-ok" : "text-error"}>
                        {done.status === "public" ? "✓ posted" : done.status}
                      </span>
                    ) : isCurrent ? (
                      <span className="text-cyan">uploading…</span>
                    ) : (
                      <span className="text-muted">waiting</span>
                    )}
                    <span className="truncate text-muted">— {(c.title || c.hook || "").slice(0, 40)}</span>
                  </li>
                );
              })}
            </ul>
          </div>
        )}

        {showIgAuth && (
          <div className="mt-4">
            <InstagramAuth
              onConfigured={() => {
                refreshIgLinked();
                setShowIgAuth(false);
              }}
            />
          </div>
        )}
      </div>

      <details className="mt-4 text-xs text-muted">
        <summary className="cursor-pointer font-medium text-foreground">
          Why an upload may say it did nothing
        </summary>
        <p className="mt-2">
          YouTube needs <code className="font-mono">viralstudio setup-auth</code>{" "}
          run once plus a GCP quota increase. Instagram needs a professional
          account + a Meta token (<code className="font-mono">IG_ENABLED=1</code>,{" "}
          <code className="font-mono">IG_TOKEN</code>) in the backend .env;
          until then only the dry-run works and <code className="font-mono">ig_bundle.zip</code>{" "}
          is the manual path. Dry-runs need neither and just log what would happen.
        </p>
      </details>
    </section>
  );
}
