import type { NextConfig } from "next";

// The API as seen from the Next server (not the browser — see rewrites below).
const API_ORIGIN = process.env.API_INTERNAL_URL ?? "http://localhost:8000";

const nextConfig: NextConfig = {
  // The dev server is reached through the Cloudflare tunnel at this hostname.
  // Without it Next blocks every /_next/* request whose Origin isn't localhost,
  // including the HMR websocket — and the app never hydrates.
  allowedDevOrigins: ["openping.siddhantota.in", "100.100.23.124", "hq", "hq.tail39f1bf.ts.net"],

  // Keep the API on the app's own origin. The browser only ever talks to the
  // tunnel hostname, so there is no CORS preflight and the auth cookie stays
  // first-party (proxy.ts reads it on the same domain).
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${API_ORIGIN}/:path*` }];
  },
};

export default nextConfig;
