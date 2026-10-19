# Messages live only in ClickHouse

Status: **decided 19 October 2026; built on branch `clickhouse-only` (`f2ae7d9`).** This replaces the PostgreSQL + ClickHouse split in the [ClickHouse decision record](clickhouse-decision.md): the outbox, relay, backfill, close-out and PostgreSQL delivery state all go. The [inbox design](inbox.md) is on hold and will be revised to store its messages in ClickHouse too.

> **Proposed next (20 October 2026):** the send list below (`broadcast_recipients`) is to be removed as well. Broadcasts send to an upload's contacts in queued batches. See [Upload-based sending](upload-based-sending.md).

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
- `analytics_outbox`, and `broadcasts.history_backfilled`.

The send list keeps `error` and `error_code`: they are the sender's own outcome, shown for an open broadcast without a ClickHouse lookup per field.

Rows are deleted in batches 30 days after their broadcast is `COMPLETED`, `CANCELLED` or `FAILED`, with no check against ClickHouse first. `broadcasts.closed_out_at` marks that this happened: reads then rebuild recipients from ClickHouse alone, and Resume is refused.

### ClickHouse tables

| Table | Written by | Key | Purpose |
| --- | --- | --- | --- |
| `message_statuses` (new) | Webhook | `message_id, status, event_ts` | Every Meta status as received: wamid, WABA, status, Meta's timestamp, error, pricing |
| `message_events` (exists) | Sender and webhook | `owner_id, broadcast_id, recipient_id, status, event_ts` | Every event against its recipient: the sender's `ACCEPTED`, `FAILED`, `UNKNOWN`, `SKIPPED`, and Meta's statuses once attached |
| `recipient_state` (exists, materialized view) | From `message_events` | `owner_id, broadcast_id, recipient_id` | Strongest event per recipient: what counts read |

The `state` numbers are unchanged: `PENDING` 0, `IN_FLIGHT` 1, `SKIPPED` 2, `SENT` 4, `FAILED` 8, `DELIVERED` 12, `READ` 16. So are the rules: `DELIVERED` beats `FAILED`, and a late `sent` never undoes `READ`.

Retention (13 months) follows when we received a row, not Meta's timestamp, so a status with a bad or ancient timestamp isn't expired the moment it is inserted.

**Attaching a status to its recipient.** A status webhook carries only the wamid. It is stored in `message_statuses` as received, then looked up in the send list (`broadcast_recipients.message_id`, indexed, same WABA only) and written to `message_events` against that recipient. This is a read of PostgreSQL, not a second copy of the data.

Meta's `sent` webhook often arrives before the sender has saved the wamid, so both sides attach, each after its own write:
- **The webhook:** stores the status, then looks up the send list.
- **The sender:** saves the chunk's wamids, then looks up `message_statuses` for them.

Whichever runs second finds the other's row. If both find it, the duplicate collapses (same sort key). Code: `analytics/history.py`.

**Why not join at read time instead?** That was the first design: keep Meta's statuses by wamid and join them to recipients in every count. At 60 lakh recipients that took **5 s** (1.5 s at best with filtering). Attaching at write time keeps counts a single-table read of one row per recipient:

| 60 lakh recipients, all accepted, then sent, delivered, 60% read | Counts |
| --- | --- |
| Join at read time (`recipient_state` × per-wamid Meta state) | 4.95–6.46 s |
| Attached at write time, before ClickHouse merges | 0.32–0.53 s |
| Attached at write time, merged | 0.03–0.04 s |

Rows already in `message_events` from webhooks (written by the old relay) keep counting through `recipient_state`, so existing history needs no migration.

### Write paths

**Sender**, per run and per chunk of 50:
1. At the start of a run, check that ClickHouse answers (and create its tables if the API started while it was down). If it doesn't, put the broadcast back to `QUEUED` with a 1-minute backoff, keeping its number: nothing is sent that can't be recorded.
2. Claim the chunk in PostgreSQL (`IN_FLIGHT`) and commit. *(Unchanged.)*
3. Send to Meta. *(Unchanged.)*
4. Insert the outcomes (`ACCEPTED`, `FAILED`, `UNKNOWN`, `SKIPPED`) into `message_events`. Retry with backoff for up to 5 minutes, with the heartbeat still running. Repeated inserts are harmless.
5. Write the outcomes to the send list in PostgreSQL and commit.
6. Attach any Meta statuses that arrived before step 5 (see above). This is best effort: if it fails, the report shows those recipients as `SENT` until a newer status arrives.

