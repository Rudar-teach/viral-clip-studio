"use client";

import { useEffect, useRef, useState } from "react";
import { motion } from "framer-motion";
import { api } from "@/lib/api";

export function ProcessingLog({ jobId }: { jobId: string }) {
  const [lines, setLines] = useState<string[]>([]);
  const [open, setOpen] = useState(true);
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!jobId || !open) return;
    const tick = async () => {
      try {
        const r = await api.jobLog(jobId);
        if (r.lines.length !== lines.length) {
          setLines(r.lines);
          bottomRef.current?.scrollIntoView({ behavior: "smooth" });
        }
      } catch {
        // job may have been cleared; stop polling
      }
    };
    tick();
    const id = setInterval(tick, 1000);
    return () => clearInterval(id);
  }, [jobId, open, lines.length]);

  if (!lines.length) return null;

  return (
    <motion.div
      initial={{ height: 0, opacity: 0 }}
      animate={{ height: open ? "auto" : 40, opacity: 1 }}
      className="overflow-hidden rounded-lg border border-line bg-background"
    >
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        className="flex w-full items-center justify-between px-4 py-2 text-xs text-muted hover:text-foreground"
      >
        <span>Processing log ({lines.length} lines)</span>
        <span className="tabular-nums">{open ? "collapse" : "expand"}</span>
      </button>
      {open && (
        <div className="max-h-48 overflow-auto border-t border-line px-4 py-2">
          {lines.map((l, i) => (
            <div
              key={i}
              className="whitespace-pre-wrap font-mono text-[11px] leading-relaxed text-muted"
            >
              {l}
            </div>
          ))}
          <div ref={bottomRef} />
        </div>
      )}
    </motion.div>
  );
}
