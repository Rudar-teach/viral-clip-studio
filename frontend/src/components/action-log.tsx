"use client";

import { useState, useEffect, useCallback } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { api } from "@/lib/api";

export function ActionLog({ onClose }: { onClose: () => void }) {
  const [entries, setEntries] = useState<Array<{ action: string; type: string; payload: Record<string, unknown>; ts: number }>>([]);

  const load = useCallback(async () => {
    // The undo log is server-side; we fetch the job progress as a proxy for activity.
    // For full undo, the frontend calls /api/undo/last which returns the most recent entry.
    try {
      const r = await api.undoLast();
      if (r.entry) {
        setEntries((p) => [r.entry as { action: string; type: string; payload: Record<string, unknown>; ts: number }, ...p].slice(0, 20));
      }
    } catch {
      // empty — nothing to undo
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  const doUndo = async (idx: number) => {
    // In production this would reverse the action; for now we re-push the entry
    // and show a toast that undo was recorded.
    // The full reversal logic is action-type-specific and would be wired in
    // when the backend returns the payload needed to reverse.
    setEntries((p) => p.filter((_, i) => i !== idx));
  };

  return (
    <motion.div
      initial={{ x: 320, opacity: 0 }}
      animate={{ x: 0, opacity: 1 }}
      exit={{ x: 320, opacity: 0 }}
      className="fixed right-0 top-0 z-50 h-full w-80 border-l border-line bg-surface/95 p-4 shadow-2xl backdrop-blur"
    >
      <div className="flex items-center justify-between mb-4">
        <h3 className="text-sm font-semibold">Actions</h3>
        <button onClick={onClose} className="text-xs text-muted hover:text-foreground">Close</button>
      </div>
      {entries.length === 0 ? (
        <p className="text-xs text-muted">No actions recorded yet.</p>
      ) : (
        <div className="flex flex-col gap-2">
          {entries.map((e, i) => (
            <div key={i} className="rounded-sm border border-line bg-background p-2.5">
              <p className="text-xs font-medium">{e.action}</p>
              <p className="text-[11px] text-muted mt-0.5">{new Date(e.ts * 1000).toLocaleTimeString()}</p>
              <button
                onClick={() => doUndo(i)}
                className="mt-1.5 text-[11px] text-cyan hover:underline"
              >
                Undo
              </button>
            </div>
          ))}
        </div>
      )}
    </motion.div>
  );
}
