"use client";

import { useCallback, useEffect, useState } from "react";
import { motion } from "framer-motion";
import { api } from "@/lib/api";
import { press } from "@/lib/motion";

type Page = {
  page_id: string;
  page_name: string;
  ig_user_id: string;
  ig_username: string | null;
  ig_followers: number | null;
};

type IgAuth = {
  configured: boolean;
  pages: Page[];
  selected_page_id: string;
  ig_user_id: string;
  updated_at: number | null;
};

/**
 * Instagram connection panel.
 *
 * Not configured -> a "link your account" card with the Meta steps and a
 * token field. Configured -> a picker: which of the linked pages'
 * Instagram accounts the reels should be uploaded to.
 */
export function InstagramAuth({ onConfigured }: { onConfigured?: () => void }) {
  const [state, setState] = useState<IgAuth | null>(null);
  const [token, setToken] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [ok, setOk] = useState("");
  // Meta app credentials needed by the "Sign in with your Instagram ID"
  // button. Loaded from settings so the setup lives on this page.
  const [meta, setMeta] = useState({ client_id: "", client_secret: "" });
  const [metaSaved, setMetaSaved] = useState(false);

  const refresh = useCallback(() => {
    api.igAuth().then(setState).catch(() => setErr("Could not read the Instagram connection."));
  }, []);

  useEffect(() => {
    refresh();
    api.getSettings().then((s) => {
      setMeta({ client_id: s.meta_app?.client_id ?? "", client_secret: s.meta_app?.client_secret ?? "" });
    }).catch(() => {});
  }, [refresh]);

  const saveMeta = async () => {
    setBusy(true); setErr(""); setOk("");
    try {
      await api.patchSettings({ meta_app: { client_id: meta.client_id.trim(),
                                             client_secret: meta.client_secret.trim() } });
      setMetaSaved(true);
      setOk("Meta app saved - the sign-in button now works.");
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Could not save the Meta app details.");
    } finally {
      setBusy(false);
    }
  };

  const link = async () => {
    setBusy(true); setErr(""); setOk("");
    try {
      const s = await api.igAuthSaveToken(token.trim());
      setToken("");
      await refresh();
      setOk("Connected. Pick which page your reels should go to below.");
      onConfigured?.();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Could not link the token.");
    } finally {
      setBusy(false);
    }
  };

  const signIn = async () => {
    setBusy(true); setErr(""); setOk("");
    try {
      const { url } = await api.igSignIn();
      if (url) {
        // Opens Meta's official sign-in page; on approve it redirects back
        // to the local backend, which stores the connection. Then the
        // panel picks itself up on the next check.
        window.open(url, "_blank", "noopener");
        setOk("Meta sign-in opened in a new tab - log in with your Instagram account there, approve once, then come back and hit Re-check.");
        setTimeout(refresh, 8000);
        setTimeout(refresh, 30000);
      } else {
        setErr("Sign-in is not configured yet. Add your Meta app details below first.");
      }
    } catch (e) {
      // A 409 means the backend has no Meta app credentials yet - point
      // the user at the setup fields instead of the raw JSON.
      const msg = e instanceof Error ? e.message : "Could not start Meta sign-in.";
      if (msg.includes("409")) {
        setErr("This button needs your Meta app (App ID + Secret) below. Add it, save, then click again.");
      } else {
        setErr(msg);
      }
    } finally {
      setBusy(false);
    }
  };

  const pick = async (pageId: string) => {
    setBusy(true); setErr("");
    try {
      await api.igAuthSelectPage(pageId);
      await refresh();
      setOk("Page selected - reels will upload there.");
      onConfigured?.();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Could not select that page.");
    } finally {
      setBusy(false);
    }
  };

  const clearAll = async () => {
    setBusy(true); setErr("");
    try {
      await api.igAuthClear();
      setToken("");
      await refresh();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Could not clear the connection.");
    } finally {
      setBusy(false);
    }
  };

  if (state === null) {
    return (
      <div className="rounded-lg border border-line bg-surface p-5">
        <p className="text-xs text-muted">Checking the Instagram connection…</p>
        {err && <p className="mt-2 text-xs text-error">{err}</p>}
      </div>
    );
  }

  // ------------------------------------------------------------------ setup
  if (!state.configured) {
    return (
      <div className="rounded-lg border border-line bg-surface p-5">
        <h3 className="font-display text-lg font-bold tracking-tight">
          Sign in to Instagram
        </h3>
        <p className="mt-1 mb-4 text-xs text-muted">
          Log in with your Instagram account - then every reel uploads
          automatically, one by one, with its caption and hashtags.
          (Needs a <b className="text-foreground">Business or Creator</b> account
          linked to a Facebook Page; a personal account has no upload API -
          until then only the manual <code className="font-mono">ig_bundle.zip</code> works.)
        </p>

        <div className="mb-4 flex flex-col gap-2">
          <motion.button
            whileTap={press}
            onClick={signIn}
            disabled={busy}
            className="flex items-center justify-center gap-2 rounded-sm bg-cyan px-4 py-3 text-sm font-semibold text-background disabled:opacity-40"
          >
            <span className="text-base">🔗</span>
            {busy ? "Opening sign-in…" : "Sign in with your Instagram ID"}
          </motion.button>
          <p className="text-[11px] text-muted">
            Opens Meta&apos;s official sign-in page in a new tab - log in with
            your Instagram account, approve once, and the connection is saved
            on this machine. Then hit <b className="text-foreground">Re-check</b> below.
          </p>
          <button onClick={refresh} className="self-start text-xs text-muted underline-offset-2 hover:underline">
            Re-check connection
          </button>
        </div>

        {/* One-time Meta app setup (what the sign-in button needs). */}
        <details className="mb-4 text-xs" open>
          <summary className="cursor-pointer font-medium text-foreground">
            {metaSaved || (meta.client_id && meta.client_secret)
              ? "Meta app (App ID + Secret)"
              : "⚙️ Set up the sign-in button (App ID + Secret) - needed once"}
          </summary>
          <p className="mt-2 text-[11px] text-muted">
            Create an app at{" "}
            <a className="text-cyan underline" href="https://developers.facebook.com/apps/" target="_blank" rel="noreferrer">developers.facebook.com</a>,
            copy its <b>App ID</b> and <b>App Secret</b>, and register the callback
            URL <code className="font-mono">http://127.0.0.1:8000/api/ig/auth/callback</code>{" "}
            as its redirect URI. Then the button above signs you in with your Instagram ID.
          </p>
          <div className="mt-2 flex flex-col gap-2">
            <label className="flex flex-col gap-1">
              <span className="text-[11px] text-muted">Meta App ID</span>
              <input value={meta.client_id} onChange={(e) => setMeta((p) => ({ ...p, client_id: e.target.value }))}
                placeholder="e.g. 1234567890"
                className="h-8 rounded-sm border border-line bg-background px-2 text-xs focus:border-cyan focus:outline-none" />
            </label>
            <label className="flex flex-col gap-1">
              <span className="text-[11px] text-muted">Meta App Secret</span>
              <input type="password" value={meta.client_secret}
                onChange={(e) => setMeta((p) => ({ ...p, client_secret: e.target.value }))}
                placeholder="your app secret"
                className="h-8 rounded-sm border border-line bg-background px-2 text-xs focus:border-cyan focus:outline-none" />
            </label>
            <button onClick={saveMeta} disabled={busy || !meta.client_id || !meta.client_secret}
              className="self-start rounded-sm border border-line bg-background px-3 py-1.5 text-xs font-medium disabled:opacity-40">
              Save Meta app
            </button>
          </div>
        </details>

        <details className="text-xs text-muted">
          <summary className="cursor-pointer font-medium text-foreground">
            Prefer to paste a token manually?
          </summary>
          <ol className="mb-3 mt-2 list-decimal space-y-1 pl-5">
            <li>Switch the account to Creator or Business in the Instagram app.</li>
            <li>
              In a <a className="text-cyan underline" href="https://developers.facebook.com/apps/" target="_blank" rel="noreferrer">Meta developer app</a>,
              generate a token with{" "}
              <code className="font-mono">instagram_business_basic</code> +{" "}
              <code className="font-mono">pages_show_list</code> (long-lived preferred).
            </li>
            <li>Paste it below - it links the account and stores it here.</li>
          </ol>
          <div className="flex flex-col gap-2">
            <input
              type="password"
              value={token}
              onChange={(e) => setToken(e.target.value)}
              placeholder="Paste the access token (or the whole JSON copy from Meta's generator)"
              className="h-9 rounded-sm border border-line bg-background px-2 text-xs focus:border-cyan focus:outline-none"
            />
            <motion.button
              whileTap={press}
              onClick={link}
              disabled={busy || !token.trim()}
              className="self-start rounded-sm border border-line bg-background px-4 py-1.5 text-xs font-medium disabled:opacity-40"
            >
              {busy ? "Linking…" : "Link account"}
            </motion.button>
          </div>
        </details>

        {ok && <p className="mt-3 text-xs text-ok">{ok}</p>}
        {err && <p className="mt-3 text-xs text-error">{err}</p>}
      </div>
    );
  }

  // ------------------------------------------------------------------ pick
  const selected = state.pages.find((p) => p.page_id === state.selected_page_id);
  return (
    <div className="rounded-lg border border-line bg-surface p-5">
      <div className="mb-1 flex items-baseline gap-2">
        <h3 className="font-display text-lg font-bold tracking-tight">Instagram</h3>
        <span className="rounded-full border border-ok/30 bg-ok/10 px-2 py-0.5 text-[10px] font-semibold text-ok">
          Connected
        </span>
      </div>
      <p className="mb-4 text-xs text-muted">
        Which page should your reels be uploaded to? Each Facebook page you
        control shows below with its linked Instagram account.
      </p>

      {state.pages.length === 0 ? (
        <div className="mb-3 rounded-md border border-warn/30 bg-warn/5 p-3 text-xs text-warn">
          The token is valid but no Facebook pages are linked to it. In Meta
          Business Manager, link a page to the app, then re-link the token.
        </div>
      ) : (
        <div className="mb-3 flex flex-col gap-2">
          {state.pages.map((p) => {
            const active = p.page_id === state.selected_page_id;
            return (
              <div
                key={p.page_id}
                className={`flex items-center justify-between rounded-md border p-3 ${
                  active ? "border-cyan/50 bg-cyan/5" : "border-line bg-background"
                }`}
              >
                <div>
                  <p className="text-xs font-semibold">
                    {p.page_name}
                    <span className="ml-2 font-normal text-muted">
                      {p.ig_username ? `→ @${p.ig_username}` : "· no Instagram linked"}
                    </span>
                  </p>
                  {p.ig_followers != null && (
                    <p className="text-[11px] text-muted">{p.ig_followers.toLocaleString()} followers</p>
                  )}
                </div>
                <motion.button
                  whileTap={press}
                  onClick={() => pick(p.page_id)}
                  disabled={busy || !p.ig_user_id}
                  className={`rounded-sm px-3 py-1.5 text-xs font-semibold disabled:opacity-40 ${
                    active ? "border border-cyan/40 bg-cyan/10 text-cyan" : "bg-cyan text-background"
                  }`}
                >
                  {active ? "Uploading here" : "Upload here"}
                </motion.button>
              </div>
            );
          })}
        </div>
      )}

      {selected?.ig_user_id && (
        <p className="mb-3 text-xs text-muted">
          Reels will be posted to <b className="text-foreground">@{selected.ig_username ?? selected.page_name}</b>
          {" "}with the caption template and hashtags from the batch.
        </p>
      )}

      <div className="flex gap-2 text-xs">
        <button onClick={refresh} className="text-muted underline-offset-2 hover:underline">
          Re-check
        </button>
        <button onClick={clearAll} disabled={busy} className="text-error underline-offset-2 hover:underline disabled:opacity-40">
          Disconnect
        </button>
      </div>
      {ok && <p className="mt-2 text-xs text-ok">{ok}</p>}
      {err && <p className="mt-2 text-xs text-error">{err}</p>}
    </div>
  );
}
