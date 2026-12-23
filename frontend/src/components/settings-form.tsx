"use client";

import { useState, useEffect } from "react";
import { motion } from "framer-motion";
import { api } from "@/lib/api";
import { getApiBase, setApiBase } from "@/lib/api-base";

type Template = { id: string; name: string; pattern: string };
type StylePreset = { id: string; name: string; weights: Record<string, number> };

export function TemplateManager({
  templates,
  onRefresh,
}: {
  templates: Template[];
  onRefresh: () => void;
}) {
  const [name, setName] = useState("");
  const [pattern, setPattern] = useState("");

  const create = async () => {
    if (!name.trim() || !pattern.trim()) return;
    await api.createTemplate(name.trim(), pattern.trim());
    setName(""); setPattern("");
    onRefresh();
  };

  const remove = async (id: string) => {
    await api.deleteTemplate(id);
    onRefresh();
  };

  return (
    <div className="rounded-lg border border-line bg-surface p-4">
      <h3 className="text-sm font-semibold mb-3">Caption Templates</h3>
      <div className="flex flex-col gap-2 mb-4">
        <input
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="Template name (e.g. Hook + takeaway)"
          className="h-8 rounded-sm border border-line bg-background px-2 text-xs focus:border-cyan focus:outline-none"
        />
        <textarea
          value={pattern}
          onChange={(e) => setPattern(e.target.value)}
          placeholder="🔥 {hook} — {takeaway} #viral #reels"
          rows={2}
          className="rounded-sm border border-line bg-background px-2 py-1.5 text-xs focus:border-cyan focus:outline-none"
        />
        <button onClick={create} className="self-start rounded-sm bg-cyan px-3 py-1.5 text-xs font-semibold text-background">
          Save template
        </button>
      </div>
      <div className="flex flex-col gap-2">
        {templates.map((t) => (
          <div key={t.id} className="flex items-start justify-between rounded-sm border border-line bg-background p-2.5">
            <div>
              <p className="text-xs font-medium">{t.name}</p>
              <p className="text-[11px] text-muted mt-0.5">{t.pattern}</p>
            </div>
            <button onClick={() => remove(t.id)} className="text-[11px] text-error hover:underline">Delete</button>
          </div>
        ))}
        {templates.length === 0 && <p className="text-xs text-muted">No templates yet.</p>}
      </div>
    </div>
  );
}

export function StylePresetManager({
  presets,
  onRefresh,
}: {
  presets: StylePreset[];
  onRefresh: () => void;
}) {
  const [name, setName] = useState("");
  const [weights, setWeights] = useState({ question: 25, number: 20, bold: 20, listicle: 20, hook: 15 });

  const total = Object.values(weights).reduce((a, b) => a + b, 0);

  const save = async () => {
    if (!name.trim() || total !== 100) return;
    await api.createStylePreset(name.trim(), weights);
    setName(""); setWeights({ question: 25, number: 20, bold: 20, listicle: 20, hook: 15 });
    onRefresh();
  };

  const remove = async (id: string) => {
    await api.deleteStylePreset(id);
    onRefresh();
  };

  return (
    <div className="rounded-lg border border-line bg-surface p-4">
      <h3 className="text-sm font-semibold mb-3">Style Mix Presets</h3>
      <div className="flex flex-col gap-2 mb-4">
        <input
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="Preset name (e.g. Question-heavy)"
          className="h-8 rounded-sm border border-line bg-background px-2 text-xs focus:border-cyan focus:outline-none"
        />
        {Object.entries(weights).map(([k, v]) => (
          <div key={k} className="flex items-center gap-2">
            <label className="w-20 text-[11px] capitalize text-muted">{k}</label>
            <input
              type="range" min={0} max={100}
              value={v}
              onChange={(e) => setWeights((p) => ({ ...p, [k]: Number(e.target.value) }))}
              className="flex-1"
            />
            <span className="w-8 text-right text-[11px] tabular-nums">{v}%</span>
          </div>
        ))}
        <p className={`text-[11px] ${total === 100 ? "text-ok" : "text-error"}`}>Total: {total}% {total !== 100 && "(must be 100%)"}</p>
        <button onClick={save} disabled={total !== 100} className="self-start rounded-sm bg-cyan px-3 py-1.5 text-xs font-semibold text-background disabled:opacity-40">
          Save preset
        </button>
      </div>
      <div className="flex flex-col gap-2">
        {presets.map((p) => (
          <div key={p.id} className="flex items-center justify-between rounded-sm border border-line bg-background p-2.5">
            <div>
              <p className="text-xs font-medium">{p.name}</p>
              <p className="text-[11px] text-muted mt-0.5">
                {Object.entries(p.weights).map(([k, v]) => `${k} ${v}%`).join(" · ")}
              </p>
            </div>
            <button onClick={() => remove(p.id)} className="text-[11px] text-error hover:underline">Delete</button>
          </div>
        ))}
        {presets.length === 0 && <p className="text-xs text-muted">No presets yet.</p>}
      </div>
    </div>
  );
}

