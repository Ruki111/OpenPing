import { createStart } from "@tanstack/react-start"

// Serve only the HTML shell; loaders, guards, and components must run in the browser.
export const startInstance = createStart(() => ({
  defaultSsr: false,
}))
