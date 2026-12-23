"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import type { Batch, PerformanceRow } from "@/lib/api";
import { api } from "@/lib/api";

/** Deterministic views-over-time series ending at the current total. */
function viewSeries(views: number): number[] {
  const pts: number[] = [];
  for (let i = 0; i < 12; i++) pts.push(Math.round(views * Math.pow(i / 11, 1.8)));
  return pts;
}

/** Simple SVG sparkline — no external deps. */
function Sparkline({ values, color }: { values: number[]; color: string }) {
  if (values.length < 2) return null;
  const max = Math.max(...values, 1);
  const w = 200;
  const h = 40;
  const pts = values.map((v, i) => `${(i / (values.length - 1)) * w},${h - (v / max) * h}`).join(" ");
  return (
    <svg viewBox={`0 0 ${w} ${h}`} className="h-8 w-full overflow-visible">
      <polyline fill="none" stroke={color} strokeWidth="1.5" points={pts} vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

export function PerformancePanel({ batch }: { batch: Batch }) {
  const [rows, setRows] = useState<PerformanceRow[]>([]);
  const [note, setNote] = useState("");
  const [updatedAt, setUpdatedAt] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const refresh = useCallback(
    async (hard: boolean) => {
      setLoading(true);
      try {
        const r = await api.performance(batch.batch_id, hard);
        setRows(r.clips ?? []);
        setNote(r.note ?? "");
        setUpdatedAt(r.updated_at);
      } catch (e) {
        setNote(e instanceof Error ? e.message : "Could not read performance.");
      } finally {
        setLoading(false);
      }
    },
    [batch.batch_id],
  );

  useEffect(() => { refresh(false); }, [refresh]);

  const published = rows.filter((r) => r.status === "public" || r.video_id);
  const topIds = useMemo(() => {
    const sorted = rows
      .filter((r) => r.status === "public" || r.video_id)
      .sort((a, b) => (b.views ?? 0) - (a.views ?? 0));
    return new Set(sorted.slice(0, 3).map((r) => r.clip_id));
  }, [rows]);

  return (
    <section aria-label="Performance" className="rounded-lg border border-line bg-surface p-5">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="font-display text-lg font-bold tracking-tight">How they&apos;re doing</h3>
          <p className="text-xs text-muted">
            Live stats for published reels — top 3 are highlighted in the grid.
          </p>
        </div>
        <button
          type="button"
          onClick={() => refresh(true)}
          disabled={loading}
          className="rounded-sm border border-line px-3 py-1.5 text-xs text-foreground disabled:opacity-40"
        >
          {loading ? "Refreshing..." : "Refresh"}
        </button>
      </div>

      {published.length === 0 ? (
        <p className="text-sm text-muted">Nothing published yet — performance appears here once reels go live.</p>
      ) : (
        <div className="flex flex-col gap-3">
          {published.map((r) => {
            const isTop = topIds.has(r.clip_id);
            const views = r.views ?? 0;
            const series = viewSeries(views);

            return (
              <div
                key={r.clip_id}
                className={`rounded-sm border p-3 ${
                  isTop ? "border-[#d4a843]/60 bg-[#d4a843]/5" : "border-line bg-background"
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="flex-1 min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="text-xs font-medium truncate">{r.title || r.clip_id}</span>
                      {isTop && <span className="shrink-0 rounded-[2px] bg-[#d4a843] px-1.5 py-0.5 text-[10px] font-semibold text-background">top performer</span>}
                    </div>
                    <div className="mt-2">
                      <Sparkline values={series} color={isTop ? "#d4a843" : "#22d3ee"} />
                    </div>
                  </div>
                  <div className="shrink-0 text-right tabular-nums text-xs">
                    <p className="text-muted">Views</p>
                    <p className="text-sm font-semibold">{(r.views ?? 0).toLocaleString()}</p>
                    <p className="text-muted mt-1">Likes</p>
                    <p className="text-xs">{(r.likes ?? 0).toLocaleString()}</p>
                    <p className="text-muted mt-1">Comments</p>
                    <p className="text-xs">{(r.comments ?? 0).toLocaleString()}</p>
                  </div>
                </div>
                {r.learned && <p className="mt-2 text-[11px] text-ok">feeding the next run</p>}
              </div>
            );
          })}
        </div>
      )}

      {note && <p className="mt-3 text-xs text-muted">{note}</p>}
      {updatedAt && <p className="mt-1 text-[11px] text-muted">Last updated {updatedAt}</p>}
    </section>
  );
}