export function SettingsForm() {
  const [settings, setSettings] = useState<Record<string, unknown>>({});
  const [templates, setTemplates] = useState<Template[]>([]);
  const [presets, setPresets] = useState<StylePreset[]>([]);
  const [tab, setTab] = useState<"defaults" | "deployment" | "instagram" | "templates" | "presets">("defaults");

  const refresh = async () => {
    const s = await api.getSettings();
    setSettings(s);
    const t = await api.listTemplates();
    setTemplates(t.templates || []);
    const p = await api.listStylePresets();
    setPresets(p.presets || []);
  };

  useEffect(() => { refresh(); }, []);

  const saveDefaults = async () => {
    const patch: Record<string, unknown> = {
      reel_count: settings.reel_count,
      publish_time: settings.publish_time,
      resolution: settings.resolution,
    };
    await api.patchSettings(patch);
  };

  return (
    <div className="mx-auto max-w-2xl flex flex-col gap-6">
      <h1 className="font-display text-2xl font-bold">Settings</h1>

      <div className="rounded-lg border border-line bg-surface flex flex-col h-full">
        {/* left category rail */}
        <div className="border-r border-line bg-surface/50 p-2 hidden sm:flex flex-col gap-0.5">
          <button
            onClick={() => setTab("defaults")}
            className={`w-full flex items-center gap-2 px-2 py-1 rounded-sm text-xs ${tab === "defaults" ? "bg-amber/10 text-amber font-semibold" : "text-muted hover:text-foreground"}`}
          >
            Defaults
          </button>
          <button
            onClick={() => setTab("deployment")}
            className={`w-full flex items-center gap-2 px-2 py-1 rounded-sm text-xs ${tab === "deployment" ? "bg-amber/10 text-amber font-semibold" : "text-muted hover:text-foreground"}`}
          >
            Deployment
          </button>
          <button
            onClick={() => setTab("instagram")}
            className={`w-full flex items-center gap-2 px-2 py-1 rounded-sm text-xs ${tab === "instagram" ? "bg-amber/10 text-amber font-semibold" : "text-muted hover:text-foreground"}`}
          >
            Instagram
          </button>
          <button
            onClick={() => setTab("templates")}
            className={`w-full flex items-center gap-2 px-2 py-1 rounded-sm text-xs ${tab === "templates" ? "bg-amber/10 text-amber font-semibold" : "text-muted hover:text-foreground"}`}
          >
            Captions
          </button>
          <button
            onClick={() => setTab("presets")}
            className={`w-full flex items-center gap-2 px-2 py-1 rounded-sm text-xs ${tab === "presets" ? "bg-amber/10 text-amber font-semibold" : "text-muted hover:text-foreground"}`}
          >
            Style Mix
          </button>
        </div>

        {/* right form area */}
        <div className="p-4 sm:p-6 flex-1 overflow-y-auto">
          {tab === "defaults" && (
            <>
              <h3 className="text-sm font-semibold mb-3">Output defaults</h3>
              <div className="flex flex-col gap-3">
                <label className="flex flex-col gap-1">
                  <span className="text-xs text-muted">Reels per video</span>
                  <select
                    value={String(settings.reel_count ?? 15)}
                    onChange={(e) => setSettings((p) => ({ ...p, reel_count: Number(e.target.value) }))}
                    className="h-8 rounded-sm border border-line bg-background px-2 text-xs focus:border-cyan focus:outline-none"
                  >
                    <option value="10">10</option>
                    <option value="15">15</option>
                    <option value="20">20</option>
                    <option value="30">30</option>
                    <option value="40">40</option>
                  </select>
                </label>
                <label className="flex flex-col gap-1">
                  <span className="text-xs text-muted">Default publish time</span>
                  <input
                    type="time"
                    value={String(settings.publish_time ?? "17:00")}
                    onChange={(e) => setSettings((p) => ({ ...p, publish_time: e.target.value }))}
                    className="h-8 rounded-sm border border-line bg-background px-2 text-xs focus:border-cyan focus:outline-none"
                  />
                </label>
                <label className="flex flex-col gap-1">
                  <span className="text-xs text-muted">Output resolution</span>
                  <select
                    value={String(settings.resolution ?? "1080p")}
                    onChange={(e) => setSettings((p) => ({ ...p, resolution: e.target.value }))}
                    className="h-8 rounded-sm border border-line bg-background px-2 text-xs focus:border-cyan focus:outline-none"
                  >
                    <option value="1080p">1080×1920 (high quality, slower)</option>
                    <option value="720p">720×1280 (fast, smaller files)</option>
                  </select>
                </label>
                <button onClick={saveDefaults} className="self-start rounded-sm bg-cyan px-4 py-2 text-xs font-semibold text-background">
                  Save defaults
                </button>
              </div>
            </>
          )}
          {tab === "deployment" && <DeploymentCard />}
          {tab === "instagram" && <MetaAppCard />}
          {tab === "templates" && <div className="space-y-4"><IgTemplateCard /><TemplateManager templates={templates} onRefresh={refresh} /></div>}
          {tab === "presets" && <StylePresetManager presets={presets} onRefresh={refresh} />}
        </div>
      </div>
    </div>
  );
}

