# OpenPing

[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](LICENSE)
[![PRs welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](CONTRIBUTING.md)

<p align="center">
  <img src="docs/assets/openping-launch.gif" alt="OpenPing launch video" width="100%">
  <br>
  <a href="https://github.com/Ruki111/OpenPing/blob/main/docs/assets/openping-launch.mp4">Watch the full video with sound</a>
</p>

OpenPing is an open-source, self-hostable WhatsApp workspace for managing contacts, building message
templates, sending broadcasts, and handling conversations in a shared inbox.
It connects to the WhatsApp Cloud API and tracks message outcomes through
signed webhooks.

## Features

- **Shared inbox:** view conversations and live message/status updates over
  WebSockets at `/dashboard/inbox`. Replies and media use rollout flags.
- **Contact imports:** upload CSV and Excel (.xlsx) files, read by the API as
  they arrive, map columns, and import rows in background batches with
  phone-number deduplication.
- **Template management:** create templates, submit them for review, and sync
  templates and review states from Meta.
- **Broadcasts:** send approved standard templates with personalized variables,
  shared attachments, scheduling, pause/resume, and delivery reports.
- **Consent handling:** apply phone-number opt-outs from STOP replies or
  manual changes in the contact list.
- **Authentication:** cookie-based sessions for the workspace admin. A
  self-hosted install needs no email or phone verification, so no SMTP server.

## Stack

| Component | Technology and purpose |
| --- | --- |
| Frontend | React, TypeScript, TanStack Start in SPA mode, Vite, Tailwind CSS |
| API | Python 3.12+, FastAPI, SQLModel, asyncpg |
| PostgreSQL | Accounts, contacts, templates, broadcast progress, inbox indexes |
| RabbitMQ | Durable broadcast jobs, import batches, and webhook intake |
| ClickHouse | Message content, event history, and delivery reports |
| Redis | Upload audiences and their per-contact field values |
| CMS | Payload on Next.js, at `/cms`, with its own PostgreSQL database. See `cms/README.md` |

The API process runs broadcast, inbox, and webhook workers. Contact imports
run in a separate `worker` service. Redis audiences and ClickHouse history
are persistent application data; keep their volumes alongside PostgreSQL.

## Local setup

Install Docker with Compose, Node.js 22, and the pnpm version pinned in
`frontend/package.json`. The development frontend mounts host dependencies,
so install them before starting Compose.

From the repository root:

```bash
cp api/.env.example api/.env
pnpm --dir frontend install --frozen-lockfile
```

Edit `api/.env` and replace `JWT_SECRET_KEY` and `CREDENTIALS_ENCRYPTION_KEY`
with two different random secrets. You can generate each with
`openssl rand -hex 32`. Back up `CREDENTIALS_ENCRYPTION_KEY`: it encrypts stored
WhatsApp credentials. See [Credentials key](#credentials-key).
Leave Meta credentials empty to configure the WhatsApp connection through
onboarding.

```bash
docker compose up -d --build
docker compose ps
```

| Service | Local address |
| --- | --- |
| App | http://localhost:3000 |
| API health | http://localhost:8000/health |
| RabbitMQ management | http://localhost:15672 |

The local RabbitMQ management credentials are `openping` / `openping`, as
defined in `docker-compose.yml`. The Compose file is for development and
includes example service credentials.

Open the app and create the first administrator account. Public signup is
bootstrap-only: it closes once an account exists. Development skips email
verification by default.

Every ID is a UUID. A database from when IDs were integers can't be upgraded in
place: the API refuses to start on one. Recreate the volumes, which deletes
their data: `docker compose down -v`, then `docker compose up -d --build`.

## Connect WhatsApp

Use onboarding to enter the access token, WhatsApp Business Account (WABA),
phone number ID, app secret, and webhook verification token. For local
onboarding, keep `META_CREDENTIALS_SOURCE=auto` with the Meta environment
credentials empty, or explicitly select `database`.

To use environment credentials instead, fill the `META_*` values in
`api/.env` and select `META_CREDENTIALS_SOURCE=environment`. Connection edits
through onboarding are disabled in that mode.

Delivery and inbound messages require a reachable HTTPS callback at
`/webhooks/whatsapp`, the WABA's app subscription, and these webhook fields:
`messages`, `user_preferences` (marketing opt-outs made in WhatsApp),
`message_template_status_update`, `message_template_quality_update`,
`message_template_components_update` and `template_category_update`. Localhost alone cannot receive Meta callbacks. Use a public HTTPS host or a
tunnel. For local development, [`api/scripts/dev_webhook_relay.py`](api/scripts/dev_webhook_relay.py)
is a webhook relay.

Sync templates from the connected WABA before selecting one for a broadcast.
A template needs Meta approval before sending. `SENT` means provider
acceptance; delivery and read confirmation arrive through webhooks.

## Credentials key

`CREDENTIALS_ENCRYPTION_KEY` encrypts the WhatsApp access token and app secret
in PostgreSQL. In production it must have at least 32 characters, or the API
does not start. Development also starts with the public default key, which
protects nothing, and logs a warning.

**Upgrade from a version without this key.** Set the key before you start the
new version, then recreate the API and the flow worker together:

```bash
docker compose up -d --build --force-recreate api flow-worker
```

The API encrypts the stored credentials when it starts. Earlier versions can't
read them, so after a rollback you must connect the number again. Database
backups from before the upgrade still hold the plain token and app secret. If
other people can read those backups, replace both in Meta.

**Change the key.** Move the current value to `CREDENTIALS_ENCRYPTION_OLD_KEYS`,
set a new `CREDENTIALS_ENCRYPTION_KEY`, and run the command above. The API saves
the credentials with the new key when it starts. Then clear
`CREDENTIALS_ENCRYPTION_OLD_KEYS`. If the current value is the default, you
don't need to move it.

**Lost key.** The stored credentials can't be recovered, and the API does not
start until you remove them. Contacts, messages and campaigns stay. Set a new
key, delete the stored connection, then start the services and connect the
number again in onboarding:

```bash
docker compose exec db psql -U postgres -d openping -c "DELETE FROM whatsapp_connections"
docker compose up -d --force-recreate api flow-worker
```

## Connect Discord

The API also runs a Discord bot built on [Pycord](https://docs.pycord.dev). It
stays off until `DISCORD_TOKEN` is set.

1. In the [Discord Developer Portal](https://discord.com/developers/applications),
   create an application. Under **Bot**, reset the token and set it as
   `DISCORD_TOKEN` in `api/.env`.
2. Under **OAuth2 → URL Generator**, select the `bot` and `applications.commands`
   scopes and the **Send Messages** permission, then open the generated URL to
   add the bot to a server.
3. For development, set `DISCORD_GUILD_IDS` to the test server's ID so slash
   commands appear immediately. Global registration can take up to an hour.
4. Recreate the API, then run `/ping` in the server.

Run one API process per bot token: each process opens its own Discord
connection.

## Configuration

The full development template is [api/.env.example](api/.env.example).

| Setting | Purpose |
| --- | --- |
| `META_CREDENTIALS_SOURCE` | Choose `auto`, `database`, or `environment` credentials |
| `IS_WHATSAPP_EMBEDDED_SIGNUP_TURNED_ON` | Show "Connect with Facebook" (Meta Embedded Signup) in onboarding; defaults to `false`. Also set `META_APP_ID`, `META_APP_SECRET` and `META_EMBEDDED_SIGNUP_CONFIG_ID` |
| `PUBLIC_API_URL` | Public API origin displayed during webhook onboarding |
| `FRONTEND_URL` | Frontend origin; the inbox WebSocket accepts connections from it |
| `DEFAULT_COUNTRY_CODE` | Prefix for imported local numbers; defaults to `91` |
| `BROADCAST_RATE_LIMIT` | Lower the sending rate; `0` follows the provider limit |
| `BROADCAST_CONCURRENCY` | Cap in-flight sends; `0` selects automatically |
| `INBOX_REPLIES_ENABLED` | Enable outbound inbox replies; defaults to `false` |
| `INBOX_MEDIA_ENABLED` | Enable inbox media; defaults to `false` |
| `DISCORD_TOKEN` | Turn on the Discord bot; empty keeps it off |

Compose supplies container-network URLs for PostgreSQL, RabbitMQ, ClickHouse,
and Redis. The localhost URLs in the example environment file are for
processes running directly on the host.

PostHog product analytics for the frontend are optional and off by default. See
the [frontend guide](frontend/README.md#product-analytics-optional).

After editing `api/.env`, recreate the backend services to load the values:

```bash
docker compose up -d --force-recreate api
```

## Development and checks

The API and frontend reload source changes during development:

```bash
docker compose logs -f api
```

For frontend development outside Docker, start the backing services and API,
then run `pnpm --dir frontend dev`. The frontend proxies `/api/*` to
`http://localhost:8000`; `API_INTERNAL_URL` overrides that target.

```bash
pnpm --dir frontend build
pnpm --dir frontend lint
```

To run offline API checks, install Python 3.12+ and uv, then:

```bash
cd api
uv sync --frozen
uv run python -m tests.templates.test_meta_payload
uv run python -m tests.broadcasts.test_broadcast_payload
uv run python -m tests.contacts.test_contacts_parser
```

Tests are grouped by feature under [`api/tests/`](api/tests/README.md).
Integration suites also exercise PostgreSQL, RabbitMQ, Redis, and ClickHouse.
Use isolated test databases and the instructions in each suite; never point
them at production data.

## Repository guide

| Path | Contents |
| --- | --- |
| [`api/`](api/) | API routes, domain modules, workers, and Python checks |
| [`api/benchmarks/`](api/benchmarks/) | Synthetic workload and performance tools |
| [`api/scripts/`](api/scripts/) | Development utilities, including the local webhook relay |
| [`frontend/`](frontend/) | App routes, components, stores, and browser utilities |
| [`docs/broadcast.md`](docs/broadcast.md) | Broadcast behavior and sending flow |
| [`docs/inbox.md`](docs/inbox.md) | Inbox architecture, storage, and rollout details |
| [`docker-compose.yml`](docker-compose.yml) | Local services and persistent volumes |

See the [frontend guide](frontend/README.md) for routing and static-build
hosting details.

## Contributing

Contributions are welcome: bug reports, fixes, docs, and features. Read
[CONTRIBUTING.md](CONTRIBUTING.md) before you open a pull request. By taking
part, you agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md).

To report a security problem, do not open a public issue. Follow
[SECURITY.md](SECURITY.md).

## License

OpenPing is licensed under the [Apache License 2.0](LICENSE). Contributions
are licensed under the same terms.
