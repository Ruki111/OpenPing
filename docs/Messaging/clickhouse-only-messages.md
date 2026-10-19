# Messages live only in ClickHouse

Status: **decided 19 October 2026, not built.** This replaces the PostgreSQL + ClickHouse split in the [ClickHouse decision record](clickhouse-decision.md): the outbox, relay, backfill, close-out and PostgreSQL delivery state all go. The [inbox design](inbox.md) is on hold and will be revised to store its messages in ClickHouse too.

## The decision

| Store | Holds |
| --- | --- |
| **PostgreSQL** | Users, contacts, templates, opt-outs, broadcasts (campaign rows), and the **send list**: who still has to be sent to in each broadcast |
| **ClickHouse** | Every message fact: what the sender did, every Meta status webhook, and later inbox messages and raw webhooks. The only source for counts, reports, recipient lists and exports. |

Message data is written once, straight to ClickHouse. There is no copy in PostgreSQL to keep in step with it, and no reconciliation between them.

Duplicate rows in ClickHouse are accepted. Every read takes the strongest status per message (the existing `max(state)` rule), so a row written twice counts once.

Why: two stores holding the same message data needed an outbox, a relay, a backfill, a close-out with reconciliation, and fallback reads. That machinery was more code and more failure modes than the problem warranted.

## Why the send list stays in PostgreSQL

The send list (`broadcast_recipients`) is not message history. It is a **work queue**: the sender takes recipients off it, and each one must be taken by exactly one worker, exactly once. ClickHouse is built for appending and counting, not for that.

| What sending needs | PostgreSQL | ClickHouse |
| --- | --- | --- |
| **Exclusive claim:** two workers on one broadcast must never take the same recipient. Today: `UPDATE … WHERE id IN (SELECT … WHERE status = 'PENDING' LIMIT 50 FOR UPDATE SKIP LOCKED)` (`sender.py`). | Row locks plus `SKIP LOCKED` do this in one statement. | No row locks and no `SELECT … FOR UPDATE`. Two workers reading "PENDING" at the same moment both send. |
| **Mark before send:** a recipient is committed as `IN_FLIGHT` *before* the HTTP call, so a crash can't lead to a resend. | One committed `UPDATE`, visible to every worker straight away. | Updates are background mutations or new rows that are merged later. There is no compare-and-set: "change it only if it is still PENDING" can't be expressed. |
| **Conditional state changes:** Pause and Cancel versus the worker's final write, Resume releasing only `PENDING` (or `IN_FLIGHT` with "include unknown"). | `UPDATE … WHERE status = …` decides the winner atomically. | No conditional writes; the last insert wins, which is not necessarily the right one. |
| **One transaction with the broadcast:** claiming the broadcast (lease, heartbeat, one sender per number), checking opt-outs and claiming recipients are consistent with each other. | Same database, same transaction. | Separate system; ClickHouse transactions are experimental and not for production. |
| **Uniqueness:** a number once per broadcast (`uq_broadcast_recipients_broadcast_phone`). | Unique index. | No unique constraints. |

What a mistake costs is very different in each store:
- **A duplicate row in ClickHouse** is merged away or ignored by `max(state)`. It costs nothing.
- **A duplicate entry in the send list** is a second message to a real person: a second charge from Meta, a customer annoyed by spam, and a risk to the number's quality rating.

So "duplicates are fine" holds for message history and does not hold for the send list.

The send list is also small and short-lived. It holds only what sending needs, and its rows are deleted 30 days after the broadcast finishes. Short-lived, transactional data like this is exactly what PostgreSQL is for.

## What changes

### The send list (PostgreSQL)

`broadcast_recipients` keeps only what sending needs:

| Column | Use |
| --- | --- |
| `id`, `broadcast_id`, `contact_id`, `name`, `phone` | Who to send to |
| `status` | `PENDING`, `IN_FLIGHT` (claimed, or outcome unknown), `SENT` (Meta accepted), `FAILED` (refused), `SKIPPED` (opted out). Set only by the sender and Resume, never by webhooks. |
| `message_id` | The wamid, kept for "include unknown" and for support |

