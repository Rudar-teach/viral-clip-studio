"use client";

import { useState } from "react";
import type { Clip } from "@/lib/api";
import { api } from "@/lib/api";
import { AiBadge } from "@/components/ai-badge";
import { WaveformBar } from "@/components/waveform-bar";
import { useToast } from "@/components/toast-provider";

function fmtDur(s?: number, e?: number) {
  if (s == null || e == null) return "";
  const d = Math.max(0, Math.round(e - s));
  return `${Math.floor(d / 60)}:${String(d % 60).padStart(2, "0")}`;
}

const STATUS_TONE: Record<string, string> = {
  public: "text-ok",
  private: "text-accent-ink",
  pending: "text-muted",
  "dry-run": "text-warn",
};

function scoreBar(score?: number) {
  if (typeof score !== "number") return null;
  const pct = Math.round(Math.max(0, Math.min(1, score)) * 100);
  return (
    <span
      className="inline-flex items-center gap-1.5"
      title={`Viral score ${score.toFixed(2)}`}
      aria-label={`Viral score ${score.toFixed(2)}`}
    >
      <span className="h-1 w-10 overflow-hidden rounded-full bg-line">
        <span className="block h-full bg-cyan" style={{ width: `${pct}%` }} />
      </span>
      <span className="text-[11px] tabular-nums text-muted">{pct}</span>
    </span>
  );
}

export function ClipCard({
  clip,
  batchId,
  onEdit,
  selected,
  onToggleSelect,
  selectMode,
  isTopPerformer,
  onDragStart,
  onDrop,
  onDragEnter,
  onDragLeave,
  isDropTarget,
}: {
  clip: Clip;
  batchId?: string;
  onEdit?: (clip: Clip) => void;
  selected?: boolean;
  onToggleSelect?: (id: string) => void;
  selectMode?: boolean;
  isTopPerformer?: boolean;
  onDragStart?: (e: React.DragEvent) => void;
  onDrop?: (e: React.DragEvent) => void;
  onDragEnter?: (e: React.DragEvent) => void;
  onDragLeave?: (e: React.DragEvent) => void;
  isDropTarget?: boolean;
}) {
  const [active, setActive] = useState(false);
  const { toast } = useToast();
  const hasMedia = clip.status !== "dry-run" && !!clip.file;
  const status = clip.status ?? "pending";
  const fileUrl = api.clipFileUrl(clip.id, batchId);
  const thumbUrl = api.clipThumbUrl(clip.id, batchId);

  const copyCaption = async () => {
    try {
      const r = await api.copyCaption(batchId || "", clip.id);
      await navigator.clipboard.writeText(r.text);
      toast("Caption copied to clipboard", "success");
    } catch {
      toast("Could not copy caption", "error");
    }
  };

  return (
    <article
      draggable={!!onDragStart}
      onDragStart={onDragStart}
      onDragOver={onDrop ? (e) => e.preventDefault() : undefined}
      onDrop={onDrop}
      className={`flex flex-col overflow-hidden rounded-lg border bg-surface transition-shadow ${
        isDropTarget
          ? "border-cyan shadow-[0_0_0_2px_var(--cyan)]"
          : selected
            ? "border-cyan ring-1 ring-cyan"
            : isTopPerformer
              ? "border-[#d4a843]/60"
              : "border-line"
      }`}
    >
      {/* select checkbox */}
      {selectMode && onToggleSelect && (
        <div className="absolute left-2 top-2 z-20">
          <input
            type="checkbox"
            checked={selected || false}
            onChange={() => onToggleSelect(clip.id)}
            onClick={(e) => e.stopPropagation()}
            className="h-4 w-4 rounded-[2px] border-2 border-cyan bg-background/80 accent-cyan"
          />
        </div>
      )}
      <div
        className="relative aspect-[9/16] w-full overflow-hidden rounded-lg bg-foreground/90"
        onClick={() => setActive((v) => !v)}
        role={hasMedia ? "button" : undefined}
        tabIndex={hasMedia ? 0 : undefined}
        onKeyDown={(e) => {
          if (hasMedia && (e.key === "Enter" || e.key === " "))
            setActive((v) => !v);
        }}
        aria-label={active ? "Pause preview" : "Play clip preview"}
      >
        {active && hasMedia && (
          <video
            src={fileUrl}
            autoPlay
            muted
            loop
            playsInline
            className="absolute inset-0 h-full w-full object-cover"
          />
        )}
        {hasMedia ? (
          // Plain <img>: next/image would proxy through the Next server,
          // which has no session cookie -> 401. Browser <img> sends the
          // auth cookie directly. loading=lazy keeps below-the-fold
          // thumbnails off the critical path.
          <img
            src={thumbUrl}
            loading="lazy"
            alt={`Preview of reel ${clip.id}: ${clip.title ?? "untitled"}`}
            className={`absolute inset-0 h-full w-full object-cover rounded-lg ${
              active ? "opacity-0" : "opacity-100"
            } transition-opacity duration-150`}
            onError={(e) => ((e.target as HTMLImageElement).style.display = "none")}
          />
        ) : (
          <div className="skeleton absolute inset-0 rounded-lg" aria-hidden />
        )}

        <span
          className={`absolute left-2 top-2 rounded-[2px] bg-surface/90 px-1.5 py-0.5 text-[11px] font-semibold ${
            STATUS_TONE[status] ?? "text-muted"
          }`}
        >
          {status}
        </span>

        {"pinned" in clip && clip.pinned ? (
          <span className="absolute right-2 top-2 rounded-[2px] bg-cyan px-1.5 py-0.5 text-[11px] font-semibold text-background">
            pinned
          </span>
        ) : null}

        {active && hasMedia && (
          <span className="absolute bottom-2 right-2 text-[11px] text-white/80">
            tap to stop
          </span>
        )}
      </div>

      <div className="flex flex-1 flex-col gap-1.5 p-3">
        <div className="flex items-start justify-between gap-2">
          <h3 className="line-clamp-2 text-[13px] font-semibold leading-snug">
            {clip.title || clip.hook || `Reel ${clip.id}`}
          </h3>
          {onEdit && (
            <>
              <button
                type="button"
                onClick={(e) => { e.stopPropagation(); copyCaption(); }}
                title="Copy caption to clipboard"
                className="shrink-0 rounded-[2px] border border-line px-2 py-0.5 text-[11px] text-muted hover:text-foreground"
              >
                copy
              </button>
              <button
                type="button"
                onClick={(e) => { e.stopPropagation(); onEdit(clip); }}
                className="shrink-0 rounded-[2px] border border-line px-2 py-0.5 text-[11px] text-muted hover:text-foreground"
              >
                edit
              </button>
            </>
          )}
        </div>

        <p className="line-clamp-2 text-xs text-muted">
          {clip.why || clip.description || ""}
        </p>

        <div className="mt-auto flex flex-col gap-1.5 pt-1">
          <WaveformBar clipId={clip.id} score={clip.score} />
          <div className="flex items-center justify-between text-xs text-muted">
            <span className="tabular-nums">{fmtDur(clip.start, clip.end)}</span>
            {scoreBar(clip.score)}
            <AiBadge />
          </div>
        </div>
      </div>
    </article>
  );
}
