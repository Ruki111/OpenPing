# Decision record: ClickHouse for message history

Decision date: **19 October 2026**. Status: **accepted**. Implementation: **done**. All [implementation steps](#implementation-steps) complete; live-tested on 19 October 2026 (broadcast 397: accepted, sent, delivered and read events in ClickHouse, report equal to PostgreSQL).

> **Being replaced (19 October 2026):** messages move to ClickHouse only, and the outbox, relay, backfill and close-out are removed. See [Messages live only in ClickHouse](clickhouse-only-messages.md). Until that is built, this record still describes the running code.

## Decision

OpenPing will add **ClickHouse** as the store for message history and delivery reports. Every send outcome and every status webhook becomes one appended row. Nothing in ClickHouse is ever updated.

PostgreSQL stays the source of truth for everything the sender needs: users, contacts, templates, broadcasts, opt-outs, claims and leases, and recipient rows while a broadcast is active. Recipient rows are deleted from PostgreSQL once their broadcast has been handed over to ClickHouse and checked (see [close-out](#close-out-and-postgresql-pruning)).

## Problem

A campaign of 60 lakh messages produces 1.5–2 crore status webhooks. Reporting must group them by status (sent, delivered, read, failed) quickly, keep the full status history, and let PostgreSQL stay small. Today the recipient table grows without limit and keeps only each recipient's latest status.

ClickHouse stores columns compressed and aggregates tens of millions of rows quickly. Its weak point is updating rows, so the design never updates rows. Measured speeds are in [report performance](#report-performance): for one campaign's current counts, PostgreSQL is not slow; ClickHouse's gains are storage, full history, and analytics across campaigns.

## Options considered

| Option | Result | Reason |
| --- | --- | --- |
| PostgreSQL with summary counters | Rejected | Counters drift with duplicate and out-of-order webhooks, and every new report needs another summary table. |
| ClickHouse, one row per message updated in place | Rejected | `ALTER TABLE … UPDATE` is a slow background mutation. |
| ClickHouse, partial rows merged by `AggregatingMergeTree` | Rejected | Every partial row must already know the full sort key (owner, date), which a webhook does not carry. It needs a Redis lookup to work. [Langfuse](https://langfuse.com/handbook/product-engineering/infrastructure/clickhouse) found partial-row merging hard to operate and [moved to complete, unchanging rows](https://langfuse.com/resources/engineering/clickhouse-at-agent-scale). |
| ScyllaDB / Cassandra | Rejected | Fast upserts, weak aggregation. Reporting is the requirement. |
| **ClickHouse, complete append-only event rows** | **Selected** | Inserts only. Every row is complete when written. Status is reduced at query time. |
| Dropping PostgreSQL entirely | Rejected | Claims, leases, opt-outs and retries need transactions and unique constraints, which ClickHouse does not have. |

## What lives where

| Data | Store | Kept for |
| --- | --- | --- |
| Users, contacts, templates, opt-outs, WhatsApp settings | PostgreSQL | Until deleted by the user |
| Broadcasts (campaign row) | PostgreSQL | Indefinitely; one small row per campaign |
| Recipient rows, `delivery_receipts` | PostgreSQL | Until the broadcast is closed out, at least 30 days after it finishes |
| `analytics_outbox` | PostgreSQL | Until the relay has copied each row into ClickHouse |
| `message_events` | ClickHouse | 13 months (TTL) |

## Status rules

Meta sends `sent`, `delivered`, `read`, `played` and `failed` ([status reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/status)). Updates can arrive late, twice or out of order, and `read` can arrive without `delivered` ("it's implied that the message was delivered since it was read").

ClickHouse uses the same ordering as [`delivery.py`](../../api/modules/broadcasts/delivery.py), so both stores always agree on a recipient's status:

| Status | Rank | Written by |
| --- | ---: | --- |
| `PENDING`, `UNKNOWN`, `SKIPPED` | 0 | Sender (`SKIPPED`) or close-out |
| `ACCEPTED` | 1 | Sender: Meta's API returned a wamid |
| `SENT` | 1 | Webhook |
| `FAILED` | 2 | Sender (API rejected) or webhook |
| `DELIVERED` | 3 | Webhook |
| `READ`, `PLAYED` | 4 | Webhook |

A recipient's status is the status with the highest rank among its events. A late `FAILED` never overrides `DELIVERED` or `READ`.

## ClickHouse schema

```sql
CREATE TABLE message_events (
  owner_id         UInt64,
  broadcast_id     UInt64,
  recipient_id     UInt64,                   -- broadcast_recipients.id, immutable
  phone_number_id  LowCardinality(String),
  template_name    LowCardinality(String),
  phone            String,
  message_id       Nullable(String),         -- wamid; NULL when the API rejected the send
  status           LowCardinality(String),
  status_rank      UInt8,
  source           LowCardinality(String),   -- 'api', 'webhook' or 'closeout'
  event_ts         DateTime64(3, 'UTC'),     -- Meta's timestamp for webhooks; ours otherwise
  received_ts      DateTime64(3, 'UTC'),     -- when OpenPing recorded it
  error_code       Nullable(UInt32),
  error            Nullable(String),
  pricing_category LowCardinality(Nullable(String))
) ENGINE = ReplacingMergeTree
PARTITION BY toYYYYMM(event_ts)
ORDER BY (owner_id, broadcast_id, recipient_id, status, event_ts)
TTL toDateTime(event_ts) + INTERVAL 13 MONTH;
```

- **Identity is the recipient, not the wamid.** A send rejected by Meta has no wamid, and a resumed recipient can get a second one. `recipient_id` is PostgreSQL's primary key and exists from the moment the broadcast is created.
- **The sort key is the event's identity.** The same event written twice has the same key and lands in the same partition (the key contains `event_ts`), so a merge removes the copy.
- **Phone numbers are stored.** Recipient-level history and exports must still work after PostgreSQL is pruned. They expire with the 13-month TTL.

### Per-recipient summary: `recipient_state`

```sql
CREATE TABLE recipient_state (
  owner_id      UInt64,
  broadcast_id  UInt64,
  recipient_id  UInt64,
  state         SimpleAggregateFunction(max, UInt8),
  last_event_ts SimpleAggregateFunction(max, DateTime64(3, 'UTC'))
) ENGINE = AggregatingMergeTree
ORDER BY (owner_id, broadcast_id, recipient_id)
TTL toDateTime(last_event_ts) + INTERVAL 13 MONTH;
```

- **Filled by a materialized view** (`recipient_state_mv`) on every insert into `message_events`. Background merges fold each recipient to one row. At startup, if the table is empty but `message_events` is not, it is filled from the existing events once.
- **`state` is a number whose maximum is the recipient's status:** `status_rank × 4` keeps the order from `delivery.py`, and the rank-0 statuses get their own values:

  | state | 0 | 1 | 2 | 4 | 8 | 12 | 16 |
  | --- | --- | --- | --- | --- | --- | --- | --- |
  | Reported as | `PENDING` | `IN_FLIGHT` | `SKIPPED` | `SENT` | `FAILED` | `DELIVERED` | `READ` |
  | From events | `PENDING` | `UNKNOWN` | `SKIPPED` | `ACCEPTED`, `SENT` | `FAILED` | `DELIVERED` | `READ`, `PLAYED` |

- **The maximum ignores order and duplicates,** so late, reordered and repeated events can never move a recipient backwards. This is why it is safe even though merges happen whenever ClickHouse chooses.

Campaign report (`GET /broadcasts/{id}/report`):

```sql
SELECT state, count()
FROM recipient_state FINAL
WHERE owner_id = {owner:UInt64} AND broadcast_id = {broadcast:UInt64}
GROUP BY state;
```

`FINAL` folds rows that haven't merged yet, so the counts are right before and after merges. While a broadcast is active, recipients not yet attempted have no event. They are `broadcasts.total` minus the recipients counted, reported as `PENDING`.

### Backfill of older broadcasts

Broadcasts created before the outbox existed have `broadcasts.history_backfilled = FALSE` (the column's default when it is added). The relay loop takes one per pass and, in one PostgreSQL transaction, writes one `source='backfill'` outbox row per recipient with its current status (`IN_FLIGHT` as `UNKNOWN`, `event_ts` = the recipient's `updated_at`), then sets the flag. The rows then go through the normal relay. New broadcasts are created with the flag `TRUE`, because their events already flow through the outbox.

### Report performance

Measured on 19 October 2026 on the development machine (12 cores, 15 GB RAM, ClickHouse 26.3, PostgreSQL 16 in Docker), with one campaign of 60 lakh recipients: 90% delivered, 60% read, 5% failed, which is 2.13 crore events.

| Query | Time |
| --- | ---: |
| **`GET /broadcasts/{id}/report`: `recipient_state FINAL`, merged** | **0.011–0.022 s** |
| The same, merges stopped, 30 unmerged parts (worst case) | 0.47–0.59 s |
| PostgreSQL, current `GROUP BY status` over one row per recipient | 0.34–0.37 s |
| ClickHouse, reducing raw events per recipient (`argMax`, the first report query) | 0.54–0.62 s |

| Storage | Size |
| --- | ---: |
| ClickHouse `message_events`, 2.13 crore events with full history | 151 MiB |
| PostgreSQL `broadcast_recipients`, 60 lakh rows with latest status only, with indexes | 888 MB |

Reducing raw events on every read was slower than PostgreSQL, so the report reads `recipient_state` instead. Normally merges run continuously and keep the parts per broadcast few, so the merged figure is the usual case. The worst case, with merges stopped, is no slower than reducing raw events.

## Ingestion: transactional outbox and relay

RabbitMQ is **not** used here. Publishing to it after a PostgreSQL commit leaves a gap: a crash between the commit and the publish loses the event. The outbox closes that gap and also does the batching.

```sql
CREATE TABLE analytics_outbox (
  id               bigserial PRIMARY KEY,
  recipient_id     bigint,        -- set by the sender; NULL for webhooks
  message_id       text,          -- wamid; set by webhooks
  waba_id          text NOT NULL,
  status           text NOT NULL,
  source           text NOT NULL,
  event_ts         timestamptz NOT NULL,
  received_ts      timestamptz NOT NULL DEFAULT now(),
  error_code       integer,
  error            text,
  pricing_category text
);
CREATE INDEX ON analytics_outbox (message_id) WHERE recipient_id IS NULL;
```

1. **Write in the same transaction.** The sender's `_persist_outcomes` and the webhook's `_handle_status` insert outbox rows in the transaction that updates PostgreSQL. Either both commit or neither does.
2. **Webhooks write every status they parse**, including duplicates and late lower-rank statuses. They carry Meta's timestamp, which the history needs. The ranked recipient update in PostgreSQL is unchanged.
3. **The relay** is a loop in the API process, next to the RabbitMQ scheduler. About once a second it:
   - selects up to 5,000 outbox rows that resolve to a recipient (`recipient_id` set, or `message_id` matching a recipient of a broadcast on the same WABA), with `FOR UPDATE SKIP LOCKED`, oldest first;
   - joins the broadcast and recipient to fill in owner, broadcast, number, template and phone;
   - inserts them into ClickHouse in one batch and waits for the insert to succeed;
   - deletes those outbox rows and commits.
4. **ClickHouse is down:** the insert fails, nothing is deleted, the relay retries with backoff. Sending and webhooks carry on. Rows wait in PostgreSQL.

## Event-loss recovery

| Failure | What happens |
| --- | --- |
| Our webhook returns non-200 or times out | Meta retries the webhook (existing behavior). |
| API crashes before the PostgreSQL commit | Nothing was committed; Meta retries the webhook, and the sender's work is resumed from PostgreSQL. |
| API crashes after the commit | The outbox row is committed with the state change; the relay copies it later. |
| Relay crashes before the ClickHouse insert | Rows stay in the outbox; the next loop sends them. |
| Relay crashes after the insert, before deleting | The same rows are inserted again. See [duplicates](#duplicate-handling). |
| ClickHouse unavailable for hours | Rows accumulate in the outbox and drain when it returns. No data is dropped. |
| Webhook arrives before the sender commits its wamid | The row cannot resolve yet; the relay skips it and picks it up once the sender commits. |
| Event lost anyway (bug, ClickHouse disk loss) | Close-out writes every recipient's final PostgreSQL status before pruning, so final counts are still complete. |

**Unresolvable rows.** A webhook for a message OpenPing did not send (another tool on the same WABA), or a late webhook for a recipient already pruned, never resolves. The relay deletes unresolved rows older than 7 days and logs how many.

**Monitoring.** `/health/analytics` reports the outbox row count (capped at 100,001), seconds since the relay's last successful pass, the age of the oldest row waiting to be relayed, and the last error. Unresolved rows are not counted in that age, so they don't trigger alerts. It is kept off `/health`, which Caddy makes public, and always returns 200 so that a ClickHouse outage never gets the API restarted. Alert when `last_success_seconds` or `oldest_pending_seconds` exceeds 300. A ClickHouse outage then shows up as a growing outbox, not as silent loss.

## Duplicate handling

Duplicates come from Meta (the same webhook delivered twice) and from the relay (a batch re-inserted after a crash). Three layers handle them:

1. **Every report reduces per recipient,** through `recipient_state FINAL` or `argMax(status, status_rank) … GROUP BY recipient_id`. Extra copies of an event cannot change a recipient's maximum, so counts are correct even before ClickHouse merges anything. This is the rule that guarantees correctness: no report may count raw event rows.
2. **The sort key collapses identical events** during background merges (same recipient, status and timestamp), so duplicates do not accumulate on disk. Merges are not guaranteed to have run, which is why rule 1 exists.
3. **Backfill and close-out rows are idempotent.** Their `event_ts` is fixed (the recipient's `updated_at`, the broadcast's `completed_at`), so running either twice writes rows with the same key.

Not duplicates: two `FAILED` events with different timestamps or errors, and a `delivered` followed by `read`. Both are kept as separate observations.

For an exact count of events, as opposed to recipients, query with `FINAL`.

## Close-out and PostgreSQL pruning

[`closeout.py`](../../api/modules/analytics/closeout.py) runs at API startup and then hourly, under a PostgreSQL advisory lock so only one instance runs it. It closes out broadcasts that finished (`COMPLETED`, `FAILED` or `CANCELLED`) more than 30 days ago, were backfilled, and have a WABA:

1. **Drain:** skip the broadcast while any outbox row still refers to its recipients.
2. **Snapshot:** insert one `source='closeout'` row per recipient into ClickHouse, in batches of 50,000, with its final PostgreSQL status, name and error. `IN_FLIGHT` is written as `UNKNOWN`. This also covers recipients that never produced an event, such as those of a cancelled broadcast.
3. **Reconcile:** compare per-status recipient counts in `recipient_state` with PostgreSQL. On any difference, log a warning, keep the PostgreSQL rows, and retry next hour.
4. **Mark:** set `broadcasts.closed_out_at`, only if the broadcast is still finished and still unmarked. From here every read of it goes to ClickHouse.
5. **Prune:** delete recipient rows and their `delivery_receipts` in batches of 10,000. A recipient with an event still in the outbox is skipped until the relay has moved it, so a webhook arriving between marking and pruning still reaches the report.

**Dashboard counts** (`GET /broadcasts`, `GET /broadcasts/{id}`) come from `recipient_state` for every broadcast, closed out or not. They lag webhooks by about a second. If ClickHouse is down, open broadcasts fall back to counting their PostgreSQL rows. The sender writes an `UNKNOWN` event for unknown send outcomes, so those still show as `IN_FLIGHT`.

**Reads after close-out** ([`reports.py`](../../api/modules/analytics/reports.py)):
- `GET /broadcasts/{id}` takes its recipient page from `message_events`: one row per recipient with its name, phone, final status, latest wamid, and the error and time of the event that set that status.
- The CSV export reads the same.
- If ClickHouse is down, the list still loads with empty counts for archived rows; their detail page returns 503.
- Resume returns 409. `contact_id` is not kept and reads as `null`.

Reclaiming disk: PostgreSQL reuses the deleted space for new rows but does not return it to the operating system. Run `pg_repack` once after the first large prune if the disk must shrink.

## Known limits

- **Late reads after close-out are lost.** A recipient who reads a message more than 30 days after the broadcast finished gets no `READ` in the history. Raise the 30 days if that matters.
- **Superseded wamids.** When a recipient is resent after an uncertain outcome, webhooks for the old wamid no longer match the recipient row and expire as unresolved.
- **Single ClickHouse node.** No replication. Back up with `BACKUP TABLE … TO Disk(...)` on a schedule. A lost ClickHouse can be rebuilt only for broadcasts not yet closed out.
- **Report freshness.** Reports lag webhooks by the relay interval, about a second, longer during a ClickHouse outage.
- **Deletion requests** for one person's data need `ALTER TABLE … DELETE` in ClickHouse, a slow mutation. Acceptable at low frequency.

## Implementation steps

1. Compose: a ClickHouse service, pinned, loopback-only ports, persistent volume, health check.
2. ClickHouse table creation at API startup, next to the existing PostgreSQL table creation.
3. `analytics_outbox` table and outbox writes in `_persist_outcomes` and `_handle_status`.
4. Relay loop in the API lifespan, plus outbox depth in `/health/analytics`.
5. Campaign report endpoint reading ClickHouse: `GET /broadcasts/{id}/report`, with the same count keys as `GET /broadcasts/{id}`.
6. `recipient_state` summary table for the report, and the one-time backfill of broadcasts that predate the outbox.
7. Close-out and prune job.
8. Tests: duplicate webhooks, relay crash between insert and delete, ClickHouse down, early webhook, close-out reconciliation mismatch.
9. Live test on the test number.

## Sources

- [Meta status webhook reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/status)
- [ClickHouse ReplacingMergeTree guide](https://clickhouse.com/docs/guides/replacing-merge-tree)
- [Langfuse ClickHouse handbook](https://langfuse.com/handbook/product-engineering/infrastructure/clickhouse) and [move to immutable rows](https://langfuse.com/resources/engineering/clickhouse-at-agent-scale)
- [Kapso message status history](https://docs.kapso.ai/docs/platform/webhooks/message-events)
- [Debezium outbox pattern](https://debezium.io/documentation/reference/stable/transformations/outbox-event-router.html)
- Study guides: [database responsibilities](database-responsibilities.md), [analytics ingestion](analytics-ingestion.md), [ClickHouse for messaging](clickhouse-for-messaging.md), [retention](messaging-data-retention.md), [delivery reports](whatsapp-delivery-reports.md)
