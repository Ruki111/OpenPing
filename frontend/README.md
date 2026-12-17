# OpenPing frontend

A client-only [TanStack Start](https://tanstack.com/start) app (SPA mode): the
build prerenders just the HTML shell and every route renders in the browser.
There are no server components, server functions, or SSR.

## Getting started

```bash
pnpm install
pnpm dev        # http://localhost:3000
```

`/api/*` is proxied to the FastAPI backend (`API_INTERNAL_URL`, default
`http://localhost:8000`) so the browser stays on one origin and the auth cookie
is first-party. Set `VITE_API_URL` to call the API on another origin instead.

## Layout

- `src/routes/` — file-based routes (`routeTree.gen.ts` is generated). Files
  prefixed with `-` are colocated modules, not routes.
- `src/lib/auth.ts` — `beforeLoad` guards that ask `/auth/me` whether the
  session cookie is valid and redirect to `/login` or `/dashboard`.

## Production

`pnpm build` writes static assets and `_shell.html` to `dist/client`. Serve them
from any static host, rewriting unknown paths to `/_shell.html` and routing
`/api/*` to the backend. `pnpm start` previews the build locally with the same
`/api` proxy.

## Product analytics (optional)

[PostHog](https://posthog.com/docs/libraries/js) is off by default. Without a
project token the SDK is never downloaded and nothing is sent. To turn it on,
create `frontend/.env.local`:

```bash
VITE_POSTHOG_PROJECT_TOKEN=phc_your_project_token
VITE_POSTHOG_HOST=https://us.i.posthog.com   # EU Cloud: https://eu.i.posthog.com
```

Vite reads these at build time, so restart the dev server or rebuild after a
change. The project token is public: it ships in the browser bundle.

`src/lib/analytics.ts` sends page views on every page and clicks on the public,
sign-in and sign-up pages. Signed-in users are identified by their user ID only. Click
capture is off in the dashboard and onboarding, and URLs are sent without their
query or hash, because both can contain contact names and phone numbers. Session
replay, heatmaps, error capture and feature flags are off in code, so the
PostHog project settings can't turn them on.

## Inbox live updates

The inbox opens an authenticated WebSocket at `/api/inbox/live`, using the
same cookie as HTTP requests. Vite proxies upgrades to the API. For production,
forward this path with WebSocket support alongside the existing `/api` proxy.
`VITE_API_URL` also determines the socket origin and path prefix.

Reconnect catches up through the conversation revision feed. HTTP polling
remains a fallback while the socket is unavailable. Run the connection checks
with `pnpm test:inbox-live` (Node.js with TypeScript stripping support).
