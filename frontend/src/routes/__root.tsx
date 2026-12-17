import { HeadContent, Outlet, Scripts, createRootRoute } from "@tanstack/react-router";

import { ThemeProvider } from "next-themes";
import { useEffect } from "react";

import { PhoneSystemTheme } from "@/components/theme-toggle";
import { startAnalytics } from "@/lib/analytics";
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
    ],
  }),
  shellComponent: RootDocument,
  component: Outlet,
});

function RootDocument({ children }: { children: React.ReactNode }) {
  useEffect(startAnalytics, []);

  return (
    // next-themes sets class="dark" on <html> before React hydrates, so the attribute differs on purpose.
    <html lang="en" className="h-full" suppressHydrationWarning>
      <head>
        <HeadContent />
      </head>
      <body className="min-h-full flex flex-col">
        {/* Follows the OS light/dark setting until the user picks one with the toggle (not shown on phones). */}
        <ThemeProvider attribute="class" defaultTheme="system" enableSystem disableTransitionOnChange>
          <PhoneSystemTheme />
          {children}
        </ThemeProvider>
        <Scripts />
      </body>
    </html>
  );
}
