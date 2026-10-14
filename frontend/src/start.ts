import { createStart } from "@tanstack/react-start"

// Never run route loaders, guards, or components on the server — not even when
// the Start server handles a request (dev, `vite preview`). The server only
// ever sends the HTML shell; everything else happens in the browser.
export const startInstance = createStart(() => ({
  defaultSsr: false,
}))
