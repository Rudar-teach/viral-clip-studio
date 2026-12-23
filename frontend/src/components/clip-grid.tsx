"use client";

import { useMemo, useState } from "react";
import type { Clip, Batch } from "@/lib/api";
import { api } from "@/lib/api";
import { ClipCard } from "@/components/clip-card";
import { BulkActionBar } from "@/components/bulk-action-bar";
import { ProcessingLog } from "@/components/processing-log";

export function ClipGrid({
  clips,
  batch,
  onEdit,
  activeJobId,
}: {
  clips: Clip[];
  batch: Batch;
  onEdit?: (clip: Clip) => void;
  activeJobId?: string;
}) {
  const [selectMode, setSelectMode] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [query, setQuery] = useState("");
  const [minScore, setMinScore] = useState<number | "">("");
  const [sortBy, setSortBy] = useState<"score" | "duration" | "position" | "title">("score");

  const visible = useMemo(() => {
    let list = clips.filter((c) => !c.deleted_at);

    if (query.trim()) {
      const q = query.toLowerCase();
      list = list.filter(
        (c) =>
          (c.title || "").toLowerCase().includes(q) ||
          (c.description || "").toLowerCase().includes(q) ||
          (c.hook || "").toLowerCase().includes(q) ||
          (c.hashtags || []).some((h) => h.toLowerCase().includes(q)),
      );
    }

    if (minScore !== "") {
      list = list.filter((c) => (c.score ?? 0) >= minScore);
    }

    list = [...list];
    list.sort((a, b) => {
      switch (sortBy) {
        case "score":
          return (b.score ?? 0) - (a.score ?? 0);
        case "duration":
          return ((b.end ?? 0) - (b.start ?? 0)) - ((a.end ?? 0) - (a.start ?? 0));
        case "position":
          return (a.start ?? 0) - (b.start ?? 0);
        case "title":
          return (a.title || a.hook || "").localeCompare(b.title || b.hook || "");
        default:
          return 0;
      }
    });

    return list;
  }, [clips, query, minScore, sortBy]);

  // mark the top 3 by score for gold border
  const topIds = useMemo(() => {
    const sorted = [...clips].filter((c) => !c.deleted_at).sort((a, b) => (b.score ?? 0) - (a.score ?? 0));
    return new Set(sorted.slice(0, 3).map((c) => c.id));
  }, [clips]);

  const toggle = (id: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id); else next.add(id);
      return next;
    });
  };

  // --- drag-to-reorder (Phase 5: affects publish order) ---
  const [dragId, setDragId] = useState<string | null>(null);
  const [dropTarget, setDropTarget] = useState<string | null>(null);

  const handleDragStart = (id: string) => (e: React.DragEvent) => {
    e.dataTransfer.setData("text/plain", id);
    e.dataTransfer.effectAllowed = "move";
    setDragId(id);
  };
  const handleDrop = (targetId: string) => (e: React.DragEvent) => {
    e.preventDefault();
    const srcId = e.dataTransfer.getData("text/plain") || dragId;
    setDragId(null);
    setDropTarget(null);
    if (!srcId || srcId === targetId) return;
    // Reorder the local list, then persist each clip's new sort_order.
    const ids = visible.map((c) => c.id);
    const from = ids.indexOf(srcId);
    const to = ids.indexOf(targetId);
    if (from === -1 || to === -1) return;
    ids.splice(to, 0, ids.splice(from, 1)[0]);
    ids.forEach((cid, i) => api.setClipOrder(batch.batch_id, cid, i).catch(() => {}));
  };

  const clearSelection = () => {
    setSelected(new Set());
    setSelectMode(false);
  };

  return (
    <div>
      {/* toolbar */}
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <input
          type="text"
          placeholder="Search reels..."
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          className="h-8 rounded-sm border border-line bg-surface px-2 text-xs focus:border-cyan focus:outline-none"
        />
        <select
          value={minScore === "" ? "" : String(minScore)}
          onChange={(e) => setMinScore(e.target.value === "" ? "" : Number(e.target.value))}
          className="h-8 rounded-sm border border-line bg-surface px-1.5 text-xs"
        >
          <option value="">All scores</option>
          <option value="9">9+</option>
          <option value="8">8+</option>
          <option value="7">7+</option>
        </select>
        <select
          value={sortBy}
          onChange={(e) => setSortBy(e.target.value as typeof sortBy)}
          className="h-8 rounded-sm border border-line bg-surface px-1.5 text-xs"
        >
          <option value="score">Sort: score</option>
          <option value="duration">Sort: duration</option>
          <option value="position">Sort: position</option>
          <option value="title">Sort: title</option>
        </select>
        <span className="text-xs text-muted">
          {visible.length}/{clips.filter((c) => !c.deleted_at).length}
        </span>
        <button
          onClick={() => { setSelectMode((v) => !v); setSelected(new Set()); }}
          className={`ml-auto rounded-sm border px-3 py-1.5 text-xs ${
            selectMode
              ? "border-cyan bg-cyan/10 text-cyan"
              : "border-line text-muted hover:text-foreground"
          }`}
        >
          {selectMode ? "Cancel select" : "Select"}
        </button>
      </div>

      {/* bulk action bar */}
      {selectMode && (
        <BulkActionBar
          selected={selected}
          batchId={batch.batch_id}
          onDone={clearSelection}
        />
      )}

      {/* grid */}
      <div
        className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4"
        aria-label={`${visible.length} reels from ${batch.source_title}`}
      >
        {visible.map((clip) => (
          <ClipCard
            key={clip.id}
            clip={clip}
            batchId={batch.batch_id}
            onEdit={onEdit}
            selected={selected.has(clip.id)}
            onToggleSelect={selectMode ? toggle : undefined}
            selectMode={selectMode}
            isTopPerformer={topIds.has(clip.id)}
            onDragStart={handleDragStart(clip.id)}
            onDrop={handleDrop(clip.id)}
            isDropTarget={dropTarget === clip.id}
          />
        ))}
      </div>

      {visible.length === 0 && (
        <p className="mt-6 text-center text-sm text-muted">No reels match your filters.</p>
      )}

      {activeJobId && <ProcessingLog jobId={activeJobId} />}
    </div>
  );
}
