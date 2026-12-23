"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";

/**
 * Trend ticker (Feature 6): today's top Google Trends for a geo, in a quiet
 * strip. Click a trend to pin it, so it leads every future hashtag mix -
 * the "trending hashtags" layer becomes something you can see and steer,
 * not just a thing that happens.
 */
export function TrendTicker() {
  const [geo, setGeo] = useState("US");
  const [items, setItems] = useState<{ id: string; title: string }[]>([]);
  const [pinned, setPinned] = useState<string[]>([]);
  const [err, setErr] = useState("");

  const load = useCallback(async (g: string, apply?: string) => {
    setErr("");
    try {
      const r = await api.trends(g, apply);
      setItems(r.trends ?? []);
      setPinned(r.pinned ?? []);
      if (r.applied) setPinned(r.pinned ?? []);
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Trends unavailable.");
    }
  }, []);

  useEffect(() => {
    load(geo);
  }, [geo, load]);

  function apply(title: string) {
    load(geo, title);
  }

  const pretty = (s: string) =>
    s.length > 1
      ? s.replace(/([a-z])([A-Z])/g, "$1 $2").replace(/([a-z])([0-9])/g, "$1 $2")
      : s;

  return (
    <section aria-label="Trending now" className="rounded-lg border border-line bg-surface p-4">
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <h3 className="text-sm font-semibold">Trending now</h3>
        <select
          value={geo}
          onChange={(e) => setGeo(e.target.value)}
          className="h-7 rounded-sm border border-line bg-background px-2 text-xs"
          aria-label="Country for trends"
        >
          {["US", "GB", "IN", "DE", "FR", "JP", "BR", "CA", "AU"].map((g) => (
            <option key={g} value={g}>{g}</option>
          ))}
        </select>
        <span className="text-xs text-muted">click one to pin it into every clip&apos;s tags</span>
      </div>

      {err ? (
        <p className="text-xs text-muted">{err}</p>
      ) : items.length === 0 ? (
        <p className="text-xs text-muted">No live trends right now - using the cached set.</p>
      ) : (
        <div className="flex flex-wrap gap-1.5">
          {items.map((t) => {
            const isPinned = pinned.includes(t.id);
            return (
              <button
                key={t.id}
                type="button"
                onClick={() => apply(t.title)}
                aria-pressed={isPinned}
                className={
                  "rounded-sm border px-2.5 py-1 text-xs transition-colors " +
                  (isPinned
                    ? "border-accent bg-accent/15 font-medium text-foreground"
                    : "border-line bg-background text-muted hover:border-accent/50 hover:text-foreground")
                }
              >
                {isPinned ? "pinned" : ""} {pretty(t.id)}
              </button>
            );
          })}
        </div>
      )}
    </section>
  );
}
