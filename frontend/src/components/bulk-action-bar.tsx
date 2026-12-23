"use client";

import { useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { api, type Clip } from "@/lib/api";
import { useToast } from "@/components/toast-provider";

export function BulkActionBar({
  selected,
  batchId,
  onDone,
}: {
  selected: Set<string>;
  batchId: string;
  onDone: () => void;
}) {
  const [rerolling, setRerolling] = useState(false);
  const [style, setStyle] = useState("default");
  const { toast } = useToast();
  const ids = [...selected];

  if (!ids.length) return null;

  const doDelete = async () => {
    try {
      await api.bulkDelete(batchId, ids);
      toast(`Deleted ${ids.length} clip(s)`, "success");
      onDone();
    } catch (e: unknown) {
      toast(e instanceof Error ? e.message : "Delete failed", "error");
    }
  };

  const doReroll = async () => {
    setRerolling(true);
    try {
      const r = await api.bulkReroll(batchId, { clip_ids: ids, style });
      const ok = r.results.filter((x: { ok: boolean }) => x.ok).length;
      toast(`Rerolled ${ok}/${ids.length} clips`, ok === ids.length ? "success" : "warn");
      onDone();
    } catch (e: unknown) {
      toast(e instanceof Error ? e.message : "Reroll failed", "error");
    } finally {
      setRerolling(false);
    }
  };

  const doCopy = async () => {
    try {
      const chunks: string[] = [];
      for (const cid of ids) {
        const r = await api.copyCaption(batchId, cid);
        chunks.push(r.text);
      }
      await navigator.clipboard.writeText(chunks.join("\n\n---\n\n"));
      toast(`Copied ${ids.length} caption(s)`, "success");
    } catch {
      toast("Clipboard access denied", "error");
    }
  };

  return (
    <AnimatePresence>
      <motion.div
        initial={{ y: -60, opacity: 0 }}
        animate={{ y: 0, opacity: 1 }}
        exit={{ y: -60, opacity: 0 }}
        className="sticky top-0 z-40 mb-4 flex flex-wrap items-center gap-3 rounded-lg border border-cyan bg-cyan/5 px-4 py-3"
      >
        <span className="text-sm font-medium text-cyan">
          {ids.length} selected
        </span>

        <select
          value={style}
          onChange={(e) => setStyle(e.target.value)}
          className="rounded-sm border border-line bg-surface px-2 py-1.5 text-xs"
        >
          <option value="default">Default style</option>
          <option value="question">Question</option>
          <option value="number">Number / stat</option>
          <option value="bold">Bold statement</option>
          <option value="listicle">Listicle</option>
          <option value="hook">Hook</option>
        </select>

        <button onClick={doReroll} disabled={rerolling}
          className="rounded-sm bg-cyan px-3 py-1.5 text-xs font-semibold text-background disabled:opacity-40">
          {rerolling ? "Rerolling..." : "Reroll selected"}
        </button>

        <button onClick={doCopy}
          className="rounded-sm border border-cyan px-3 py-1.5 text-xs font-medium text-cyan hover:bg-cyan/10">
          Copy captions
        </button>

        <button onClick={doDelete}
          className="rounded-sm border border-error px-3 py-1.5 text-xs font-medium text-error hover:bg-error/10">
          Delete selected
        </button>

        <button onClick={onDone}
          className="ml-auto text-xs text-muted hover:text-foreground">
          Cancel
        </button>
      </motion.div>
    </AnimatePresence>
  );
}
