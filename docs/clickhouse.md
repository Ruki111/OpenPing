# ClickHouse in OpenPing

ClickHouse stores the history of every broadcast message: what the sender did and every status Meta reported. PostgreSQL is still the source of truth for sending. ClickHouse is used for reports and for old broadcasts after their PostgreSQL rows are deleted.

Why it was chosen, the options rejected, and the measured numbers are in the [decision record](Messaging/clickhouse-decision.md).

## How data flows

```text
Sender (sender.py)          Meta webhook (webhooks/controller.py)
      │                                  │
      │ same transaction as the          │ same transaction as the
      │ recipient update                 │ receipt update
      ▼                                  ▼
            PostgreSQL: analytics_outbox
                       │
                       │ relay (relay.py), about once a second,
                       │ up to 5,000 rows; deletes them only after
                       │ ClickHouse accepts the batch
                       ▼
            ClickHouse: message_events  (one row per event, never updated)
                       │
                       │ materialized view, on every insert
                       ▼
            ClickHouse: recipient_state (one row per recipient after merges)
                       │
                       ▼
            GET /broadcasts/{id}/report, and every read of a closed-out broadcast
```

Nothing in ClickHouse is ever updated. Every send outcome and every webhook is a new row.

## What is stored

### PostgreSQL

| Table / column | Purpose |
| --- | --- |
| `analytics_outbox` | Events waiting to be copied to ClickHouse. Emptied by the relay. |
| `broadcasts.history_backfilled` | `FALSE` only on broadcasts created before the outbox existed; they are copied once, then set `TRUE`. |
| `broadcasts.closed_out_at` | Set when close-out has handed the broadcast to ClickHouse. Its recipient rows are then deleted. |

### ClickHouse (database `openping`)

**`message_events`**: one row per event.

| Column | Meaning |
| --- | --- |
| `owner_id`, `broadcast_id`, `recipient_id` | Who, which broadcast, which recipient (PostgreSQL ids) |
| `phone_number_id`, `template_name` | Sending number and template |
| `phone`, `name` | The recipient, as the broadcast recorded them |
| `message_id` | Meta's wamid; empty when Meta rejected the send |
| `status`, `status_rank` | What happened, and its strength (below) |
| `source` | `api` (our send), `webhook` (Meta), `backfill` or `closeout` |
| `event_ts` | Meta's timestamp for webhooks; ours otherwise |
| `received_ts` | When OpenPing recorded it |
| `error_code`, `error`, `pricing_category` | From Meta, when present |

Kept for 13 months. Identical events (same recipient, status and timestamp) are merged into one row in the background.

**`recipient_state`**: one row per recipient, filled automatically from `message_events`. It holds a single number, `state`, whose maximum is the recipient's status. This is what makes reports fast.

### Status order

Same order as PostgreSQL's [`delivery.py`](../api/modules/broadcasts/delivery.py). A recipient's status is its strongest event, so late, repeated or out-of-order webhooks can never move it backwards.

| Event status | Rank | `state` | Reported as |
| --- | ---: | ---: | --- |
| `PENDING` | 0 | 0 | `PENDING` |
| `UNKNOWN` | 0 | 1 | `IN_FLIGHT` |
| `SKIPPED` | 0 | 2 | `SKIPPED` |
| `ACCEPTED` (our send), `SENT` (Meta) | 1 | 4 | `SENT` |
| `FAILED` | 2 | 8 | `FAILED` |
| `DELIVERED` | 3 | 12 | `DELIVERED` |
| `READ`, `PLAYED` | 4 | 16 | `READ` |

The sender writes `UNKNOWN` when a send's outcome is unknown (the recipient stays `IN_FLIGHT` in PostgreSQL), so dashboard counts show it the same way. A recipient released by Resume with "include unknown" stays `IN_FLIGHT` in ClickHouse until it is sent again, because a maximum can't go down.

## API

| Endpoint | Source |
| --- | --- |
| `GET /broadcasts/{id}/report` | Always ClickHouse. Counts per status with the same keys as `GET /broadcasts/{id}`, plus `delivery_outcome`, `delivered_total` (delivered + read) and `read_total`. Recipients with no event yet count as `PENDING`. 503 while ClickHouse is down. |
| `GET /broadcasts`, `GET /broadcasts/{id}`: counts | ClickHouse for every broadcast, so the dashboard reads ClickHouse. They lag webhooks by about a second. If ClickHouse is down, open broadcasts fall back to PostgreSQL counts; a closed-out broadcast's detail returns 503, and the list shows empty counts for it. |
| `GET /broadcasts/{id}`: recipient list, `GET /broadcasts/{id}/export.csv` | PostgreSQL until the broadcast is closed out (sending writes there); ClickHouse after. |
| `POST /broadcasts/{id}/retry` | 409 for a closed-out broadcast. |
| `GET /health/analytics` | Relay status. Not public: Caddy routes only `/health`. |

