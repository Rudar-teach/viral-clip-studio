/**
 * Design tokens for the studio UI.
 * The Tailwind side of this lives in globals.css (:root + @theme).
 * This module is for anything that needs the values in JS (charts, inline
 * style, motion colors).
 */
export const tokens = {
  color: {
    background: "#0C0E13",
    surface: "#141821",
    foreground: "#EDF0F5",
    muted: "#98A1B1",
    line: "#2A3140",
    signal: "#FF6A2B",
    cyan: "#35D5E8",
    accent: "#FF6A2B",
    accentInk: "#FFB87F",
    accentSoft: "rgba(255, 106, 43, 0.14)",
    ok: "#33D17A",
    warn: "#FFB020",
    error: "#FF5C57",
  },
  radius: { sm: 4, md: 8, lg: 12 },
  shadow: {
    card: "0 1px 3px rgba(20,24,33,0.08)",
  },
  /** API base. Override with NEXT_PUBLIC_API_BASE in .env.local if the
   *  backend ever moves off 127.0.0.1:8000. */
  apiBase: process.env.NEXT_PUBLIC_API_BASE ?? "http://127.0.0.1:8000",
} as const;
