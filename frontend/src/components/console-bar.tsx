"use client";

import { useEffect, useState } from "react";

/**
 * The console bar: the workstation's identity strip. Wordmark on the left,
 * a live local clock on the right - this is a tool that runs on a schedule,
 * so the clock is functional information, not decoration.
 */
export function ConsoleBar() {
  const [now, setNow] = useState<Date | null>(null);

  useEffect(() => {
    const tick = () => setNow(new Date());
    tick();
    const id = window.setInterval(tick, 1000);
    return () => window.clearInterval(id);
  }, []);

  const time = now
    ? now.toLocaleTimeString("en-GB", { hour12: false })
    : "--:--:--";
  const date = now
    ? now.toLocaleDateString("en-GB", {
        day: "2-digit",
        month: "short",
        year: "numeric",
      })
    : "";

  return (
    <div className="sticky top-0 z-50 border-b border-line bg-background/95 backdrop-blur-sm">
      <div className="mx-auto flex h-12 w-full max-w-5xl items-center gap-3 px-4 sm:px-6">
        <span className="font-display text-sm font-bold tracking-wide uppercase">
          Viral
        </span>
        <span className="text-sm font-semibold text-muted">Studio</span>
        <span className="ml-2 hidden text-xs text-muted sm:inline">
          one video in, captioned reels out
        </span>
        <a
          href="/download"
          className="rounded-sm border border-line px-2.5 py-1 text-xs text-muted hover:text-foreground"
        >
          Download
        </a>
        <a
          href="/manga"
          className="rounded-sm border border-line px-2.5 py-1 text-xs text-muted hover:text-foreground"
        >
          Manga
        </a>
        <a
          href="/voice-generation"
          className="rounded-sm border border-line px-2.5 py-1 text-xs text-muted hover:text-foreground"
        >
          Voice Generation
        </a>
        <a
          href="/image-generation"
          className="rounded-sm border border-line px-2.5 py-1 text-xs text-muted hover:text-foreground"
        >
          Image Generation
        </a>
        <a
          href="/settings"
          className="rounded-sm border border-line px-2.5 py-1 text-xs text-muted hover:text-foreground"
        >
          Settings
        </a>
        <span className="ml-auto text-right">
          <span className="block font-mono tabular-nums text-sm text-muted">{time}</span>
          <span className="block text-[11px] text-muted">{date}</span>
        </span>
      </div>
    </div>
  );
}
