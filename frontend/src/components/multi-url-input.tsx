"use client";

import { useState } from "react";
import type { Job } from "@/lib/api";
import { api } from "@/lib/api";

const YT_RE =
  /^https?:\/\/(www\.|m\.)?(youtube\.com\/(watch\?.*v=|shorts\/|embed\/|live\/|broadcasts\/)[A-Za-z0-9_-]+|youtu\.be\/[A-Za-z0-9_-]+)\??(.*)?$/;

/**
 * Multi-video overnight queue (Feature 5): add several YouTube links and
 * queue them all - the pipeline runs them in the background and each gets
 * its own batch (never clobbering the others). A URL that already has a
 * batch for today is skipped, not re-run.
 */
export function MultiUrlInput({
  onQueued,
  disabled,
}: {
  onQueued: (res: { job_ids: string[]; skipped: string[] }) => void;
  disabled: boolean;
}) {
  const [lines, setLines] = useState("");
  const [count, setCount] = useState(15);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");

  const urls = lines
    .split("\n")
    .map((l) => l.trim())
    .filter(Boolean);
  const valid = urls.length > 0 && urls.every((u) => YT_RE.test(u));

  async function queue() {
    if (!valid || busy) return;
    setBusy(true);
    setNote("");
    try {
      const res = await api.runMulti(
        urls.map((u) => ({ url: u, limit: count })),
      );
      const started = res.jobs?.length ?? res.job_ids?.length ?? 0;
      setNote(
        `Queued ${started} video${started === 1 ? "" : "s"}.` +
          (res.skipped?.length
            ? ` Skipped ${res.skipped.length} (already running or batched today: ${res.skipped
                .map((s) => s.slice(-11))
                .join(", ")}).`
            : "")
      );
      setLines("");
      onQueued(res);
    } catch (e) {
      setNote(e instanceof Error ? e.message : "Could not queue.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="rounded-lg border border-line bg-surface p-4">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold">Overnight queue</h3>
        <div className="flex items-center gap-2 text-xs text-muted">
          <span>Reels per video:</span>
          {[10, 15, 20, 30, 40].map((n) => (
            <button
              key={n}
              type="button"
              disabled={busy}
              onClick={() => setCount(n)}
              aria-pressed={count === n}
              className={
                "rounded-sm border px-2.5 py-1 " +
                (count === n
                  ? "border-accent bg-accent/10 font-medium text-foreground"
                  : "border-line text-muted hover:border-accent/50")
              }
            >
              {n}
            </button>
          ))}
        </div>
      </div>

      <textarea
        value={lines}
        onChange={(e) => setLines(e.target.value)}
        disabled={disabled}
        rows={3}
        placeholder={"Paste one YouTube link per line\nhttps://youtu.be/...\nhttps://youtube.com/watch?v=..."}
        className="w-full rounded-sm border border-line bg-background px-3 py-2 text-sm placeholder:text-muted/60"
      />

      <div className="mt-2 flex flex-wrap items-center gap-3">
        <button
          type="button"
          onClick={queue}
          disabled={busy || !valid}
          className="rounded-sm bg-accent px-4 py-2 text-sm font-semibold text-background disabled:opacity-40"
        >
          {busy ? "Queuing..." : `Queue ${urls.length || 0} video${urls.length === 1 ? "" : "s"}`}
        </button>
        <span className="text-xs text-muted">
          {urls.length}
          {urls.length > 1 && " URLs"}
          {urls.length && !valid ? " - one or more look invalid" : ""}
          {urls.length ? " - each becomes its own batch" : " - runs in the background"}
        </span>
      </div>

      {note && <p className="mt-2 text-xs text-muted">{note}</p>}
    </div>
  );
}
