import tailwindcss from "@tailwindcss/vite"
import { tanstackStart } from "@tanstack/react-start/plugin/vite"
import viteReact from "@vitejs/plugin-react"
import { defineConfig, type ProxyOptions } from "vite"

import { SITE_URL } from "./src/lib/seo"

// API address reachable from the Vite server.
const API_ORIGIN = process.env.API_INTERNAL_URL ?? "http://localhost:8000"

// Public marketing pages: prerendered and listed in sitemap.xml.
const PUBLIC_PAGES = ["/", "/features", "/developers", "/roadmap"]

// Proxy /api on the app origin to keep auth cookies first-party and avoid CORS preflights.
const proxy: Record<string, ProxyOptions> = {
  "/api": {
    target: API_ORIGIN,
    ws: true,
    changeOrigin: true,
    rewrite: (path) => path.replace(/^\/api/, ""),
  },
}

export default defineConfig({
  server: {
    port: 3000,
    // Allow the tunnel/tailnet hostnames used to reach the dev server.
    allowedHosts: ["openping.siddhantota.in", "hq", "hq.tail39f1bf.ts.net", ".trycloudflare.com"],
    // Bind-mounted source in Docker doesn't deliver inotify events.
    watch: process.env.CHOKIDAR_USEPOLLING === "true" ? { usePolling: true } : undefined,
    proxy,
  },
  preview: { port: 3000, proxy },
  resolve: { tsconfigPaths: true },
  plugins: [
    tailwindcss(),
    tanstackStart({
      // App routes render in the browser from the HTML shell.
      // Shell is rendered from a client-only route; "/" is taken by the prerendered home page.
      spa: { enabled: true, maskPath: "/dashboard" },
      // Public pages ship as full static HTML so search engines and link previews see the content.
      // features.html rather than features/index.html: static hosts would 301 /features to /features/, off the canonical URL.
      prerender: { enabled: true, crawlLinks: false, autoStaticPathsDiscovery: false, autoSubfolderIndex: false, failOnError: true },
      pages: PUBLIC_PAGES.map((path) => ({ path, sitemap: { changefreq: "weekly", priority: path === "/" ? 1 : 0.8 } })),
      sitemap: { host: SITE_URL },
    }),
    // React's Vite plugin must come after Start's.
    viteReact(),
  ],
})