## Close-out

Runs at API startup and then hourly ([`closeout.py`](../api/modules/analytics/closeout.py)). For each broadcast that finished more than 30 days ago:

1. Wait while any of its events are still in the outbox.
2. Write every recipient's final status into ClickHouse.
3. Compare per-status counts between ClickHouse and PostgreSQL. If they differ, log a warning, keep everything, and try again next hour.
4. Set `closed_out_at`.
5. Delete its recipient rows and delivery receipts in batches, skipping any recipient whose events are still in the outbox.

## Running it locally

ClickHouse starts with the rest of the stack:

```bash
docker compose up -d db rabbitmq clickhouse
```

The API connects through `CLICKHOUSE_URL` (default `http://openping:openping@localhost:8123/`), creates the tables at startup, and starts the relay and close-out loops. If ClickHouse is down, the API still starts and keeps sending; events wait in the outbox.

Query it directly:

```bash
curl -s -u openping:openping 'localhost:8123/?database=openping' \
  --data-binary "SELECT status, source, event_ts FROM message_events WHERE broadcast_id = 397 ORDER BY event_ts"

docker compose exec clickhouse clickhouse-client -u openping --password openping -d openping
```

Campaign counts, as the report computes them:

```sql
SELECT state, count()
FROM recipient_state FINAL
WHERE owner_id = 1 AND broadcast_id = 397
GROUP BY state;
```

Always count recipients this way, or with `argMax(status, status_rank) … GROUP BY recipient_id` over `message_events`. Never count raw `message_events` rows: one recipient has several events, and duplicates exist until ClickHouse merges them.

## Monitoring

```bash
curl -s 127.0.0.1:8000/health/analytics
```

```json
{"outbox_rows": 0, "last_success_seconds": 1, "oldest_pending_seconds": null, "last_error": null}
```

Alert when `last_success_seconds` or `oldest_pending_seconds` goes over 300. A ClickHouse outage shows here as a growing outbox; no events are dropped. Webhooks that never match a recipient (messages not sent by OpenPing) are deleted from the outbox after 7 days.

## Production

[`deployment/compose.webhook.yml`](../deployment/compose.webhook.yml) runs ClickHouse 26.3 LTS, pinned by digest, on `127.0.0.1:8123` only, with the `clickhouse_data` volume. Set `CLICKHOUSE_USER` and `CLICKHOUSE_PASSWORD` (`openssl rand -hex 24`) in the deployment `.env`, or Compose refuses to start. Keep the `clickhouse_data` volume: closed-out broadcasts exist only there.

## Code

| File | What it does |
| --- | --- |
| [`analytics/clickhouse.py`](../api/modules/analytics/clickhouse.py) | HTTP client, table and view creation |
| [`analytics/model.py`](../api/modules/analytics/model.py) | `analytics_outbox` model, status names and ranks |
| [`analytics/relay.py`](../api/modules/analytics/relay.py) | Outbox → ClickHouse, purge of unmatched rows, health state |
| [`analytics/backfill.py`](../api/modules/analytics/backfill.py) | One-time copy of broadcasts older than the outbox |
| [`analytics/reports.py`](../api/modules/analytics/reports.py) | Counts and recipient lists from ClickHouse |
| [`analytics/closeout.py`](../api/modules/analytics/closeout.py) | Close-out and PostgreSQL pruning |

## Tests

Run from `api/` with `DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests` and the local ClickHouse running. Each suite uses its own ClickHouse database and drops it.

| Suite | Covers |
| --- | --- |
| `test_clickhouse_schema.py` | Tables created at startup; restarts keep data; ClickHouse down doesn't stop startup |
| `test_analytics_outbox.py` | Sender and webhook write outbox rows in the same transaction |
| `test_analytics_relay.py` | Relay, crash between insert and delete, ClickHouse down, early webhook, purge, health |
| `test_campaign_report.py` | Report equals PostgreSQL; duplicates and other owners ignored; 404, 503, 401 |
| `test_recipient_state.py` | 3,000 random histories with duplicates, before and after merges |
| `test_analytics_backfill.py` | One-time backfill, repeats, late webhooks after it, merges |
| `test_analytics_closeout.py` | Close-out keeps what users see identical; mismatch, races, ClickHouse down |

## Known limits

- A read receipt that arrives more than 30 days after a broadcast finished is not recorded.
- After close-out, recipient rows show no `contact_id`.
- Reports lag webhooks by about a second, longer while ClickHouse is down.
- Freshly inserted data reads slower until ClickHouse merges it: up to about 0.5 s for 60 lakh recipients, about 20 ms once merged.
- One ClickHouse server, no replica. Back it up.
