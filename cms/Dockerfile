# Next.js standalone build of the CMS. Serves /cms on port 3000.
FROM node:22-slim AS build
RUN corepack enable
WORKDIR /app
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml .npmrc ./
RUN pnpm install --frozen-lockfile
COPY . .
RUN pnpm build

FROM node:22-slim
WORKDIR /app
ENV NODE_ENV=production PORT=3000 HOSTNAME=0.0.0.0 MEDIA_DIR=/app/media
COPY --from=build --chown=node:node /app/.next/standalone ./
COPY --from=build --chown=node:node /app/.next/static ./.next/static
# Uploads live here; mount a volume on it.
RUN mkdir -p media && chown node:node media
USER node
EXPOSE 3000
# Applies pending migrations on start (prodMigrations in payload.config.ts).
CMD ["node", "server.js"]
