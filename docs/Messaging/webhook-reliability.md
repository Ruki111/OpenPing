# Webhook reliability validation and production cutover status

Date: **19 October 2026**. This records executed tests, two reproduced fixes,
and the separate status of production HTTPS setup.

## Result

The new database-backed reliability suite passed **23 checks** after fixes.
The existing broadcast edge-case suite passed **21 checks** after those changes.
Provider sends were mocked; unexpected Graph requests were blocked locally.
The test database was an isolated PostgreSQL 16 container, separate from the
existing OpenPing database and API worker.

See the [machine-readable reliability results](webhook-reliability-results.json)
and [test source](../../api/test_webhook_reliability.py).

## What was tested

| Area | Executed checks |
| --- | --- |
| Verification | Exact challenge, invalid token, missing challenge |
| Signature authentication | Missing/incorrect signature, wrong prefix, changed body bytes, signed Unicode, missing production secret |
| Duplicates | Repeated statuses inside one body, repeated callback requests, no extra receipt/recipient rows |
| Ordering/concurrency | READ survives stale SENT/FAILED and simultaneous reordered callbacks |
| Retry after processing failure | Injected pre-persistence error returns non-200; redelivery persists successfully |
| Retry after failed commit | Injected integrity failure rolls back and returns 503; redelivery creates one receipt |
| Lost acknowledgment | Simulated 503 after the real handler committed; replay remains idempotent |
| Missed/delayed callback | Missing delivery stays unconfirmed, normal resume does not resend, later READ reconciles a completed campaign |
| Durable receipt state | Receipt survives engine disposal/fresh connections and stale replay |

The existing edge-case suite additionally exercised database concurrency,
early delivery/failure callbacks, foreign-WABA isolation, uncertain send
outcomes, and mixed-result broadcasts across recipient chunks.

## Bugs reproduced and fixed

### Missing verification challenge

Before: a correct token/mode without `hub.challenge` returned 200 with an empty
body. The new test failed against that behavior.

After: the listener requires a non-empty challenge and returns 400 when it is
missing. Valid verification still returns the exact plain-text challenge.

### Acknowledging a failed database commit

Before: the handler treated every commit-time `IntegrityError` as a duplicate,
rolled back the transaction, then returned 200. The new test demonstrated an
unpersisted receipt receiving a successful acknowledgment.

After: rollback is followed by HTTP 503, allowing provider redelivery. Existing
conditional upserts handle normal duplicates. The replay test proves the same
event can subsequently persist without duplicate rows.

The initial new-suite run had **21 passed, 2 failed**. The final run had
**23 passed, 0 failed**. No broad exception handler was added that silently
acknowledges arbitrary database failures.

## Test execution

The test database used a local-only port, synthetic credentials, and an
`openping_tests` database name. The suite refuses other database names and
does not treat a missing database as a successful skip.

From `api/`, with a separately provisioned isolated test database:

```bash
DATABASE_URL=postgresql+asyncpg://postgres:TEST_PASSWORD@127.0.0.1:TEST_PORT/openping_tests \
META_CREDENTIALS_SOURCE=environment \
META_ACCESS_TOKEN=stub-token META_APP_SECRET=test-secret \
META_WEBHOOK_VERIFY_TOKEN=test-verify META_WABA_ID=test-waba \
META_PHONE_NUMBER_ID=test-phone APP_ENV=development \
EMAIL_VERIFICATION_REQUIRED=false PYTHONPATH=. \
.venv/bin/python test_webhook_reliability.py --report /tmp/webhook-reliability.json
```

The suite uses the real FastAPI routes, real PostgreSQL writes/queries, and
mocked provider calls. It does not start the application's lifespan/polling
worker; tests drain broadcast work explicitly.

Expected logs for injected failures and existing fixture serialization warnings
are not production delivery failures.

## What these tests do not prove

- Actual Meta redelivery timing across its seven-day window was not measured.
- Lost acknowledgments and transient failures were deliberately injected; a
  real public network outage was not staged.
- Disposing database connections verifies durable stored state, not a full
  server-process kill/restart test.
- A callback that never arrives cannot be manufactured or inferred as delivered.
- The application still lacks a durable raw event inbox for arbitrary replay.
- This is not a seven-million-recipient throughput/load result.

## Production HTTPS status

**Not deployed or marked complete.** A production hostname and reachable target
server were not supplied during this work. Read-only SSH to the existing
`hetzner-app` alias timed out. No DNS records, provider subscriptions, remote
services, credentials, or live messaging state were changed.

Prepared artifacts:

- [Production deployment instructions](../../deployment/README.md)
- [Pinned Caddy/production API Compose configuration](../../deployment/compose.webhook.yml)
- [Exact-path HTTPS proxy configuration](../../deployment/Caddyfile)
- [Environment template](../../deployment/.env.example)
- [Public endpoint verifier](../../deployment/verify_webhook.py)

Caddy configuration validation succeeded in the pinned Caddy 2.11.7 image.
The verifier's six offline tests passed, including secret-safe error output,
redirect refusal, inert payloads, and rejection of invalid deployment URLs.
Neither check issues a public certificate or proves a real HTTPS callback is
reachable. The final cutover requires the actual host/domain, public TLS
verification, Meta callback verification, and real-event persistence.