What's removed from PostgreSQL:
- `DELIVERED` and `READ`: webhooks no longer touch PostgreSQL.
- The `delivery_receipts` table and the `delivery.py` reducer.
- `analytics_outbox`.
- `broadcasts.history_backfilled` and `broadcasts.closed_out_at`.
- The send list's `error` and `error_code` columns: the error is in ClickHouse.

Rows are deleted in batches 30 days after their broadcast is `COMPLETED`, `CANCELLED` or `FAILED`, with no check against ClickHouse first. Retry is refused after that, as it is today for closed-out broadcasts.

### ClickHouse tables

| Table | Written by | Key | Purpose |
| --- | --- | --- | --- |
| `message_events` (exists) | Sender | `owner_id, broadcast_id, recipient_id, status, event_ts` | One row per sender action: `CLAIMED`, `ACCEPTED` (with wamid), `FAILED` (with code), `UNKNOWN`, `SKIPPED` |
| `recipient_state` (exists, materialized view) | From `message_events` | `owner_id, broadcast_id, recipient_id` | Sender-side state per recipient, plus its wamid: a new column `message_id SimpleAggregateFunction(max, String)` |
| `message_statuses` (new) | Webhook | `message_id, status, event_ts` | One row per Meta status: wamid, WABA, status, Meta's timestamp, error, pricing |
| `message_state` (new, materialized view) | From `message_statuses` | `message_id` | Strongest Meta status per wamid |

The `state` numbers stay as they are: `PENDING` 0, `IN_FLIGHT` 1, `SKIPPED` 2, `SENT` 4, `FAILED` 8, `DELIVERED` 12, `READ` 16. `CLAIMED` and `UNKNOWN` both map to 1 (`IN_FLIGHT`), matching the send list.

**Why webhooks get their own table keyed by wamid.** A status webhook carries only the wamid. Today the relay looks the wamid up in PostgreSQL to find the broadcast. That lookup is what made the outbox necessary, because Meta's `sent` webhook can arrive before the sender has saved the wamid. Storing the webhook by wamid and joining when reading removes the lookup and the race: the row waits until the sender's row arrives, however late.

**Reading a recipient's status:**
1. Take each recipient's sender state and wamid from `recipient_state`.
2. Take the strongest Meta status for those wamids from `message_state`.
3. The recipient's status is the larger of the two.

The rules (`DELIVERED` beats `FAILED`, a late `sent` never undoes `READ`) are the same as today.

Rows already in `message_events` from webhooks (written by the relay with `broadcast_id` filled in) keep counting through `recipient_state`, so existing history needs no migration.

### Write paths

**Sender**, per chunk of 50:
1. Claim the recipients in PostgreSQL (`IN_FLIGHT`) and commit. *(Unchanged.)*
2. Insert a `CLAIMED` row per recipient into ClickHouse. If ClickHouse is down, release the chunk back to `PENDING` and put the broadcast back to `QUEUED` with a 1-minute backoff: nothing is sent while ClickHouse can't record it.
3. Send to Meta. *(Unchanged.)*
4. Insert the outcomes (`ACCEPTED`, `FAILED`, `UNKNOWN`, `SKIPPED`) into ClickHouse. Retry with backoff for up to 5 minutes, keeping the heartbeat going. Repeated inserts are harmless.
5. Write the outcomes to the send list in PostgreSQL and commit.

ClickHouse is written before PostgreSQL in steps 4–5 on purpose. Whatever crashes:
- **Step 4 can't reach ClickHouse even after 5 minutes:** step 5 still runs, so the send list never resends. The broadcast is set to `FAILED` with the error "ClickHouse unavailable; Resume when it is back". Those recipients read as `IN_FLIGHT` in reports, from their `CLAIMED` rows: an unknown outcome, which is true as far as the reports know.
- **Crash between steps 4 and 5:** ClickHouse has the outcome, and the send list still says `IN_FLIGHT`, so nobody is resent automatically. Reports show the real outcome.
- **Crash during step 3:** both stores say `IN_FLIGHT`, exactly as today.

