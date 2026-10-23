import { HeadContent, Outlet, Scripts, createRootRoute } from "@tanstack/react-router";

import { ThemeProvider } from "next-themes";

import { SITE_URL } from "@/lib/seo";

import appCss from "../styles.css?url";

export const Route = createRootRoute({
  // Root has no loaders or guards; it must render on the server for the public pages beneath it to.
  ssr: true,
  head: () => ({
    meta: [
      { charSet: "utf-8" },
      { name: "viewport", content: "width=device-width, initial-scale=1" },
      { title: "OpenPing · Every WhatsApp conversation, in one place" },
      {
        name: "description",
        content:
          "A self-hosted WhatsApp workspace on the official Cloud API: campaigns, a shared inbox, contacts and templates. Apache 2.0 licensed.",
      },
      { property: "og:type", content: "website" },
      { property: "og:site_name", content: "OpenPing" },
      { property: "og:locale", content: "en_US" },
      { name: "twitter:card", content: "summary_large_image" },
      // Crawlers need an absolute URL for the share image.
      { property: "og:image", content: `${SITE_URL}/og-image.png` },
      { property: "og:image:width", content: "1200" },
      { property: "og:image:height", content: "630" },
      { property: "og:image:alt", content: "OpenPing: every WhatsApp conversation, in one place" },
      { name: "twitter:image", content: `${SITE_URL}/og-image.png` },
    ],
    links: [
      { rel: "stylesheet", href: appCss },
      { rel: "icon", href: "/favicon.svg", type: "image/svg+xml" },
      { rel: "icon", href: "/favicon.ico", sizes: "48x48" },
      { rel: "apple-touch-icon", href: "/apple-touch-icon.png" },
      { rel: "preconnect", href: "https://fonts.googleapis.com" },
      // The font files themselves come from gstatic; connecting early shortens first paint.
      { rel: "preconnect", href: "https://fonts.gstatic.com", crossOrigin: "anonymous" },
      {
        rel: "stylesheet",
        href: "https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=Inter+Tight:wght@500;600;700&family=JetBrains+Mono:wght@400;500&display=swap",
      },
    ],
  }),
  shellComponent: RootDocument,
  component: Outlet,
});

function RootDocument({ children }: { children: React.ReactNode }) {
  return (
    // next-themes sets class="dark" on <html> before React hydrates, so the attribute differs on purpose.
    <html lang="en" className="h-full" suppressHydrationWarning>
      <head>
        <HeadContent />
      </head>
      <body className="min-h-full flex flex-col">
        {/* Follows the OS light/dark setting until the user picks one with the toggle. */}
        <ThemeProvider attribute="class" defaultTheme="system" enableSystem disableTransitionOnChange>
          {children}
        </ThemeProvider>
        <Scripts />
      </body>
    </html>
  );
}
