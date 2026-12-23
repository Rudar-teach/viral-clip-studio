"use client";

import { motion } from "framer-motion";
import type { Job } from "@/lib/api";

// Ordered pipeline stages as reported by run.py's progress lines.
const STAGES: { key: string; label: string }[] = [
  { key: "downloading", label: "Downloading source video" },
  { key: "decoding", label: "Decoding audio" },
  { key: "transcribing", label: "Transcribing (a few minutes on CPU)" },
  { key: "scoring", label: "Scoring viral moments" },
  { key: "segments", label: "Choosing segments" },
  { key: "rendering", label: "Cutting clips and burning captions" },
  { key: "batch", label: "Writing publish queue" },
];

function keyOf(line: string) {
  return line.trim().split(/\s+/)[0].toLowerCase();
}

export function PipelineProgress({ job }: { job: Job }) {
  const done = job.status === "done";
  const failed = job.status === "error";
  const lines = job.progress ?? [];
  const seen = new Set(lines.map(keyOf));
  // Every stage key that has appeared in progress so far counts as reached.
  const reached = new Set<string>();
  for (const k of seen) {
    const idx = STAGES.findIndex((s) => s.key === k);
    if (idx !== -1) for (let i = 0; i <= idx; i++) reached.add(STAGES[i].key);
    else reached.add(k); // unknown key (e.g. "master", "note") -> just mark itself
  }

  // Index of the first stage not yet reached (the active one while running).
  const activeIdx = done || failed ? -1 : STAGES.findIndex((s) => !reached.has(s.key));
  const activeLabel =
    activeIdx !== -1 ? STAGES[activeIdx].label : lines[lines.length - 1];

  return (
    <section
      aria-label="Pipeline progress"
      className="mb-8 rounded-lg border border-line bg-surface p-5"
    >
      <div className="mb-3 flex items-center justify-between">
        <h3 className="text-sm font-semibold">
          {done ? "Run complete" : failed ? "Run failed" : activeLabel}
        </h3>
        <span
          className={`text-xs font-medium ${
            done ? "text-ok" : failed ? "text-error" : "text-accent-ink"
          }`}
        >
          {done && job.result
            ? `${job.result.count} reels ready`
            : failed
              ? "error"
              : "running"}
        </span>
      </div>

      {!done && !failed && (
        <div className="flex gap-1" aria-live="polite">
          {STAGES.map((s, i) => {
            const isDone = reached.has(s.key);
            const isActive = i === activeIdx;
            return (
              <span
                key={s.key}
                className={`relative shrink-0 items-center justify-center rounded-sm border px-3 py-1 text-[10px] font-bold data-mono ${
                  isDone
                    ? "border-ok bg-ok/15 text-ok"
                    : isActive
                      ? "border-accent bg-accent/15 text-accent-ink"
                      : "border-line bg-surface text-muted"
                }`}
                data-active={isActive}
              >
                {s.label}
              </span>
            );
          })}
        </div>
      )}

      {failed && (
        <pre className="mt-2 max-h-48 overflow-auto whitespace-pre-wrap rounded-md bg-background p-3 text-xs text-error">
          {job.error}
        </pre>
      )}

      <details className="mt-3 text-xs text-muted">
        <summary className="cursor-pointer font-medium text-foreground">
          Raw log
        </summary>
        <ol className="mt-2 max-h-40 overflow-auto font-mono text-[11px] leading-relaxed">
          {lines.slice(-40).map((line, i) => (
            <li key={i}>{line}</li>
          ))}
        </ol>
      </details>
    </section>
  );
}
