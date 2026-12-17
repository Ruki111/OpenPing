# OpenPing CMS

[Payload](https://payloadcms.com) on Next.js. Everything lives under `/cms`:
the admin panel is at `/cms` and the API is at `/cms/api`. On production,
`openping.in/cms` forwards to this app.

## Run

With the rest of the stack, from the repository root:

```bash
docker compose up -d --build cms
```

Open http://localhost:3100/cms. The first visit asks you to create the first admin user.

Without Docker (needs a Postgres database):

```bash
cp .env.example .env   # set DATABASE_URL and PAYLOAD_SECRET
pnpm install
pnpm dev               # http://localhost:3000/cms
```

## Change the schema

In development, Payload updates the database schema by itself. Production only
runs migrations, and it runs pending ones on start. After you change a
collection, create a migration and commit it:

```bash
pnpm payload migrate:create <name>
pnpm generate:types
```

## Production settings

- `DATABASE_URL`: its own Postgres database.
- `PAYLOAD_SECRET`: a long random value (`openssl rand -hex 32`). If it changes, every user must sign in again.
- Uploads go to `/app/media` in the container. Mount a volume there and back it up with the database.
