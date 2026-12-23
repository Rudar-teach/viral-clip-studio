"use client";

import { useEffect, useState } from "react";
import type { Batch, Clip } from "@/lib/api";
import { api } from "@/lib/api";

const STYLES = [
  { id: "question", label: "Question" },
  { id: "number", label: "With a number" },
  { id: "bold", label: "Bold claim" },
  { id: "default", label: "Refresh" },
];

/**
 * Per-clip side editor (Feature 2): repackage a clip's title/description/
 * hashtags, re-roll it in a new style, or trim the in/out points. A trim
 * re-renders just this clip (not the batch).
 */
export function ClipEditor({
  clip,
  batch,
  onClose,
  onSaved,
}: {
  clip: Clip;
  batch: Batch;
  onClose: () => void;
  onSaved: (clip: Clip) => void;
}) {
  const [title, setTitle] = useState(clip.title ?? "");
  const [description, setDescription] = useState(clip.description ?? "");
  const [tags, setTags] = useState((clip.hashtags ?? []).join(" "));
  const [start, setStart] = useState(clip.start?.toFixed(1) ?? "");
  const [end, setEnd] = useState(clip.end?.toFixed(1) ?? "");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const [templates, setTemplates] = useState<Array<{ id: string; name: string; pattern: string }>>([]);

  // Load saved caption templates (Phase 5: template apply).
  useEffect(() => {
    api.listTemplates().then((r) => setTemplates(r.templates ?? [])).catch(() => {});
  }, []);

  function applyTemplate(pattern: string) {
    // Fill the title from the pattern's first line; description from the rest.
    const hook = clip.title || clip.hook || "";
    const takeaway = (clip.description || "").split(/[.\n]/)[0] || "";
    const t = pattern
      .replaceAll("{hook}", hook)
      .replaceAll("{takeaway}", takeaway)
      .replaceAll("{hashtags}", (clip.hashtags ?? []).map((h) => `#${h}`).join(" "));
    const nl = t.indexOf("\n");
    if (nl === -1) {
      setTitle(t);
    } else {
      setTitle(t.slice(0, nl).trim());
      setDescription(t.slice(nl + 1).trim());
    }
    setMsg("Template applied - review and save.");
  }

  // Refresh local fields when a different clip is opened.
  useEffect(() => {
    setTitle(clip.title ?? "");
    setDescription(clip.description ?? "");
    setTags((clip.hashtags ?? []).join(" "));
    setStart(clip.start?.toFixed(1) ?? "");
    setEnd(clip.end?.toFixed(1) ?? "");
    setMsg("");
  }, [clip]);

  const changed =
    title !== (clip.title ?? "") ||
    description !== (clip.description ?? "") ||
    tags !== (clip.hashtags ?? []).join(" ") ||
    start !== clip.start?.toFixed(1) ||
    end !== clip.end?.toFixed(1);

  async function reroll(style: string) {
    setBusy(true);
    setMsg("");
    try {
      const r = await api.reroll(batch.batch_id, clip.id, style);
      setTitle(r.title);
      setDescription(r.description);
      setTags((r.hashtags ?? []).join(" "));
      setMsg("Re-rolled. Save to keep it.");
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "Re-roll failed.");
    } finally {
      setBusy(false);
    }
  }

  async function save() {
    setBusy(true);
    setMsg("");
    const trimmed =
      start !== clip.start?.toFixed(1) || end !== clip.end?.toFixed(1);
    try {
      const res = await api.editClip(batch.batch_id, clip.id, {
        title,
        description,
        hashtags: tags ? tags.split(/\s+/).map((t) => t.replace(/^#/, "")) : [],
        start: trimmed ? parseFloat(start) : undefined,
        end: trimmed ? parseFloat(end) : undefined,
      });
      setMsg(trimmed ? "Saved and re-rendered this clip." : "Saved.");
      onSaved(res.clip);
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "Save failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div
      role="dialog"
      aria-label={`Edit ${clip.id}`}
      className="fixed inset-y-0 right-0 z-40 flex w-full max-w-md flex-col border-l border-line bg-surface shadow-2xl"
    >
      <div className="flex items-center justify-between border-b border-line p-4">
        <h3 className="text-sm font-semibold">
          Edit {clip.id}
          {clip.pinned ? <span className="ml-2 text-xs text-cyan">pinned</span> : null}
        </h3>
        <button
          type="button"
          onClick={onClose}
          className="rounded-sm border border-line px-2 py-1 text-xs text-muted hover:text-foreground"
        >
          Close
        </button>
      </div>

      <div className="flex flex-1 flex-col gap-4 overflow-y-auto p-4">
        <div>
          <label className="mb-1 block text-xs font-medium" htmlFor="ce-title">Title</label>
          <input
            id="ce-title"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            className="h-9 w-full rounded-sm border border-line bg-background px-2 text-sm"
          />
        </div>

        <div>
          <label className="mb-1 block text-xs font-medium" htmlFor="ce-desc">Description</label>
          <textarea
            id="ce-desc"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            rows={3}
            className="w-full rounded-sm border border-line bg-background px-2 py-1.5 text-sm"
          />
        </div>

        <div>
          <label className="mb-1 block text-xs font-medium" htmlFor="ce-tags">
            Hashtags (space separated, no #)
          </label>
          <input
            id="ce-tags"
            value={tags}
            onChange={(e) => setTags(e.target.value)}
            className="h-9 w-full rounded-sm border border-line bg-background px-2 text-sm"
          />
        </div>

        <div>
          <span className="mb-1 block text-xs font-medium">Trim (seconds, blank to keep)</span>
          <div className="flex gap-2">
            <label className="flex-1 text-xs text-muted">
              Start
              <input
                type="number" step="0.1" min="0"
                value={start}
                onChange={(e) => setStart(e.target.value)}
                className="mt-0.5 h-9 w-full rounded-sm border border-line bg-background px-2 text-sm text-foreground"
              />
            </label>
            <label className="flex-1 text-xs text-muted">
              End
              <input
                type="number" step="0.1" min="0"
                value={end}
                onChange={(e) => setEnd(e.target.value)}
                className="mt-0.5 h-9 w-full rounded-sm border border-line bg-background px-2 text-sm text-foreground"
              />
            </label>
          </div>
          <p className="mt-1 text-[11px] text-muted">
            Changing start or end re-renders only this clip.
          </p>
        </div>

        <div>
          <span className="mb-1.5 block text-xs font-medium">Re-roll the packaging</span>
          <div className="flex flex-wrap gap-1.5">
            {STYLES.map((s) => (
              <button
                key={s.id}
                type="button"
                disabled={busy}
                onClick={() => reroll(s.id)}
                className="rounded-sm border border-line px-2.5 py-1 text-xs text-foreground disabled:opacity-40"
              >
                {s.label}
              </button>
            ))}
          </div>
        </div>

        {templates.length > 0 && (
          <div>
            <span className="mb-1.5 block text-xs font-medium">Apply a caption template</span>
            <div className="flex flex-col gap-1.5">
              {templates.map((t) => (
                <button
                  key={t.id}
                  type="button"
                  onClick={() => applyTemplate(t.pattern)}
                  className="rounded-sm border border-line bg-background px-2.5 py-1.5 text-left text-xs text-foreground hover:border-cyan"
                >
                  <span className="font-medium">{t.name}</span>
                  <span className="mt-0.5 block text-[11px] text-muted">{t.pattern}</span>
                </button>
              ))}
            </div>
          </div>
        )}
      </div>

      <div className="border-t border-line p-4">
        {msg && <p className="mb-2 text-xs text-muted">{msg}</p>}
        <div className="flex gap-2">
          <button
            type="button"
            onClick={save}
            disabled={busy || !changed}
            className="flex-1 rounded-sm bg-cyan px-4 py-2 text-sm font-semibold text-background disabled:opacity-40"
          >
            {busy ? "Working..." : "Save"}
          </button>
        </div>
      </div>
    </div>
  );
}
