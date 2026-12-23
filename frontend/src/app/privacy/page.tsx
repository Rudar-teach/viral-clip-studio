import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Privacy · Viral Studio",
  description: "What Viral Studio stores and where your data goes.",
};

export default function PrivacyPage() {
  return (
    <article className="prose-sm max-w-2xl text-sm leading-6 text-foreground">
      <h1 className="mb-4 text-2xl font-semibold">Privacy</h1>
      <p className="mb-4 text-muted">
        Viral Studio runs entirely on this machine. This page states, plainly,
        what it stores and what leaves the computer.
      </p>

      <h2 className="mb-2 text-base font-semibold">What stays on this PC</h2>
      <ul className="mb-4 list-disc pl-5 text-muted">
        <li>Downloaded source videos and decoded audio (in <code className="font-mono">backend/data/cache</code>).</li>
        <li>Rendered clips and captions (in <code className="font-mono">out/</code>).</li>
        <li>The publish queue and job logs (in <code className="font-mono">backend/data/queue</code>).</li>
        <li>Your YouTube OAuth token and API keys, read only from <code className="font-mono">.env</code> and <code className="font-mono">backend/data/youtube</code>.</li>
      </ul>

      <h2 className="mb-2 text-base font-semibold">What leaves the PC</h2>
      <ul className="mb-4 list-disc pl-5 text-muted">
        <li>Downloads from YouTube (via yt-dlp), using the URL you paste.</li>
        <li>Transcription: only when <code className="font-mono">WHISPER_ENGINE=openai</code> is set (otherwise Whisper runs fully offline).</li>
        <li>Titles, descriptions, hashtags: your Anthropic key, to Anthropic.</li>
        <li>Publishing: your Google OAuth credentials, to YouTube.</li>
      </ul>

      <h2 className="mb-2 text-base font-semibold">What it does not do</h2>
      <ul className="list-disc pl-5 text-muted">
        <li>No analytics, no third-party trackers, no cookie consent banners for trackers (there are none).</li>
        <li>No marketing emails, no data sale, no sub-processor sharing.</li>
        <li>Nothing is logged to any remote service.</li>
      </ul>

      <h2 className="mb-2 text-base font-semibold">Retention and deletion</h2>
      <p className="mb-4 text-muted">
        All of the above is kept locally until you delete it: clearing{" "}
        <code className="font-mono">backend/data/cache</code> removes
        downloads and transcripts, and{" "}
        <code className="font-mono">out/</code> plus{" "}
        <code className="font-mono">backend/data/queue</code> remove rendered
        clips and the publish queue. There is no automatic retention timer and
        no remote copy to request deletion of, because nothing is stored
        anywhere but this machine.
      </p>

      <p className="mt-6 text-muted">
        The web panel sets one httpOnly session cookie for login; it is
        signed, expires after 30 days, and is readable only by this origin.
      </p>
    </article>
  );
}
