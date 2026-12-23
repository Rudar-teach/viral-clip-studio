"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Batch } from "@/lib/api";
import { api } from "@/lib/api";

interface Range {
  start: number;
  end: number;
  label: string;
}

type Mode = "pin" | "skip";

/**
 * Timeline heat strip (Feature 1): the source video as one full-width bar.
 * Background = per-window viral heat; thin ticks = the clips the pipeline
 * chose; draggable band = "pin this moment" or "skip this part". A pin is
 * a range that MUST become a clip on the next run; a skip is a range that
 * must never be used. Both are saved per video and re-applied every run.
 */
export function Timeline({ batch }: { batch: Batch }) {
  const videoId = batch.video_id;
  const duration = batch.duration ?? 0;
  const [pins, setPins] = useState<Range[]>([]);
  const [skips, setSkips] = useState<Range[]>([]);
  const [heat, setHeat] = useState<{ start: number; end: number; score: number }[]>([]);
  const [applied, setApplied] = useState<Record<string, number>>({});
  const [mode, setMode] = useState<Mode>("pin");
  const [draft, setDraft] = useState<{ a: number; b: number } | null>(null);
  const [dragging, setDragging] = useState(false);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState("");
  const barRef = useRef<HTMLDivElement | null>(null);

  // Load this video's stored state (heat + pins + skips).
  useEffect(() => {
    if (!videoId) return;
    let live = true;
    api.heat(videoId).then((st) => {
      if (!live) return;
      setHeat(st.heat ?? []);
      setPins(st.pins ?? []);
      setSkips(st.skips ?? []);
      setApplied(st.applied ?? {});
    }).catch(() => {});
    return () => { live = false; };
  }, [videoId]);

  const pct = useCallback(
    (t: number) => (duration > 0 ? Math.max(0, Math.min(100, (t / duration) * 100)) : 0),
    [duration],
  );

  // Heat as evenly-bucketed bars across the strip.
  const buckets = useMemo(() => {
    if (!heat.length || duration <= 0) return [] as { left: number; h: number }[];
    const N = 80;
    const cells = new Array(N).fill(0);
    for (const h of heat) {
      const c = Math.min(N - 1, Math.floor((h.start / duration) * N));
      cells[c] = Math.max(cells[c], h.score);
    }
    return cells
      .map((v, i) => ({ left: (i / N) * 100, h: Math.max(4, Math.min(100, v * 100)) }))
      .filter((b) => b.h > 4);
  }, [heat, duration]);

  function timeAt(clientX: number) {
    const el = barRef.current;
    if (!el || duration <= 0) return 0;
    const r = el.getBoundingClientRect();
    return Math.max(0, Math.min(duration, ((clientX - r.left) / r.width) * duration));
  }

  function onPointerDown(e: React.PointerEvent) {
    e.currentTarget.setPointerCapture(e.pointerId);
    setDragging(true);
    const t = timeAt(e.clientX);
    setDraft({ a: t, b: t });
  }
  function onPointerMove(e: React.PointerEvent) {
    if (!dragging) return;
    setDraft((d) => (d ? { a: d.a, b: timeAt(e.clientX)} : d));
  }
  function onPointerUp(e: React.PointerEvent) {
    if (!dragging) return;
    setDragging(false);
    setDraft((d) => {
      if (d && Math.abs(d.b - d.a) > 1) {
        const range: Range = { start: Math.min(d.a, d.b), end: Math.max(d.a, d.b), label: "" };
        if (mode === "pin") setPins((p) => [...p, range]);
        else setSkips((s) => [...s, range]);
      }
      return null;
    });
  }

  async function save() {
    if (!videoId) return;
    setSaving(true);
    setNotice("");
    try {
      await api.setPins(videoId, pins, skips);
      setNotice(`Saved - ${pins.length} pins and ${skips.length} skips will apply on this video's next run.`);
    } catch (err) {
      setNotice(err instanceof Error ? err.message : "Save failed.");
    } finally {
      setSaving(false);
    }
  }

  const clips = batch.clips ?? [];

  if (!videoId || duration <= 0) return null;

  return (
    <section aria-label="Timeline" className="rounded-lg border border-line bg-surface p-4">
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <span className="text-sm font-semibold">This video</span>
        <span className="text-xs text-muted">
          {fmtTime(duration)} total - {clips.length} clips chosen
        </span>
        {applied.pinned != null && (
          <span className="text-xs text-ok">
            last run: {applied.pinned} pins in, {applied.skipped ?? 0} skipped
          </span>
        )}
      </div>

      {/* range creator */}
      <div className="mb-2 flex flex-wrap items-center gap-2 text-xs">
        <span className="text-muted">Drag on the strip to mark a range as:</span>
        <button
          type="button"
          onClick={() => setMode("pin")}
          aria-pressed={mode === "pin"}
          className={
            "rounded-sm border px-2.5 py-1 " +
            (mode === "pin"
              ? "border-cyan bg-cyan/10 font-medium"
              : "border-line text-muted hover:border-cyan/50")
          }
        >
          must include (pin)
        </button>
        <button
          type="button"
          onClick={() => setMode("skip")}
          aria-pressed={mode === "skip"}
          className={
            "rounded-sm border px-2.5 py-1 " +
            (mode === "skip"
              ? "border-error bg-error/10 font-medium"
              : "border-line text-muted hover:border-error/40")
          }
        >
          never use (skip)
        </button>
      </div>

      {/* the strip */}
      <div
        ref={barRef}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerUp}
        className="relative h-16 select-none overflow-hidden rounded-sm border border-line bg-background"
        style={{ cursor: "crosshair", touchAction: "none" }}
        role="application"
        aria-label="Video timeline; drag to mark a range"
      >
        {/* heat curve */}
        {buckets.map((b, i) => (
          <div
            key={i}
            className="absolute bottom-0 w-[1.2%] bg-cyan/30"
            style={{ left: `${b.left}%`, height: `${b.h}%` }}
            aria-hidden
          />
        ))}
        {/* chosen clips */}
        {clips.map((c) =>
          c.start != null && c.end != null ? (
            <div
              key={c.id}
              className="absolute top-0 h-full w-px bg-foreground/50"
              style={{ left: `${pct(c.start)}%` }}
              title={`${c.id}: ${c.title ?? ""}`}
            />
          ) : null,
        )}
        {/* pins */}
        {pins.map((p, i) => (
          <div
            key={`p${i}`}
            className="absolute top-0 h-full bg-cyan/25"
            style={{ left: `${pct(p.start)}%`, width: `${pct(p.end) - pct(p.start)}%` }}
            title={`PIN ${fmtTime(p.start)}-${fmtTime(p.end)}`}
          />
        ))}
        {/* skips */}
        {skips.map((s, i) => (
          <div
            key={`s${i}`}
            className="absolute top-0 h-full bg-error/20"
            style={{ left: `${pct(s.start)}%`, width: `${pct(s.end) - pct(s.start)}%` }}
            title={`SKIP ${fmtTime(s.start)}-${fmtTime(s.end)}`}
          />
        ))}
        {/* live draft */}
        {draft && Math.abs(draft.b - draft.a) > 0.5 && (
          <div
            className="absolute top-0 h-full border-x-2"
            style={{
              left: `${pct(Math.min(draft.a, draft.b))}%`,
              width: `${Math.abs(pct(draft.b) - pct(draft.a))}%`,
              borderColor: mode === "pin" ? "var(--cyan)" : "var(--error)",
            }}
          />
        )}
      </div>

      <div className="mt-2 flex items-center justify-between text-[11px] text-muted">
        <span>0:00</span>
        <span>
          {fmtTime(duration / 2)}
        </span>
        <span>{fmtTime(duration)}</span>
      </div>

      {/* pin/skip lists + actions */}
      <div className="mt-3 flex flex-wrap items-center gap-2">
        {pins.map((p, i) => (
          <button
            key={`cp${i}`}
            type="button"
            onClick={() => setPins((cur) => cur.filter((_, j) => j !== i))}
            className="rounded-sm border border-cyan/40 bg-cyan/10 px-2 py-0.5 text-xs text-cyan hover:opacity-70"
            title="Remove pin"
          >
            pin {fmtTime(p.start)}-{fmtTime(p.end)}
          </button>
        ))}
        {skips.map((s, i) => (
          <button
            key={`cs${i}`}
            type="button"
            onClick={() => setSkips((cur) => cur.filter((_, j) => j !== i))}
            className="rounded-sm border border-error/40 bg-error/10 px-2 py-0.5 text-xs text-error hover:opacity-70"
            title="Remove skip"
          >
            skip {fmtTime(s.start)}-{fmtTime(s.end)}
          </button>
        ))}
        <button
          type="button"
          onClick={save}
          disabled={saving || (pins.length === 0 && skips.length === 0)}
          className="ml-auto rounded-sm bg-cyan px-3 py-1.5 text-xs font-semibold text-background disabled:opacity-40"
        >
          {saving ? "Saving..." : "Save pins & skips"}
        </button>
      </div>

      {notice && <p className="mt-2 text-xs text-muted">{notice}</p>}
    </section>
  );
}

function fmtTime(s: number) {
  if (!isFinite(s) || s < 0) s = 0;
  const m = Math.floor(s / 60);
  const sec = Math.floor(s % 60);
  return `${m}:${String(sec).padStart(2, "0")}`;
}
