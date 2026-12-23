import type { Metadata } from "next";
import { MotionConfig } from "framer-motion";
import "@fontsource/inter/400.css";
import "@fontsource/inter/600.css";
import "@fontsource/archivo/500.css";
import "@fontsource/archivo/700.css";
import "./globals.css";
import { CookieBanner } from "@/components/cookie-banner";
import { ConsoleBar } from "@/components/console-bar";
import { ToastProvider } from "@/components/toast-provider";

export const metadata: Metadata = {
  title: "Viral Studio",
  description:
    "Turn one YouTube video into 15-20 captioned vertical clips, published on schedule.",
  // No "made with AI" badge. No default create-next-app branding.
  other: {
    "robots": "noindex",
  },
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body>
        {/* reducedMotion="user": every Framer transition below is disabled
            when the OS setting is on. */}
        <MotionConfig reducedMotion="user">
          <ConsoleBar />
          <ToastProvider>
            <main className="mx-auto min-h-screen w-full max-w-5xl px-4 py-8 sm:px-6">
              {children}
            </main>
          </ToastProvider>
          <footer className="mx-auto w-full max-w-5xl px-4 pb-10 sm:px-6">
            <div className="flex flex-wrap items-center gap-x-6 gap-y-2 border-t border-line pt-4 text-sm text-muted">
              <a href="/privacy" className="hover:text-foreground">Privacy</a>
              <a href="/terms" className="hover:text-foreground">Terms</a>
              <span className="ml-auto">Local tool. No data leaves this machine except API calls to the providers you configured.</span>
            </div>
          </footer>
          <CookieBanner />
        </MotionConfig>
      </body>
    </html>
  );
}
