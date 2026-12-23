"use client";

import { useCallback, useEffect, useState } from "react";
import type { BatchSummary } from "@/lib/api";
import { api } from "@/lib/api";

function stateOf(s: Record<string, number>) {
  if (s.public) return { label: "published", tone: "text-ok" };
  if (s.private) return { label: "staged", tone: "text-accent-ink" };
  if (s["dry-run"]) return { label: "dry-run", tone: "text-warn" };
  return { label: "pending", tone: "text-muted" };
}

/**
 * Projects rail (Feature 5): today's batches, one row each. A day with
 * several videos shows them all; clicking one loads it below (its clips,
 * timeline, upload + calendar + performance panels).
 */
export function ProjectsRail({
  onSelect,
  selected,
  onChanged,
}: {
  onSelect: (batchId: string) => void;
  selected: string | null;
  onChanged: () => void;
}) {
  const [batches, setBatches] = useState<BatchSummary[]>([]);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    api.batches("today").then((r) => setBatches(r.batches ?? [])).catch(() => {});
  }, []);

  useEffect(() => {
    load();
    const t = window.setInterval(load, 8000);   // jobs finish in the background
    return () => window.clearInterval(t);
  }, [load]);

  if (batches.length === 0) {
    return (
      <div className="rounded-lg border border-dashed border-line bg-surface p-6 text-center text-sm text-muted">
        No batches today yet. Paste a link to start.
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-1.5" role="tablist" aria-label="Today's batches">
      {batches.map((b) => {
        const st = stateOf(b.statuses ?? {});
        const active = b.batch_id === selected;
        const video = b.source_url.slice(-11);
        return (
          <button
            key={b.batch_id}
            type="button"
            role="tab"
            aria-selected={active}
            onClick={() => {
              onSelect(b.batch_id);
              onChanged();
            }}
            className={
              "flex items-center gap-3 rounded-lg border px-3 py-2.5 text-left transition-colors " +
              (active
                ? "border-ok bg-ok/10"
                : "border-line bg-surface hover:border-ok/40")
            }
          >
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-sm bg-foreground/90 text-xs font-semibold text-white">
              {b.clips}
            </div>
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm font-medium">
                {b.source_title || video}
              </p>
              <p className="text-xs text-muted">
                {b.clips} reels - {b.date} - {video}
              </p>
            </div>
            <span className={`shrink-0 text-xs font-medium ${st.tone}`}>{st.label}</span>
          </button>
        );
      })}
      {busy && <p className="text-xs text-muted">Loading...</p>}
    </div>
  );
}