**Webhook**, per POST:
1. Verify the signature. *(Unchanged.)*
2. Apply the PostgreSQL parts and commit: opt-out keywords and template status updates. Both are idempotent upserts. *(Unchanged.)*
3. Insert every status (and later every inbox message and the raw body) into ClickHouse.
4. If step 3 fails, return 503. Meta retries the same POST later, step 2 repeats harmlessly, and step 3 may store some rows twice, which is fine.

ClickHouse is now required to receive webhooks. While it is down, Meta keeps retrying (with backoff, for a period Meta controls), and nothing is lost unless the outage outlasts Meta's retries. Watch it the same way as the API.

### Read paths

Everything below reads ClickHouse only, with no PostgreSQL fallback:

- **Dashboard:** broadcast list counts, detail counts, `delivery_outcome`.
- **`GET /broadcasts/{id}/report`.**
- **Recipient list on the detail page, and the CSV export.**

The broadcast's own fields (name, template, status, schedule, total) still come from PostgreSQL. If ClickHouse is down:
- the list shows broadcasts without counts;
- detail, report and export return 503.

### What gets deleted

| Code | Why it existed |
| --- | --- |
| `analytics/relay.py`, `analytics_outbox` | Copying PostgreSQL events to ClickHouse |
| `analytics/backfill.py`, `history_backfilled` | Copying broadcasts from before the outbox |
| `analytics/closeout.py`, `closed_out_at` | Reconciling both stores before pruning, which is replaced by a plain 30-day prune |
| `broadcasts/delivery.py`, `delivery_receipts` | Applying webhook statuses to PostgreSQL rows |
| `_dashboard_counts` fallback, `skip_clickhouse()` in tests | Reading PostgreSQL when ClickHouse is down |
| `/health/analytics` relay fields | Replaced by a ClickHouse reachability check |
| Tests: `test_analytics_outbox`, `test_analytics_relay`, `test_analytics_backfill`, `test_analytics_closeout`, the receipt-race parts of `test_webhook_reliability` | Testing the removed paths |

The Resume-then-cancel close-out stall, an accepted known behavior in PR #9, disappears with close-out.

## Risks

- **Report speed.** Counts now join sender state with Meta state by wamid instead of reading one pre-reduced row per recipient. Before the read path is switched (step 3), benchmark at 60 lakh recipients, as was done for [the current report](clickhouse-decision.md#report-performance). Target: under 1 second for a merged broadcast.
  - If it misses, the webhook insert also writes a copy resolved through the send list's `message_id` index into `message_events`. Duplicates are fine.
  - A webhook that arrives before its wamid is saved is still covered by the join.
- **ClickHouse is on the critical path** for sending and for webhooks. It needs the same uptime and alerting as PostgreSQL. It is still one server with no replica, so back it up.
- **Errors per recipient** come only from ClickHouse. Rows past the 13-month TTL disappear from reports entirely; that was already the case for closed-out broadcasts.

## Build steps

Separate commits, each with its tests passing:

1. **ClickHouse schema:** `message_statuses`, `message_state`, `recipient_state.message_id`, and the `CLAIMED` status.
2. **Webhook writes ClickHouse directly**, returning 503 on failure. Stop writing PostgreSQL delivery state, and remove `delivery.py` and `delivery_receipts`.
3. **Read path:** counts, report, recipient list and export from the join. Benchmark at 60 lakh before switching. Remove the PostgreSQL fallback.
4. **Sender writes ClickHouse directly** (`CLAIMED`, then outcomes), with the ordering and failure rules above. Remove the outbox and relay.
5. **Remove backfill and close-out;** add the plain 30-day send-list prune. Drop the `history_backfilled`, `closed_out_at`, `analytics_outbox` and `delivery_receipts` schema.
6. **Docs:** rewrite `docs/clickhouse.md`, mark the superseded parts of `clickhouse-decision.md`, update `message-lifecycle-decision.md` (webhooks no longer move send-list rows), and revise `inbox.md` for ClickHouse storage.
7. **Live test** with the test number: send, delivered and read reach the dashboard; ClickHouse stopped mid-send pauses and recovers; ClickHouse stopped during webhooks returns 503 and Meta's retry lands.