ClickHouse is written before PostgreSQL in steps 4–5 on purpose. Whatever crashes:
- **Step 4 can't reach ClickHouse even after 5 minutes:** step 5 still runs, so the send list never resends. The broadcast is set to `FAILED` with "ClickHouse is unavailable … Press Resume once it is back."
- **Crash between steps 4 and 5:** ClickHouse has the outcome, and the send list still says `IN_FLIGHT`, so nobody is resent automatically.
- **Crash during step 3, or a step-4 failure:** the send list says `IN_FLIGHT` and nobody is resent. ClickHouse has no event for those recipients, so counts show them as `PENDING`. The recipient list shows `IN_FLIGHT`, because it starts from the send list.

There is no "claimed" event before sending. A recipient's ClickHouse status can only go up, so a claimed recipient released back to `PENDING` (on a rate limit or a shutdown) would read as an unknown outcome forever. The crash gap above (at most one chunk of 50, shown as pending instead of unknown) is the smaller error.

**Webhook**, per POST:
1. Verify the signature. *(Unchanged.)*
2. Apply the PostgreSQL parts and commit: opt-out keywords and template status updates. Both are idempotent upserts. *(Unchanged.)*
3. Insert every status into `message_statuses`, then attach the ones whose recipient is known into `message_events`.
4. If step 3 fails, return 503. Meta retries the same POST later, step 2 repeats harmlessly, and step 3 may store some rows twice, which is fine.

ClickHouse is now required to receive webhooks. While it is down, Meta keeps retrying (with backoff, for a period Meta controls), and nothing is lost unless the outage outlasts Meta's retries. Alert on `GET /health/analytics` returning `"clickhouse": "unreachable"`.

### Read paths

Counts read ClickHouse only, with no PostgreSQL fallback:

- **Counts:** broadcast list, detail, `delivery_outcome`, and `GET /broadcasts/{id}/report`. They come from `recipient_state`, plus `PENDING` for recipients with no event yet.
- **Recipient list and CSV export of an open broadcast:** a page of the send list, with each recipient's ClickHouse status applied where it is stronger.
- **Recipient list and CSV export of a pruned broadcast:** rebuilt from `message_events`. A broadcast cancelled before sending has no events, so after the prune its counts stay (`PENDING`) but its list of never-messaged recipients is empty.

The broadcast's own fields (name, template, status, schedule, total) still come from PostgreSQL. If ClickHouse is down:
- the list shows broadcasts without counts;
- detail, report and export return 503.

### What was deleted

| Code | Why it existed |
| --- | --- |
| `analytics/relay.py`, `analytics_outbox` | Copying PostgreSQL events to ClickHouse |
| `analytics/backfill.py`, `history_backfilled` | Copying broadcasts from before the outbox |
| Close-out's snapshot and reconciliation (`analytics/closeout.py` is now only the 30-day prune) | Checking both stores agreed before pruning |
| `broadcasts/delivery.py`, `delivery_receipts` | Applying webhook statuses to PostgreSQL rows |
| `_dashboard_counts` fallback, `skip_clickhouse()` in tests | Reading PostgreSQL when ClickHouse is down |
| `/health/analytics` relay fields | Replaced by a ClickHouse reachability check |
| Tests: `test_analytics_outbox`, `test_analytics_relay`, `test_analytics_backfill` | Testing the removed paths |

The Resume-then-cancel close-out stall, an accepted known behavior in PR #9, is gone along with the reconciliation.

## Risks

- **ClickHouse is on the critical path** for sending and for webhooks. It needs the same uptime and alerting as PostgreSQL. It is still one server with no replica, so back it up.
- **Late statuses after the prune** (more than 30 days after a broadcast finished) can't be attached, because the send list is gone. They stay in `message_statuses` but don't change the report, as before.
- **Errors per recipient** come only from ClickHouse. Rows past the 13-month TTL disappear from reports entirely; that was already the case for closed-out broadcasts.

## Build steps

1. **ClickHouse schema** (`2cc02b6`): `message_statuses`. Its read-time-join companions (`message_state`, `recipient_state.message_id`, `CLAIMED`) were removed again in step 2, after the benchmark above.
2. **Steps 2–5 of the original plan, as one change.** They couldn't be separated with tests passing: once webhooks stop writing PostgreSQL, every PostgreSQL read of delivery is wrong, and the outbox tests test what step 4 deletes. It covers:
   - webhooks write ClickHouse and attach statuses, returning 503 on failure;
   - the sender writes ClickHouse directly;
   - reads come from ClickHouse;
   - the outbox, relay, backfill, `delivery.py` and `delivery_receipts` are removed;
   - close-out becomes a plain prune;
   - the test suites run against their own ClickHouse databases.
3. **Docs:** rewrite `docs/clickhouse.md`, mark the superseded parts of `clickhouse-decision.md`, update `message-lifecycle-decision.md` (webhooks no longer move send-list rows), and revise `inbox.md` for ClickHouse storage.
4. **Live test** with the test number:
   - send, delivered and read reach the dashboard;
   - ClickHouse stopped before a send makes it wait and recover;
   - ClickHouse stopped during webhooks returns 503, and Meta's retry lands.