function DeploymentCard() {
  const [base, setBase] = useState("");
  const [msg, setMsg] = useState("");
  useEffect(() => { setBase(getApiBase()); }, []);

  const save = () => {
    setApiBase(base.trim() || null);
    setMsg(base.trim() ? "Saved - the panel will use this backend address." : "Reset to the default backend address.");
  };

  return (
    <div className="rounded-lg border border-line bg-surface p-4">
      <h3 className="text-sm font-semibold mb-1">Deployment</h3>
      <p className="text-[11px] text-muted mb-3">
        The pipeline always runs on this computer. When you open the panel
        from a deployed site (Vercel), point it at the backend here -
        usually the default <code className="font-mono">http://127.0.0.1:8000</code> is right.
      </p>
      <div className="flex flex-col gap-2">
        <input
          value={base}
          onChange={(e) => setBase(e.target.value)}
          placeholder="http://127.0.0.1:8000"
          className="h-8 rounded-sm border border-line bg-background px-2 text-xs focus:border-cyan focus:outline-none"
        />
        <div className="flex items-center gap-3">
          <button onClick={save} className="self-start rounded-sm bg-cyan px-3 py-1.5 text-xs font-semibold text-background">
            Save backend address
          </button>
          <button onClick={() => { setBase("http://127.0.0.1:8000"); setApiBase(null); setMsg("Reset to default."); }}
                  className="text-[11px] text-muted underline-offset-2 hover:underline">
            Reset to default
          </button>
          {msg && <span className="text-[11px] text-ok">{msg}</span>}
        </div>
      </div>
    </div>
  );
}

