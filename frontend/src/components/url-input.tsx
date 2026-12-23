"use client";

import { motion } from "framer-motion";
import { useEffect, useRef, useState } from "react";
import { press } from "@/lib/motion";
import { api } from "@/lib/api";

const YT_RE =
  /^https?:\/\/(www\.|m\.)?(youtube\.com\/(watch\?.*v=|shorts\/|embed\/|live\/|broadcasts\/)[A-Za-z0-9_-]+|youtu\.be\/[A-Za-z0-9_-]+)\??(.*)?$/;

const COUNTS = [10, 15, 20, 30, 40] as const;

export function UrlInput({
  onRun,
  busy,
}: {
  onRun: (url: string, limit: number) => Promise<void> | void;
  busy: boolean;
}) {
  const [url, setUrl] = useState("");
  const [count, setCount] = useState<number>(15);

  // Respect the saved default reel count from settings.
  useEffect(() => {
    api.getSettings().then((s) => {
      const n = Number(s.reel_count);
      if ([10, 15, 20, 30, 40].includes(n)) setCount(n);
    }).catch(() => {});
  }, []);
  const [error, setError] = useState("");
  const [valid, setValid] = useState<boolean | null>(null);
  const debounceRef = useRef<number | null>(null);

  // Debounced live validation (no API call until submit).
  useEffect(() => {
    if (debounceRef.current) window.clearTimeout(debounceRef.current);
    if (!url) {
      setValid(null);
      setError("");
      return;
    }
    debounceRef.current = window.setTimeout(() => {
      if (YT_RE.test(url)) {
        setValid(true);
        setError("");
      } else {
        setValid(false);
        setError("That doesn't look like a YouTube link (watch, shorts, youtu.be, or live).");
      }
    }, 250);
    return () => {
      if (debounceRef.current) window.clearTimeout(debounceRef.current);
    };
  }, [url]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!url || busy) return;
    if (!YT_RE.test(url)) {
      setError("Enter a valid YouTube URL to start.");
      setValid(false);
      return;
    }
    setError("");
    try {
      await onRun(url.trim(), count);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not start the run.");
    }
  }

  return (
    <form onSubmit={submit} className="flex flex-col gap-3">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
        <label htmlFor="yt-url" className="sr-only">
          YouTube URL
        </label>
        <input
          id="yt-url"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          placeholder="https://youtube.com/watch?v=..."
          disabled={busy}
          aria-invalid={valid === false}
          aria-describedby="yt-url-hint"
          className="h-11 flex-1 rounded-sm border border-line bg-background px-3 text-sm placeholder:text-muted/60 disabled:opacity-50"
        />
        <motion.button
          whileTap={valid ? press : undefined}
          type="submit"
          disabled={busy || !url || valid === false}
          className="h-11 rounded-sm bg-accent px-5 text-sm font-semibold text-background disabled:cursor-not-allowed disabled:opacity-40"
        >
          {busy ? "Running..." : `Make ${count} reels`}
        </motion.button>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs text-muted">Reels to make:</span>
        {COUNTS.map((n) => (
          <button
            key={n}
            type="button"
            disabled={busy}
            onClick={() => setCount(n)}
            aria-pressed={count === n}
            className={
              "h-9 rounded-sm border px-4 text-sm transition-colors " +
              (count === n
                ? "border-accent bg-accent/10 font-medium text-foreground"
                : "border-line bg-background text-muted hover:border-accent/50")
            }
          >
            {n}
          </button>
        ))}
        <span className="text-xs text-muted">all with burned-in subtitles</span>
      </div>

      <div id="yt-url-hint" aria-live="polite" className="min-h-4 text-xs">
        {error ? (
          <span className="text-error">{error}</span>
        ) : valid ? (
          <span className="text-ok">
            Looks good - {count} reels will be cut from this video.
          </span>
        ) : (
          <span className="text-muted">Paste a public YouTube video link.</span>
        )}
      </div>
    </form>
  );
}
