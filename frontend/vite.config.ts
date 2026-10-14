import tailwindcss from "@tailwindcss/vite"
import { tanstackStart } from "@tanstack/react-start/plugin/vite"
import viteReact from "@vitejs/plugin-react"
import { defineConfig, type ProxyOptions } from "vite"

// The API as seen from the Vite server (not the browser — see the proxy below).
const API_ORIGIN = process.env.API_INTERNAL_URL ?? "http://localhost:8000"

// Keep the API on the app's own origin. The browser only ever talks to the
// tunnel hostname, so there is no CORS preflight and the auth cookie stays
// first-party.
const proxy: Record<string, ProxyOptions> = {
  "/api": {
    target: API_ORIGIN,
    changeOrigin: true,
    rewrite: (path) => path.replace(/^\/api/, ""),
  },
}

export default defineConfig({
  server: {
    port: 3000,
    // The dev server is reached through the Cloudflare tunnel / tailnet at
    // these hostnames; Vite rejects requests whose Host it doesn't know.
    allowedHosts: ["openping.siddhantota.in", "hq", "hq.tail39f1bf.ts.net"],
    // Bind-mounted source in Docker doesn't deliver inotify events.
    watch: process.env.CHOKIDAR_USEPOLLING === "true" ? { usePolling: true } : undefined,
    proxy,
  },
  preview: { port: 3000, proxy },
  resolve: { tsconfigPaths: true },
  plugins: [
    tailwindcss(),
    // Client-only app: the build prerenders just the HTML shell, and every
    // route renders in the browser. No SSR, no server components.
    tanstackStart({ spa: { enabled: true } }),
    // React's Vite plugin must come after Start's.
    viteReact(),
  ],
})
