# Development image for the TanStack Start frontend (hot reload via `vite dev`).
FROM node:22-slim

# Enable pnpm via corepack (version pinned in package.json -> packageManager).
RUN corepack enable

WORKDIR /app

# Install deps first for better layer caching.
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile

COPY . .

EXPOSE 3000

# -H 0.0.0.0 so the dev server is reachable from outside the container.
CMD ["pnpm", "dev", "--host", "0.0.0.0"]
