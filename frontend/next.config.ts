import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Clip thumbnails + covers are served by the local FastAPI backend.
  images: {
    remotePatterns: [
      {
        protocol: "http",
        hostname: "127.0.0.1",
        port: "8000",
        pathname: "/api/clips/**",
      },
    ],
  },
  // Local tool: never leak stack traces to the browser.
  poweredByHeader: false,
};

export default nextConfig;