function MetaAppCard() {
  const [cid, setCid] = useState("");
  const [secret, setSecret] = useState("");
  const [loaded, setLoaded] = useState(false);
  const [msg, setMsg] = useState("");

  useEffect(() => {
    api.getSettings().then((s) => {
      setCid(s.meta_app?.client_id ?? "");
      setSecret(s.meta_app?.client_secret ?? "");
      setLoaded(true);
    }).catch(() => {});
  }, []);

  const save = async () => {
    await api.patchSettings({ meta_app: { client_id: cid, client_secret: secret } });
    setMsg("Saved - the 'Sign in with your Instagram ID' button now works.");
  };

  return (
    <div className="rounded-lg border border-line bg-surface p-4">
      <h3 className="text-sm font-semibold mb-1">Meta app (Instagram sign-in)</h3>
      <p className="text-[11px] text-muted mb-3">
        One-time setup so the <b>Sign in with your Instagram ID</b> button works:
        create an app at <a className="text-cyan underline" href="https://developers.facebook.com/apps/" target="_blank" rel="noreferrer">developers.facebook.com</a>,
        add your <b>App ID</b> and <b>App Secret</b> here, and register the
        callback URL <code className="font-mono">http://127.0.0.1:8000/api/ig/auth/callback</code>{" "}
        as its redirect URI. Credentials stay on this machine.
      </p>
      <div className="flex flex-col gap-2">
        <label className="flex flex-col gap-1">
          <span className="text-xs text-muted">App ID</span>
          <input value={cid} disabled={!loaded} onChange={(e) => setCid(e.target.value)}
                 className="h-8 rounded-sm border border-line bg-background px-2 text-xs focus:border-cyan focus:outline-none" />
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-xs text-muted">App Secret</span>
          <input type="password" value={secret} disabled={!loaded} onChange={(e) => setSecret(e.target.value)}
                 className="h-8 rounded-sm border border-line bg-background px-2 text-xs focus:border-cyan focus:outline-none" />
        </label>
        <div className="flex items-center gap-3">
          <button onClick={save} className="self-start rounded-sm bg-cyan px-3 py-1.5 text-xs font-semibold text-background">
            Save
          </button>
          {msg && <span className="text-[11px] text-ok">{msg}</span>}
        </div>
      </div>
    </div>
  );
}

function IgTemplateCard() {
  const [tpl, setTpl] = useState("");
  const [loaded, setLoaded] = useState(false);
  const [msg, setMsg] = useState("");
  useEffect(() => {
    api.getSettings().then((s) => { setTpl(s.ig?.caption_template ?? ""); setLoaded(true); }).catch(() => {});
  }, []);

  const save = async () => {
    await api.patchSettings({ ig: { caption_template: tpl } });
    setMsg("Saved - used for every reel upload unless you override it in the publish panel.");
  };

  return (
    <div className="rounded-lg border border-line bg-surface p-4">
      <h3 className="text-sm font-semibold mb-1">Instagram caption template</h3>
      <p className="text-[11px] text-muted mb-3">
        One caption shape for every reel you upload to Instagram. Placeholders:{" "}
        <code className="font-mono">{`{hook}`}</code> (clip title),{" "}
        <code className="font-mono">{`{takeaway}`}</code> (first line of the description),{" "}
        <code className="font-mono">{`{hashtags}`}</code> (the clip&apos;s hashtag block).
        Leave empty to post the plain description + hashtags.
      </p>
      <div className="flex flex-col gap-2">
        <textarea
          value={tpl}
          disabled={!loaded}
          onChange={(e) => setTpl(e.target.value)}
          placeholder="🔥 {hook} - {takeaway} {hashtags}"
          rows={3}
          className="rounded-sm border border-line bg-background px-2 py-1.5 text-xs focus:border-cyan focus:outline-none"
        />
        <button onClick={save} className="self-start rounded-sm bg-cyan px-3 py-1.5 text-xs font-semibold text-background">
          Save template
        </button>
        {msg && <p className="text-[11px] text-ok">{msg}</p>}
      </div>
    </div>
  );
}
