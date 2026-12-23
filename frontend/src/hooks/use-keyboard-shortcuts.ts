"use client";

import { useEffect, useCallback } from "react";

type ShortcutMap = Record<string, (e: KeyboardEvent) => void>;

export function useKeyboardShortcuts(map: ShortcutMap, enabled = true) {
  const handler = useCallback(
    (e: KeyboardEvent) => {
      if (!enabled) return;
      // don't intercept when typing in an input/textarea
      const tag = (e.target as HTMLElement).tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || (e.target as HTMLElement).isContentEditable) return;

      const key = [
        e.ctrlKey || e.metaKey ? `mod+` : "",
        e.shiftKey ? "shift+" : "",
        e.altKey ? "alt+" : "",
        e.key.toLowerCase(),
      ].join("");

      const fn = map[key];
      if (fn) {
        e.preventDefault();
        fn(e);
      }
    },
    [enabled, map],
  );

  useEffect(() => {
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [handler]);
}

/** Builds a human-readable label for display (e.g. "Mod+E"). */
export function shortcutLabel(key: string): string {
  return key
    .replace("mod", "⌘")
    .replace("shift", "⇧")
    .replace("alt", "⌥")
    .replace(/key|arrowleft|arrowright|arrowup|arrowdown/, (m) => {
      const map: Record<string, string> = { arrowleft: "←", arrowright: "→", arrowup: "↑", arrowdown: "↓", key: "" };
      return map[m.toLowerCase()] || m;
    })
    .toUpperCase();
}
