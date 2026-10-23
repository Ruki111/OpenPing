import { createStart } from "@tanstack/react-start"

// Serve only the HTML shell; loaders, guards, and components must run in the browser.
// Public marketing pages opt back in with `ssr: true` so they prerender to full HTML.
export const startInstance = createStart(() => ({
  defaultSsr: false,
}))
