# Message lifecycle decisions

Status: **decided, 19 October 2026.** These rules describe what the code does, which is now the agreed behavior. The study notes behind them are [message-lifecycle.md](message-lifecycle.md), [send-attempts-and-retries.md](send-attempts-and-retries.md) and [messaging-idempotency.md](messaging-idempotency.md).

Code: [sender.py](../../api/modules/broadcasts/sender.py), [delivery.py](../../api/modules/broadcasts/delivery.py), [controller.py](../../api/modules/broadcasts/controller.py).

## Recipient states

One row per recipient in `broadcast_recipients`; ClickHouse keeps every event behind it (see [ClickHouse](../clickhouse.md)).

| State | Meaning | Set by |
| --- | --- | --- |
| `PENDING` | Not attempted yet, or safe to attempt again | Create; rate limit; shutdown before the request started; Resume |
| `IN_FLIGHT` | Claimed for sending, **or** sent with an unknown outcome | Sender claim; timeout/5xx; no wamid in Meta's reply; crash mid-request |
| `SENT` | Meta accepted it (a wamid exists) or reported `sent` | Sender; webhook |
| `DELIVERED` | Meta reported delivery | Webhook |
| `READ` | Meta reported read (or `played`) | Webhook |
| `FAILED` | Refused, either by us before sending or by Meta | Sender; webhook |
| `SKIPPED` | Opted out after the broadcast was created | Sender, per chunk |

Decided:

- **`IN_FLIGHT` stays one state.** "Being sent" lasts one chunk (50 recipients, seconds), so an `IN_FLIGHT` that lingers is an unknown outcome. ClickHouse already tells them apart: an unknown outcome is written as an `UNKNOWN` event and reported as `IN_FLIGHT`. A claim alone writes nothing, so it reports as `PENDING`.
- **Accepted and Meta's `sent` share `SENT`.** Both mean "Meta has it, not delivered yet". ClickHouse keeps both, as `ACCEPTED` (ours) and `SENT` (Meta's), each with its own time.

## Allowed transitions

```text
PENDING ──claim──▶ IN_FLIGHT ──wamid──▶ SENT ──▶ DELIVERED ──▶ READ
   ▲                 │  │                 │          ▲
   │ rate limit,     │  └──refused──▶ FAILED ────────┘ (stronger receipt)
   │ shutdown before │
   │ the request     └──outcome unknown: stays IN_FLIGHT
   │
   └── Resume "include unknown" (operator only): IN_FLIGHT ──▶ PENDING
PENDING ──opted out──▶ SKIPPED
```

After a wamid exists, only webhooks move the recipient, and only upwards in the order `SENT < FAILED < DELIVERED < READ` (`delivery.py`). The consequences:

- A late or repeated webhook never moves a recipient backwards.
- `DELIVERED` or `READ` replaces an earlier `FAILED`: the stronger evidence wins.
- A `FAILED` webhook after `DELIVERED` is ignored.
- Webhooks keep updating a recipient after the broadcast is `COMPLETED`, until close-out (30 days after it finished).

Never allowed:

- `FAILED` → `PENDING`. A refused message is not retried, not even by Resume.
- `SENT` or anything above → `PENDING`. Nobody is charged twice.
- `IN_FLIGHT` → `PENDING` automatically. Only an operator can do this, through Resume with "include unknown".

## Broadcast states

The broadcast state says how far the work got, never whether messages arrived. `delivery_outcome` and the per-status counts report delivery.

| From | To | When |
| --- | --- | --- |
| `QUEUED` | `SENDING` | A worker claims it (due, number free) |
| `SENDING` | `COMPLETED` | No `PENDING` recipients left |
| `SENDING` | `QUEUED` | Rate limited (retry in 2 minutes, number held) or API shutdown (retry now) |
| `SENDING` | `FAILED` | Template no longer approved, sending not configured, account or number changed, or the send loop crashed |
| `QUEUED`, `SENDING` | `PAUSED` | Operator; a sending broadcast stops after its current chunk |
| `QUEUED`, `SENDING`, `PAUSED` | `CANCELLED` | Operator; final |
| `QUEUED`, `PAUSED`, `FAILED`, `COMPLETED` | `QUEUED`, due now | Resume, if any recipient is `PENDING` (409 if cancelled, sending or closed out) |

A worker that dies holds its broadcast for at most 60 seconds (the lease); then another worker takes it over. The dead worker's claimed recipients stay `IN_FLIGHT` and are not resent.

## Error categories

Decided per Meta error, in `_send_one`:

| Category | Rule | Recipient becomes | Retried |
| --- | --- | --- | --- |
| Not sendable | Payload can't be built (empty variable, unreadable template) | `FAILED` | Never |
| Temporary | HTTP 429, or code 4, 80007, 130429, 131056, 133016 (rate and throughput limits, temporary restriction) | `PENDING` | Automatically, whole broadcast after 2 minutes |
| Unknown outcome | HTTP 408, 500, 502, 503, 504, an error with no code, or success without a wamid | `IN_FLIGHT` | Only by an operator (Resume, include unknown) |
| Permanent | Any other Meta error (invalid number, policy, template paused, 24-hour rule…) | `FAILED`, with Meta's code and message | Never |
| Later failure | `failed` webhook after acceptance | `FAILED`, unless already delivered or read | Never |

The rule behind the table: **retry only what Meta definitely did not accept.** A timeout may have been accepted, and resending it is a second charge and a second message to the person, so it waits for a human.

## Retry rules

- A rate-limited broadcast goes back to `QUEUED` for 2 minutes, keeping its number so nothing queued behind it starts first. There is no cap; it retries until the limit lifts or someone pauses it. Known limit: against Meta's 24-hour cap this means a few refused calls every 2 minutes for hours. Make the backoff exponential if that becomes a problem.
- Resume sends `PENDING` recipients only. "Include unknown" also releases `IN_FLIGHT` recipients and is the only way an unknown outcome is ever resent. It can duplicate, so it is never the default.
- Every attempt's outcome is kept in ClickHouse (`ACCEPTED`, `FAILED` with code, or `UNKNOWN`), so a recipient's attempt history survives the next attempt overwriting its row.

## Duplicate sends

| Risk | Guard |
| --- | --- |
| Double-click or retried "create" request | The page sends an `Idempotency-Key` header, one per visit. The same key from the same user returns the broadcast already created (`uq_broadcasts_owner_request_key`), including when the two requests run at the same time. |
| Same number twice in one broadcast | Numbers are deduplicated at create, and the database refuses a duplicate (`uq_broadcast_recipients_broadcast_phone`). |
| Two workers on one broadcast | Atomic claim plus a heartbeat lease. |
| Crash or restart mid-send | Recipients are marked `IN_FLIGHT` and committed before the request; they are never automatically resent. |
| Two broadcasts on one number at once | One `SENDING` broadcast per `phone_number_id` (RabbitMQ single active consumer, and checked in the claim). |
| Repeated webhooks | See [webhook reliability](webhook-reliability.md). |

Not guarded: a reused `Idempotency-Key` with a different body returns the first broadcast. That only happens if a create succeeded but its response was lost, and you then edit the form and send again from the same page: you get the first broadcast back. A refused create (4xx) stores nothing, so editing and resending after one is fine. Meta has no idempotency key for sends, so a request lost after Meta accepted it cannot be deduplicated. That is why it stays `IN_FLIGHT`.
