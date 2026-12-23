"use client";

import { useEffect, useState } from "react";

/**
 * We set exactly ONE cookie on this site: the backend's httpOnly session
 * cookie, which is not readable from JS and cannot be toggled here. This
 * banner documents that, and lets the user record their choice. Nothing is
 * tracked, so there is no consent-gated tracker to enable.
 */
export function CookieBanner() {
  const [show, setShow] = useState(true);

  useEffect(() => {
    if (localStorage.getItem("vs_cookie_choice")) setShow(false);
  }, []);

  function dismiss(choice: string) {
    localStorage.setItem("vs_cookie_choice", choice);
    setShow(false);
  }

  if (!show) return null;

  return (
    <div
      role="region"
      aria-label="Cookie notice"
      className="fixed inset-x-0 bottom-0 border-t border-line bg-surface px-4 py-3 text-sm shadow-1 sm:px-6"
    >
      <div className="mx-auto flex max-w-5xl flex-col gap-3 sm:flex-row sm:items-center">
        <p className="text-muted">
          This tool sets one secure login session. No analytics, no trackers,
          no third-party cookies.
        </p>
        <div className="flex shrink-0 gap-2 sm:ml-auto">
          <button
            onClick={() => dismiss("acknowledged")}
            className="rounded-sm bg-foreground px-3 py-1.5 text-sm text-background hover:opacity-90"
          >
            Got it
          </button>
        </div>
      </div>
    </div>
  );
}
