/**
 * Runtime-configurable API base.
 *
 * The build-time default is `NEXT_PUBLIC_API_BASE` ?? "http://127.0.0.1:8000"
 * (inlined by Next at build time). A value saved in localStorage - set from
 * the Settings page, or left by a previous session - overrides it at
 * runtime, so a page hosted on Vercel can keep pointing at the backend on
 * THIS machine (browsers treat 127.0.0.1 as "potentially trustworthy", so
 * HTTPS pages can reach it without mixed-content blocking).
 */
import { tokens } from "./tokens";

const KEY = "vs_api_base";

export function setApiBase(url: string | null): void {
  if (typeof localStorage === "undefined") return;
  if (url && /^https?:\/\/.+/i.test(url)) {
    localStorage.setItem(KEY, url.replace(/\/+$/, ""));
  } else {
    localStorage.removeItem(KEY);
  }
}

export function getApiBase(): string {
  if (typeof localStorage !== "undefined") {
    const stored = localStorage.getItem(KEY);
    if (stored && /^https?:\/\/.+/i.test(stored)) return stored;
  }
  return tokens.apiBase;
}
