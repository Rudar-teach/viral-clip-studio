import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Terms · Viral Studio",
  description: "Responsibilities when using Viral Studio.",
};

export default function TermsPage() {
  return (
    <article className="prose-sm max-w-2xl text-sm leading-6 text-foreground">
      <h1 className="mb-4 text-2xl font-semibold">Terms of Use</h1>
      <p className="mb-4 text-muted">
        Viral Studio is a local tool for your own use. These terms are short
        and specific to what this software can and cannot be held to.
      </p>

      <h2 className="mb-2 text-base font-semibold">Content rights</h2>
      <p className="mb-4 text-muted">
        You are responsible for holding the rights to any video you point this
        tool at, and for repurposing it in a way that respects those rights.
        The tool does not check or transfer ownership of source material.
      </p>

      <h2 className="mb-2 text-base font-semibold">Platform terms</h2>
      <p className="mb-4 text-muted">
        Publishing to YouTube and Instagram is governed by their platform
        terms of service. Automated uploads of 15–20 clips in one window can
        trigger YouTube&apos;s &ldquo;unusual activity&rdquo; review, especially
        on a new or unverified channel. Verify your channel and complete the quota
        request before your first full publish run.
      </p>

      <h2 className="mb-2 text-base font-semibold">YouTube quota</h2>
      <p className="mb-4 text-muted">
        A full batch costs roughly 24,000–32,000 quota units per day (15–20
        clips × 1,600 units each, plus thumbnails). This exceeds the default
        10,000-unit daily pool. You must request a 50,000–100,000-unit
        increase in GCP Quotas, and accept that it may be denied. Publishing
        will fail with quota errors until it is granted.
      </p>

      <h2 className="mb-2 text-base font-semibold">Instagram</h2>
      <p className="mb-4 text-muted">
        A personal Instagram account has no posting API. This tool produces a
        ready-to-post bundle (clip, cover, caption, hashtags) and leaves the
        actual upload to you. The professional-account automation path is
        present but off by default.
      </p>

      <h2 className="mb-2 text-base font-semibold">Scheduler limitations</h2>
      <p className="mb-4 text-muted">
        The 5 PM (or your chosen) publish runs on this PC only. If the PC is
        asleep and &ldquo;Wake the computer to run this task&rdquo; is set,
        the task
        fires on wake. If the PC is off, the task fires late on the next
        boot. Nothing is published at a time the PC was powered off.
      </p>

      <h2 className="mb-2 text-base font-semibold">No warranty</h2>
      <p className="text-muted">
        Generated titles, descriptions, and clip selections are
        algorithmic. No outcome (view count, engagement, account standing)
        is promised or implied. The tool may produce clips that perform
        poorly; that is expected and not a defect.
      </p>
    </article>
  );
}
