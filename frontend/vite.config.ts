import tailwindcss from "@tailwindcss/vite"
import { tanstackStart } from "@tanstack/react-start/plugin/vite"
import viteReact from "@vitejs/plugin-react"
import { defineConfig, type ProxyOptions } from "vite"

// API address reachable from the Vite server.
const API_ORIGIN = process.env.API_INTERNAL_URL ?? "http://localhost:8000"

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
    allowedHosts: ["openping.siddhantota.in", "hq", "hq.tail39f1bf.ts.net"],
    // Bind-mounted source in Docker doesn't deliver inotify events.
    watch: process.env.CHOKIDAR_USEPOLLING === "true" ? { usePolling: true } : undefined,
    proxy,
  },
  preview: { port: 3000, proxy },
  resolve: { tsconfigPaths: true },
  plugins: [
    tailwindcss(),
    // Prerender the HTML shell only; routes render in the browser.
    tanstackStart({ spa: { enabled: true } }),
    // React's Vite plugin must come after Start's.
    viteReact(),
  ],
})
