# API tests

Tests are grouped by feature and run as Python modules from `api/`.
The checks keep their existing assertions, fixtures, and database safeguards.

| Package | Coverage |
| --- | --- |
| `analytics/` | Campaign reports, ClickHouse schema, event deduplication, and outages |
| `auth/` | Editing your profile and business details, the address you sign in with, changing your password, the devices you're signed in on, and API tokens |
| `broadcasts/` | Payloads, media, pacing, API behavior, the Temporal workflow, crash recovery, and duplicate sends |
| `contacts/` | Sheet parsing, phone normalization, and shared contact uniqueness |
| `discord/` | Bot startup, reconnects, a rejected token, shutdown, and `/ping` registration |
| `flows/` | Message step settings, Cloud API payloads, how a flow run follows them, and keeping the WhatsApp token out of Temporal history |
| `inbox/` | Inbox integration and authenticated WebSocket updates |
| `templates/` | Meta payload round trips and template API behavior |
| `uploads/` | Batch imports, audience retention, expiry, and recovery |
| `webhooks/` | Reliability, signatures, and access-log redaction |
| `whatsapp/` | Credential sources, connection handling, Embedded Signup, and encrypting stored credentials |

## Offline checks

From the repository root:

```bash
cd api
uv sync --frozen
uv run python -m tests.auth.test_openapi
uv run python -m tests.contacts.test_contacts_parser
uv run python -m tests.discord.test_discord_bot
uv run python -m tests.templates.test_meta_payload
uv run python -m tests.broadcasts.test_broadcast_payload
uv run python -m tests.broadcasts.test_broadcast_media
uv run python -m tests.webhooks.test_webhook_logging
uv run python -m tests.webhooks.test_template_webhooks
uv run python -m tests.whatsapp.test_whatsapp_connection
uv run python -m tests.whatsapp.test_embedded_signup
uv run python -m tests.inbox.test_failure_reason
uv run python -m tests.inbox.test_message_summary
uv run python -m tests.inbox.test_campaign_media
uv run python -m tests.flows.test_flow_messages
uv run python -m tests.flows.test_flow_workflow
# Downloads Temporal's dev server on first run.
uv run python -m tests.flows.test_flow_steps
```

Use `-m tests.<feature>.<test_name>` rather than executing a nested file path;
this resolves application modules and imports shared between suites.

## Integration checks

Integration suites require isolated test services and databases. Read each
suite's module description before running it: some reset their test tables,
and several require PostgreSQL, ClickHouse, RabbitMQ, and Redis together.
Never use production connection URLs. Run suites sequentially when they
share a test database.

Examples from `api/`, after preparing the required services/databases:

```bash
DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests_auth \
  uv run python -m tests.auth.test_profile

DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests_auth \
  uv run python -m tests.auth.test_password

DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests_auth \
  uv run python -m tests.auth.test_business

DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests_auth \
  uv run python -m tests.auth.test_sessions

DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests_auth \
  uv run python -m tests.auth.test_api_tokens

DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests_credentials \
  uv run python -m tests.whatsapp.test_stored_credentials

DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests \
  uv run python -m tests.broadcasts.test_broadcasts_api

DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests_inbox \
  uv run python -m tests.inbox.test_inbox

DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests_ws_local \
  uv run python -m tests.inbox.test_inbox_websocket
```

The WebSocket suite requires a fresh database named `openping_tests_ws_*`.
These scripts do not all use a single test-runner framework; module execution
also runs suites whose checks live in `main()` or `run()`.

The inbox benchmark is in [`../benchmarks/benchmark_inbox.py`](../benchmarks/benchmark_inbox.py).
From `api/`, run `uv run python -m benchmarks.benchmark_inbox --help` for options.
See the [API guide](../README.md#tests) for more suite details.
