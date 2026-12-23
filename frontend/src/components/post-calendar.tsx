"use client";

import { useEffect, useState } from "react";
import type { Batch, Clip } from "@/lib/api";
import { api } from "@/lib/api";

/**
 * Spread-the-posts calendar (Feature 3): assign each staged reel its own
 * publish slot instead of one simultaneous 5 PM drop (which is exactly what
 * gets a channel flagged for unusual activity). Each reel gets a time
 * input; saving switches the batch to staged-flip mode, and the publish
 * step flips each clip private -> public only when its slot arrives.
 */
export function PostCalendar({
  batch,
  clips,
  onChanged,
}: {
  batch: Batch;
  clips: Clip[];
  onChanged: () => Promise<void> | void;
}) {
  const [times, setTimes] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");

  // Seed from the batch's current per-clip schedule.
  useEffect(() => {
    const init: Record<string, string> = {};
    for (const c of clips) {
      if (c.post_at) init[c.id] = c.post_at.slice(11, 16);
    }
    setTimes(init);
  }, [clips]);

  function setFor(id: string, v: string) {
    setTimes((t) => ({ ...t, [id]: v }));
  }

  async function save() {
    setBusy(true);
    setMsg("");
    try {
      // Convert "HH:MM" to a full local ISO datetime on the batch's date.
      const schedule: Record<string, string> = {};
      for (const [id, hhmm] of Object.entries(times)) {
        if (hhmm) schedule[id] = `${batch.date}T${hhmm}`;
      }
      const res = await api.setSchedule(batch.batch_id, schedule);
      const spread = Object.values(schedule).length;
      setMsg(
        `Scheduled ${res.scheduled} reels across ${new Set(Object.values(schedule)).size} time slot(s)${
          spread ? " - they publish one at a time." : ""
        }`,
      );
      await onChanged();
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "Schedule save failed.");
    } finally {
      setBusy(false);
    }
  }

  const assigned = Object.values(times).filter(Boolean).length;
  const distinctSlots = new Set(Object.values(times).filter(Boolean)).size;

  return (
    <section aria-label="Post calendar" className="rounded-lg border border-line bg-surface p-5">
      <div className="mb-3 flex flex-col gap-1">
        <h3 className="font-display text-lg font-bold tracking-tight">Spread the posts</h3>
        <p className="text-xs text-muted">
          Give each reel its own time slot so they don&apos;t all hit your channel at
          once. Reels with no slot fall back to the batch default
          ({batch.publish_time}).
        </p>
      </div>

      <div className="grid grid-cols-7 gap-1 sm:grid-cols-7">
        {clips.map((c) => {
          const t = times[c.id];
          const hasSlot = Boolean(t);
          return (
            <div
              key={c.id}
              className={`relative rounded-sm border px-1.5 py-2 text-center ${
                hasSlot ? "border-cyan bg-surface/40" : "border-line bg-background"
              }`}
            >
              <span className="w-full truncate text-xs font-medium text-muted">{c.id}</span>
              <span className="flex-1 truncate text-[10px] text-muted" title={c.title}>
                {c.title || c.hook || "Untitled"}
              </span>
              {hasSlot ? (
                <div className="mt-1 h-px w-full bg-cyan/40" />
              ) : null}
              <input
                type="time"
                value={t ?? ""}
                onChange={(e) => setFor(c.id, e.target.value)}
                className="absolute inset-0 w-full h-full opacity-0 cursor-pointer z-10"
                aria-label={`Publish time for ${c.id}`}
              />
              {hasSlot ? (
                <button
                  type="button"
                  onClick={(e) => { e.stopPropagation(); setFor(c.id, ""); }}
                  className="absolute right-1 top-1 p-1 text-[10px] text-error opacity-0 hover:opacity-100 focus-visible:opacity-100"
                  title="Clear slot"
                >
                  ×
                </button>
              ) : null}
            </div>
          );
        })}
      </div>

      <div className="mt-4 flex flex-wrap items-center gap-3">
        <button
          type="button"
          onClick={save}
          disabled={busy || assigned === 0}
          className="rounded-sm bg-cyan px-4 py-2 text-sm font-semibold text-background disabled:opacity-40"
        >
          {busy ? "Saving..." : "Save schedule"}
        </button>
        {assigned > 0 && (
          <span className="text-xs text-muted">
            {assigned} scheduled across {distinctSlots} slot{distinctSlots === 1 ? "" : "s"}
          </span>
        )}
        {msg && <span className="text-xs text-ok">{msg}</span>}
      </div>
    </section>
  );
}
