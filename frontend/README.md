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
