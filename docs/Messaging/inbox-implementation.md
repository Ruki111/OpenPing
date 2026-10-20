# Shared inbox implementation and rollout

The complete current implementation inventory, database schema, storage/data-flow diagrams and completion checklist are in [How the shared WhatsApp inbox works](../inbox.md), at the documentation root. This page retains the shorter rollout and verification instructions.

Implemented 20 October 2026. The product requirements remain in [inbox.md](inbox.md).
The implementation adds `/dashboard/inbox` and `/dashboard/inbox/events`; existing
broadcast APIs and ClickHouse broadcast history keep their public vocabulary.

## Running it

Normal API startup creates the additive PostgreSQL/ClickHouse schema and starts
broadcast, webhook-ingress, inbox-job and retention workers. RabbitMQ must be
available to acknowledge a webhook. A verified delivery receives HTTP 200 only
following a positive persistent quorum publication confirmation. Archive/history
outages then buffer accepted work rather than asking Meta to redeliver it.

Use these environment switches in order:

1. Leave `INBOX_REPLIES_ENABLED=false`, `INBOX_MEDIA_ENABLED=false` and
   `INBOX_REACTIONS_ENABLED=false` for receiving/viewing rollout.
2. Enable replies after reviewing the isolated sender tests and a separately
   authorized exchange on the intended account/version.
3. Enable media after confirming the shared private volume and supported codecs.
   `ffprobe` is installed by the API image; development hosts need it for audio,
   video and static WebP validation. Static stickers require 512×512 WebP and
   at most 100 KiB; animated stickers remain unsupported.
4. Keep reactions disabled until their contract has been verified for the pinned
   Graph version/account. The implementation keeps `v21.0`; no version upgrade,
   provider subscription change or live message was performed.

Database connections use `connected_by` as automatic-contact provenance.
Environment-only credentials have no actor: set `INBOX_CONTACT_ACTOR_ID` to an
existing user ID to enable automatic creation. Without one, existing contacts
still link and messages remain available with a nullable contact reference.
Opaque identities are received intact. Outbound opaque addressing and automatic
phone/opaque alias reconciliation await verified version-specific fixtures.

The development and webhook deployment compose files mount `inbox_media` at
`/private-media`. Every process on this host must share that volume. Download
URLs require the session cookie and enforce the current business scope. Move
storage behind an object-storage adapter before using separate hosts.
The existing public webhook-only deployment does not expose the dashboard APIs;
keep its proxy policy and use the authenticated application origin for inbox UI.

## Durability and recovery

Message bodies, dispatch snapshots, receipt bytes and event payloads live in
ClickHouse. PostgreSQL stores identity aliases, scoped provider IDs, display
sequence/read watermark, revisions, intent hashes, attempts and durable jobs.
It does not hold a transcript. New ClickHouse tables are separate from broadcast
`message_events`. A bounded background pass backfills retained provider routes
using each owning broadcast's WABA; new sends/callbacks index them immediately.
Broadcast quotes show exact text only when retained as a chat snapshot; legacy
broadcasts show permitted campaign context and an unavailable-text placeholder.

Each webhook element commits its own progress. Malformed/unsupported envelopes
remain inspectable in quarantine while valid neighbors complete. Replay is
protected by `MANAGE_WHATSAPP`, audited with the replaying actor, and only
reprocesses inbound work. An unresolved callback retains its raw reference and
can reconcile when its scoped provider ID becomes known.

Content is written before a message projects. The pending-to-projected transition
under the conversation lock assigns its sequence and increments unread once.
Shared reads submit only the rendered sequence; later projections stay unread.
Local reads succeed independently of best-effort WhatsApp read acknowledgments.
Changes refresh old messages as receipts, reactions and media complete.

An outbound key is unique per actor, with a canonical conversation/body hash.
Interrupted staging can be resumed with that key; a repair job can queue a
confirmed content snapshot. A committed attempt precedes any provider request.
Recovery of an interrupted/ambiguous attempt becomes UNKNOWN, with no automatic
resend. Only explicit eligible throttle rejections retry (maximum five attempts).
An operator resend uses a new key/message and explicit duplicate-risk confirmation.

A PostgreSQL advisory turn excludes concurrent chat/broadcast/test dispatch for a
number. All three reserve slots in the same durable rate budget. Broadcast jobs
yield between bounded slices and service up to four due interactive intents before
the next slice. Conversation FIFO, broadcast progress CAS, lease generations,
shutdown recovery and rate-limit holds remain enforced. Templates outside the
service window join the conservative daily audience estimator; service replies
are excluded from that business-initiated audience check.

## Retention

Content/events use 13 calendar-month ClickHouse TTLs. Media and operational
message tombstones are expired in bounded maintenance batches. Scoped routes
expire after 13 months. Minimal consumed send keys and message tombstones remain
so old replay cannot become a new message/send.

Raw archives have no receive-time TTL. Only COMPLETE receipts older than seven
days, without unresolved references, are deleted. Pending, retrying and
quarantined receipts remain. Expired receipts return 410; late broker deliveries
cannot recreate their archives. Completed jobs/change entries have a seven-day
cleanup horizon. File cleanup includes expired assets and interrupted orphan
uploads. TTL deletion is asynchronous and is not an immediate-erasure guarantee.

## Verification

All provider calls in the checks below were mocked or blocked. Tests use isolated
PostgreSQL databases, separate ClickHouse databases and test RabbitMQ queues.

```bash
DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests_inbox \
  api/.venv/bin/python api/test_inbox.py
DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests_inbox_load \
  api/.venv/bin/python api/benchmark_inbox.py --contacts 1000
```

Create those isolated databases first. The inbox/load tests deliberately reset
only the specifically named test database. Do not point them at operational data.
The load harness seeds audiences in bounded batches and accepts `--contacts` for
larger runs. Retain its JSON report with the tested machine/service configuration.

The [inbox checks](verification/inbox-checks-2026-10-20.json) cover 52 assertions:
signature/confirm boundaries, archive failure and broker restart, duplicates,
partial batches, phone-less identities, timestamp/window validation, concurrent
keys/attempts, early and callback-less READ, UNKNOWN recovery, media streaming,
checksum failure/retry, reaction revisions, consent ordering, shared read races,
connection isolation, replay, private broadcast context, stale sender fencing and retention tombstones.

The [1,000-recipient smoke run](verification/inbox-smoke-2026-10-20.json) used a
10 ms mocked provider response and eight interleaved chat replies. It recorded
1,000 distinct automatic campaign calls, zero duplicates, 1.32 s interactive
p95, 54.48 ms list/thread p95, 17.94 ms broker-confirm p95 and 123.54 MiB peak
Python-process RSS. The sampled webhook backlog drained from 20 to zero and no
send jobs remained. These figures exclude browser polling, provider variability
and database/broker process memory. They are not production capacity certification.

The 10-million-message, 100,000-conversation, six-million-contact, 300/3,300-event/s
and 50/500-agent gates in the specification remain unmeasured. Run those on the
intended hardware before advertising that capacity. A live text/media/reply/read
exchange still requires separate authorization; none was sent during this work.

Regression checks also passed for contacts, template mapping/API, broadcasts,
payloads, media, pacing, duplicate creates, webhook logging/reliability, connection
configuration and ClickHouse schema preservation. The real RabbitMQ consumer
suite passed process-kill recovery, same-number exclusion, independent numbers,
rate-limit holds, graceful hand-back and duplicate-job protection. Frontend
production build, TypeScript and inbox ESLint checks passed; both compose files
validated without starting/deploying services.
