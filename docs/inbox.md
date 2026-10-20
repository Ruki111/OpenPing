# How the shared WhatsApp inbox works

Status: **implementation inventory and remaining work**, checked against the repository on **20 October 2026**. This is the detailed inbox companion to [How broadcasts work](broadcast.md).

The inbox is implemented, but implementation, rollout and live-provider verification are different things. Receiving/viewing is available when the application and workers run. Reply and media switches default to off. Outgoing reactions require separate version/account verification. The retained automated results use mocked or blocked Meta calls. A first live exchange on Meta's test number (inbound text/image, image download, quoted text reply, delivery and read acknowledgement) is recorded in [22.4](#224-live-account-exchange-20-october-2026); it does not certify templates, outgoing media, reactions or production capacity.

This document describes **what the code currently does**, including its limits. The [earlier product specification](Messaging/inbox.md) describes the intended complete product; statements in that specification must not be mistaken for implemented behavior. The shorter [implementation and rollout note](Messaging/inbox-implementation.md) and [verification artifacts](Messaging/verification/inbox-validation-2026-10-20.json) provide supporting detail.

## Contents

1. [What is implemented today](#1-what-is-implemented-today)
2. [The whole system](#2-the-whole-system)
3. [What is stored where](#3-what-is-stored-where)
4. [PostgreSQL: every inbox table](#4-postgresql-every-inbox-table)
5. [ClickHouse: content, events, raw history and usage](#5-clickhouse-content-events-raw-history-and-usage)
6. [Private files and volumes](#6-private-files-and-volumes)
7. [Conversations, contacts and identities](#7-conversations-contacts-and-identities)
8. [Webhook verification and durable acceptance](#8-webhook-verification-and-durable-acceptance)
9. [Processing an incoming delivery](#9-processing-an-incoming-delivery)
10. [Message order, shared unread and revisions](#10-message-order-shared-unread-and-revisions)
11. [Creating an outgoing reply](#11-creating-an-outgoing-reply)
12. [Dispatch, attempts, statuses and retries](#12-dispatch-attempts-statuses-and-retries)
13. [Sharing the sender with broadcasts and tests](#13-sharing-the-sender-with-broadcasts-and-tests)
14. [Attachments from receipt to download](#14-attachments-from-receipt-to-download)
15. [Quoted replies, broadcast context and reactions](#15-quoted-replies-broadcast-context-and-reactions)
16. [The API](#16-the-api)
17. [The frontend](#17-the-frontend)
18. [Workers, claims and recovery](#18-workers-claims-and-recovery)
19. [Retention and deletion](#19-retention-and-deletion)
20. [Permissions and failure behavior](#20-permissions-and-failure-behavior)
21. [Configuration, startup and operations](#21-configuration-startup-and-operations)
22. [What has actually been tested](#22-what-has-actually-been-tested)
23. [Where the code is](#23-where-the-code-is)
24. [What remains to complete the inbox](#24-what-remains-to-complete-the-inbox)
25. [Status summary: not complete yet](#25-status-summary-not-complete-yet)

## 1. What is implemented today

All logged-in users share the active business number's conversations and its local unread state. This is not an owner-specific inbox. Broadcast records retain their existing per-user access rules.

| Area | Current implementation | Boundary or unfinished part |
| --- | --- | --- |
| Receive text | Verify and durably queue deliveries, archive bytes, store content and project one message | Requires a configured webhook/app secret and working consumers |
| Shared conversations | One conversation for a scoped identity alias; link a shared contact when possible | Phone and opaque aliases are not automatically reconciled into one identity |
| Phone-less senders | Keep their opaque sender string and message with no invented contact number | Outbound opaque addressing is rejected |
| Other inbound content | Media metadata, buttons, interactive responses, location, contact-card/order/system summaries and unknown-type placeholders | Many structured types have a summary rather than a full interactive renderer |
| Shared unread | Transactional display sequence, shared read watermark and unread counter | There is no per-agent unread state or assignment workflow |
| Text/template replies | Required idempotency key, staged content, durable intent and committed attempt | `INBOX_REPLIES_ENABLED=false` by default; live validation remains required |
| Reply permission | Active sender, suppression, local 24-hour window and template checks | This is an application gate, not a complete consent/pricing/capability engine |
| Delivery | Separate accepted/sent/delivered/read/failed/unknown states; early callback correlation | Not every possible provider status has a dedicated UI state |
| Scheduling | Shared PostgreSQL sender turn and rate budget; bounded broadcast turns | Tests use the same budget but are still synchronous, rather than durable inbox intents |
| Attachments | Private upload/download, streamed incoming transfer, checksums/type/codec checks, retry and failure display | Media is off by default; local-volume storage supports one shared host |
| Reactions | Incoming target-bubble updates; gated outgoing payload and a thumbs-up UI action | Version rules, target eligibility and a full reaction model need completion |
| Quoted replies | Validate a local target, send its wamid, resolve incoming context | Legacy broadcast text was not snapshotted and cannot be reconstructed exactly |
| Recovery | Per-element progress, quarantine, authorized raw inspection and processing replay | No general job/attempt administration dashboard or complete replay audit history |
| Refresh | Authenticated WebSocket invalidations plus durable revision catch-up | HTTP fallback and a 60-second reconciliation sweep remain; large-scale browser coverage is still needed |
| Retention | 13-month content/media policy; processed raw cleanup after seven days | Full erasure, backups and several lifecycle races still need work |

An incoming delivery report alone does **not** create a customer conversation. A thread appears when an inbound message is projected or an agent explicitly starts a conversation with a shared contact. A broadcast does not copy every recipient into chat history.

## 2. The whole system

### 2.1 Components and storage

```mermaid
flowchart TD
    Meta["Meta / WhatsApp Cloud API"]
    Ingress["Public webhook endpoint<br/>size limit + HMAC + trusted business scope"]
    Rabbit["RabbitMQ webhook.ingress.v1<br/>persistent quorum publication + confirm"]
    Receiver["Webhook workers<br/>archive then process individual elements"]
    PG[("PostgreSQL<br/>identities, keys, sequences, unread,<br/>intents, attempts, jobs, routes and metadata")]
    CH[("ClickHouse<br/>message content, event payloads,<br/>raw delivery bytes and template usage")]
    Jobs["PostgreSQL job pollers<br/>send / stage / read / media / replay / correlate"]
    Sender["Per-number sender turn<br/>shared rate budget"]
    Broadcast["RabbitMQ send.NUMBER<br/>broadcast slices"]
    Files[("Private shared volume<br/>attachment bytes")]
    API["Authenticated inbox API<br/>joins operational keys with history"]
    UI["Shared inbox UI<br/>list + thread + composer + recovery"]

    Meta -->|signed POST| Ingress
    Ingress -->|raw envelope, mandatory publish| Rabbit
    Rabbit -->|bounded prefetch| Receiver
    Receiver -->|original bytes, content, events| CH
    Receiver -->|transactional projection and job references| PG
    PG --> Jobs
    Jobs -->|chat dispatch| Sender
    Broadcast -->|bounded turn| Sender
    Sender -->|committed attempt before message POST| Meta
    Sender --> CH
    Sender --> PG
    Jobs -->|media transfer| Files
    Jobs -->|read acknowledgement| Meta
    Jobs -->|replay reads raw archive| CH
    UI --> API
    API <--> PG
    API <--> CH
    API -->|authenticated file response| Files
```

Two different work mechanisms are in use:

- **RabbitMQ** carries accepted raw webhook envelopes and existing broadcast/import jobs.
- **`inbox_jobs` in PostgreSQL** is the durable inbox scheduler. Chat sends, attachment downloads, read acknowledgements, replay, staging repair and unmatched-status correlation are polled from this table. There is no dedicated RabbitMQ chat-send queue in the current implementation.

The workers run as asynchronous tasks inside each API process. They are not separate services in Compose. PostgreSQL claims, generations and sender locks coordinate competing API processes; each process still has its own worker/transfer limits.

### 2.2 The main durability boundaries

```mermaid
flowchart LR
    A["Meta POST"] --> B["Broker confirms raw envelope"]
    B --> C["Return HTTP 200 to Meta"]
    B --> D["Archive confirmed in ClickHouse"]
    D --> E["Content confirmed in ClickHouse"]
    E --> F["PostgreSQL projection commits<br/>bubble visible + unread increment"]
    F --> G["Worker acknowledges RabbitMQ"]
```

HTTP acceptance means the broker confirmed the delivery. It does not mean the content is already visible. Browser visibility follows worker processing, WebSocket notification, and revision hydration.

There is no atomic transaction across PostgreSQL, ClickHouse, RabbitMQ, the filesystem and Meta. Stable logical IDs, conditional projection, committed attempts and retryable references bridge those boundaries. The system aims to prevent duplicate automatic sends; it cannot promise an exactly-once transaction with Meta.

## 3. What is stored where

| Data | Authoritative location | How it is referenced |
| --- | --- | --- |
| Customer phone/profile and conversation association | PostgreSQL | Conversation UUID and scoped identity alias |
| Contact name/phone/provenance | Existing PostgreSQL `contacts` | Nullable `inbox_conversations.contact_id` |
| Exact inbound message element | ClickHouse `inbox_content.payload.raw` | Scope + conversation UUID + internal message UUID |
| Inbound display summary | ClickHouse `inbox_content.payload.text` | Same content key |
| Outgoing text/template variables and prepared dispatch snapshot | ClickHouse `inbox_content.payload` | Internal message UUID; not copied into a PostgreSQL transcript |
| Original webhook body, including unsupported/malformed data | ClickHouse `webhook_archive.body`, Base64 encoded | Receipt UUID; digest/context/progress live in PostgreSQL |
| Inbox status, reaction, outcome and local-error payloads | ClickHouse `inbox_events.payload` | Message/attempt/event IDs |
| Current send coordination state | PostgreSQL send intent and attempt rows | Intent UUID, message UUID and attempt UUID |
| Wamid lookup and broadcast reply routing | PostgreSQL message keys/provider routes | Unique WABA + business phone-number ID + wamid |
| Display order, unread, read watermark and revision | PostgreSQL | Per conversation |
| Durable inbox work and leases | PostgreSQL `inbox_jobs` | Kind + reference, due time and generation |
| Incoming/outgoing attachment bytes | Private filesystem volume | Stable asset UUID used as object key |
| Asset MIME, hash, size, state and source media ID | PostgreSQL `inbox_media_assets` | Asset UUID; content payload also references it |
| Sender slot reservations and throttle deadline | PostgreSQL `inbox_sender_budgets` | Business `phone_number_id` |
| Outside-window accepted inbox-template audience usage | ClickHouse `inbox_template_usage` | Internal message UUID and contact/destination identity |
| Broadcast delivery history | Existing ClickHouse `message_events` | Broadcast/contact/provider IDs; existing APIs retain their vocabulary |
| Live browser draft and retry body/key | React component memory | Per conversation; currently lost on page reload |
| WhatsApp credentials | Existing connection configuration | Database connection row or environment; not put in inbox job envelopes |

PostgreSQL contains small operational records, not message text or binary attachments. It does contain identity/profile information, file metadata and bounded processing reasons; “no transcript” does not mean “no personal data.”

A list preview is fetched from ClickHouse in a bounded batch and truncated to 200 characters. There is no PostgreSQL text-preview column. Search currently matches conversation profile name, phone and linked contact name; it is not message-body search.

## 4. PostgreSQL: every inbox table

Source: [inbox/model.py](../api/modules/inbox/model.py). There are **13 `inbox_*` tables plus `webhook_receipts`**, alongside the existing contact, connection, template, broadcast, user and role tables.

UUID-like identifiers are stored as strings by the current models. Some IDs are random UUID4 values; others use deterministic UUID5 generation. Not every logical reference below is a database foreign key.

### 4.1 Relationships

```mermaid
erDiagram
    CONTACTS o|--o{ INBOX_CONVERSATIONS : "optional contact"
    INBOX_CONVERSATIONS ||--o{ INBOX_IDENTITY_ALIASES : "identity aliases"
    INBOX_CONVERSATIONS ||--o{ INBOX_MESSAGE_KEYS : "ordered messages"
    INBOX_CONVERSATIONS ||--o{ INBOX_CHANGES : "revision feed"
    INBOX_MESSAGE_KEYS ||--o| INBOX_SEND_INTENTS : "outgoing intent"
    INBOX_SEND_INTENTS ||--o{ INBOX_SEND_ATTEMPTS : "provider attempts"
    INBOX_MESSAGE_KEYS o|--o{ INBOX_MEDIA_ASSETS : "optional owning message"
    INBOX_MESSAGE_KEYS o|--o{ INBOX_PROVIDER_ROUTES : "logical provider lookup"
    INBOX_SEND_ATTEMPTS o|--o{ INBOX_PROVIDER_ROUTES : "logical attempt lookup"
    BROADCASTS o|--o{ INBOX_PROVIDER_ROUTES : "logical campaign lookup"
    WEBHOOK_RECEIPTS ||--o{ INBOX_PENDING_STATUSES : "retained raw reference"
    INBOX_JOBS }o--o| WEBHOOK_RECEIPTS : "polymorphic replay reference"
    INBOX_JOBS }o--o| INBOX_SEND_INTENTS : "polymorphic stage or send reference"
    INBOX_JOBS }o--o| INBOX_MEDIA_ASSETS : "polymorphic download reference"
```

This is a logical relationship diagram. Actual foreign keys are declared for conversation/contact, alias/conversation, key/conversation, change/conversation, intent/message, intent/user, attempt/intent and pending-status/receipt. Job references, asset/message links, provider routes and several snapshot references are application-managed strings/IDs.

### 4.2 `inbox_conversations`

One row per current scoped customer thread. There is no message body here.

| Columns | Meaning |
| --- | --- |
| `id` | Internal conversation UUID; creation uses a deterministic business-scope/alias key |
| `connection_id` | Connection-row ID at creation, if available; an informational snapshot, not the uniqueness key |
| `waba_id`, `phone_number_id` | Business scope used to filter access |
| `contact_id` | Nullable shared contact FK; contact deletion sets this reference to null |
| `phone` | Verified-as-phone sender string with optional leading `+` removed; null for opaque identities |
| `profile_name` | Initial profile/name used for conversation display; limited to 256 characters |
| `last_message_id`, `last_activity_at` | Latest locally projected message reference and local activity time |
| `last_inbound_at` | Greatest eligible valid inbound provider time used for the reply window |
| `next_seq` | Highest assigned local display sequence |
| `read_seq` | Shared read watermark |
| `unread_count` | Count maintained by inbound projection and mark-read transactions |
| `revision` | Monotonic change counter, incremented in PostgreSQL |

The list index covers `(waba_id, phone_number_id, last_activity_at, id)`. The API orders activity and ID descending. Name/phone substring search has no dedicated inbox search index in this model.

### 4.3 `inbox_identity_aliases`

| Columns | Meaning |
| --- | --- |
| `id` | Alias-row UUID |
| `waba_id`, `phone_number_id` | Business scope |
| `kind`, `value` | Currently `phone` or `opaque`, and the actual identity value |
| `conversation_id` | Conversation FK, indexed |

Unique `(waba_id, phone_number_id, kind, value)` prevents two concurrent writers creating separate threads for the same alias. This is not yet a complete identity-merge system: an independently received phone alias and opaque alias are not automatically linked.

### 4.4 `inbox_message_keys`

One operational row per logical bubble, retained as a tombstone after content expiry.

| Columns | Meaning |
| --- | --- |
| `id` | Internal message UUID; inbound IDs are deterministic from scope + wamid |
| `conversation_id` | Conversation FK |
| `waba_id`, `phone_number_id` | Business scope |
| `wamid` | Nullable provider message ID; incoming ID or the selected outgoing provider ID |
| `direction` | `IN` or `OUT` |
| `seq` | Null before projection; stable display sequence afterwards |
| `projected` | Whether content has been made visible transactionally |
| `expired` | Tombstone marker preventing content resurrection |
| `provider_at` | Validated provider timestamp or null; outbound rows do not currently populate this field |
| `created_at` | Inbound receipt time or outbound local creation time; content retention anchor |

Unique `(waba_id, phone_number_id, wamid)` handles provider-ID deduplication when wamid exists. Outgoing staging can reserve several null wamids. Indexes cover `(conversation_id, seq)` and `(expired, created_at)`.

The ClickHouse content address is derived from this row's scope, conversation and internal message ID. There is no separate body/content-reference blob in PostgreSQL.

### 4.5 `inbox_send_intents`

| Columns | Meaning |
| --- | --- |
| `id`, `message_id` | Intent UUID and unique message FK |
| `sent_by` | Actor FK, used as the idempotency namespace |
| `request_key` | Required client key, at most 200 characters |
| `payload_hash` | SHA-256 of canonical conversation + validated request body |
| `state` | Staging/queue/attempt/delivery coordination state |
| `attempt_id` | Current attempt reference; application-managed |
| `due_at`, `created_at` | Dispatch eligibility and reservation time |

Unique `(sent_by, request_key)` means the same actor/key returns the same logical message. A changed conversation or body with the same key is a conflict. Different actors do not share one idempotency namespace. `(state, due_at)` supports due-work lookup.

### 4.6 `inbox_send_attempts`

| Columns | Meaning |
| --- | --- |
| `id`, `intent_id` | Attempt UUID and indexed intent FK |
| `state` | Current operational evidence for this attempt |
| `wamid` | Provider ID, if a callback or response established one |
| `started_at` | Committed before the provider message call |
| `finished_at` | Set when response bookkeeping finishes |

A retry creates a new attempt and preserves the rejected attempt. Full provider responses and errors are ClickHouse events. An attempt row is not proof of transmission: a crash immediately after its commit can still leave an ambiguous outcome.

### 4.7 `inbox_jobs`

| Columns | Meaning |
| --- | --- |
| `id` | Deterministic job UUID |
| `kind`, `reference` | Operation and its target ID; unique together |
| `scope` | Usually a business number ID; replay stores the captured WABA/number pair |
| `state` | `PENDING`, `RUNNING`, `DONE` or `FAILED` |
| `attempts` | Number of claims; includes contention/deferred work, not only provider calls |
| `due_at` | Next eligibility time; while running, also the five-minute lease deadline |
| `error` | Processing error category, not the message body |
| `generation` | Incrementing claim/requeue token preventing an older worker from finishing a newer claim |

The due-work index is `(state, due_at)`. A job's `attempts` is different from the number of rows in `inbox_send_attempts`.

### 4.8 `webhook_receipts`

| Columns | Meaning |
| --- | --- |
| `id` | Receipt UUID assigned at acceptance |
| `app_ref` | Trusted endpoint/app label; currently `meta-primary` |
| `waba_id`, `phone_number_id` | Trusted scope captured at intake |
| `digest` | SHA-256 of the exact original body bytes |
| `received_at`, `completed_at` | Intake time and successful-processing completion time |
| `state` | `PENDING`, `RETRY`, `QUARANTINED` or `COMPLETE` |
| `progress` | JSON map of element path to state and bounded reason; no raw body |
| `attempts` | Receipt processing attempts after archive/receipt setup succeeds |
| `replayed_by` | Most recent actor requesting replay; not a full replay audit log |
| `archive_expired` | Whether the original-byte archive was cleaned up |

The receipt UUID locates `webhook_archive`; there is no raw-body column in this PostgreSQL table. Indexes support state lookup and `(state, archive_expired, completed_at)` cleanup.

Example progress, not customer content:

```json
{
  "0/0/messages/0": {"state": "DONE", "reason": null},
  "0/0/messages/1": {"state": "QUARANTINED", "reason": "Inbound message lacks id/from"},
  "0/0/statuses/0": {"state": "DONE", "reason": null}
}
```

### 4.9 `inbox_media_assets`

| Columns | Meaning |
| --- | --- |
| `id` | Stable asset UUID; deterministic for an incoming message, random for an upload |
| `waba_id`, `phone_number_id` | Access/credential scope |
| `message_id` | Optional indexed logical owning-message reference; not a SQL FK |
| `provider_id` | Incoming provider media ID, when known; not a durable cache of every outgoing upload result |
| `object_key` | Private local filename/key, normally the asset UUID |
| `mime`, `kind`, `filename` | Validated/descriptive file metadata |
| `checksum`, `size` | Expected/verified SHA-256 and byte count |
| `state` | `PENDING`, `READY`, `FAILED` or `EXPIRED` |
| `created_at` | Creation/retention time; normal outgoing reuse advances it to retain the new message's attachment |

There are no file bytes in this row. A cleanup index covers state/time. An outgoing upload can initially have no message association; normal staging associates it with a message.

### 4.10 `inbox_provider_routes`

| Columns | Meaning |
| --- | --- |
| `id`, `waba_id`, `phone_number_id`, `wamid` | Unique scoped provider lookup |
| `message_id`, `attempt_id` | Optional inbox destination |
| `broadcast_id`, `contact_id` | Optional legacy broadcast destination |
| `created_at` | Route retention time |

Unique `(waba_id, phone_number_id, wamid)` prevents cross-scope matching. The references are application-managed. The same route cannot be silently reassigned to a different inbox message/attempt.

### 4.11 `inbox_pending_statuses`

| Columns | Meaning |
| --- | --- |
| `id` | Deterministic receipt/path reference UUID |
| `receipt_id`, `path` | Receipt FK plus exact element location in its archived body |
| `waba_id`, `phone_number_id`, `wamid` | Scope and provider ID awaiting correlation |
| `resolved` | Whether it was eventually attached to an inbox attempt |

This stores a reference, not another copy of the callback body. It protects unresolved raw data from cleanup. Receipt and wamid have indexes.

### 4.12 `inbox_changes`

| Columns | Meaning |
| --- | --- |
| `id`, `conversation_id` | Change UUID and indexed conversation FK |
| `revision` | Revision allocated by a database-side increment under the conversation row lock |
| `message_id` | Optional affected message reference |
| `kind` | Current writers use `message`, `status`, `read`, `media` and `reaction` |
| `created_at` | Seven-day change-feed retention anchor |

Unique `(conversation_id, revision)` ensures one change per revision. There is no content in the change row: the API rehydrates the affected keys from the other stores.

### 4.13 `inbox_sender_budgets`

`phone_number_id` is the primary key. `next_at` reserves the next paced send slot; nullable `blocked_until` applies a number-wide throttle deadline. A row lock serializes reservations across processes.

This is separate from the session-level sender advisory lock: the advisory lock decides whose turn it is, while this row decides when the next request may start.

### 4.14 `inbox_consent_clocks`

`id`, `waba_id`, `phone`, nullable `provider_at` and `suppressed` track keyword-event order. `(waba_id, phone)` is unique. Actual suppression is enforced through existing `opt_outs`; this clock prevents a late/replayed older START from removing a newer STOP.

### 4.15 `inbox_route_backfill`

One checkpoint row, normally ID `1`: `through_broadcast` fixes the initial upper broadcast-ID boundary; `broadcast_id`, `contact_id`, `wamid` record the last tuple processed; `done` stops further scanning. Each maintenance pass indexes at most 500 retained historical route rows.

### 4.16 Existing tables the inbox reuses

| Table | Inbox role |
| --- | --- |
| `contacts` | Global normalized phone identity and original creator/name |
| `whatsapp_connections` | Deployment-wide WABA, business phone-number ID, credentials and connecting actor |
| `templates` | Approval, language, name and components used to prepare/recheck template replies |
| `opt_outs` | WABA + destination suppression, including existing manual suppression |
| `broadcasts` | Owner/WABA/number verification for quotes and statuses; slice progress and lease generation |
| `users`, `roles` | Authentication, sending actor and operator permission |
| `uploads` (and the upload's list in Redis) | Existing broadcast audience path; inbox does not create a new campaign recipient table |

The inbox adds `broadcasts.lease_generation` for stale-worker fencing. Existing broadcast content/history is not copied into `inbox_content` automatically.

## 5. ClickHouse: content, events, raw history and usage

Source: [inbox/storage.py](../api/modules/inbox/storage.py), using [analytics/clickhouse.py](../api/modules/analytics/clickhouse.py).

Four new tables complement existing broadcast `message_events`.

### 5.1 `inbox_content`

| Column | Meaning |
| --- | --- |
| `waba_id`, `phone_number_id`, `conversation_id`, `message_id` | Scoped content identity |
| `created_at` | Message retention anchor, `DateTime64(3, 'UTC')` |
| `payload` | JSON serialized into a ClickHouse `String` |

Engine: `ReplacingMergeTree`. Partition: `toYYYYMM(created_at)`. Sort key: `(waba_id, phone_number_id, conversation_id, message_id)`. TTL: `toDateTime(created_at) + INTERVAL 13 MONTH`.

An incoming payload contains `type`, exact message element as `raw`, readable `text` summary and optional `asset_id`. Example:

```json
{
  "type": "text",
  "raw": {
    "id": "wamid.EXAMPLE_IN",
    "from": "15550000001",
    "timestamp": "<provider timestamp>",
    "type": "text",
    "text": {"body": "Do you have this in blue?"}
  },
  "text": "Do you have this in blue?"
}
```

An outgoing payload contains `type`, display `text`, the validated `request`, prepared `dispatch`, optional `reply_to` and `asset_id`. Template display text substitutes staged body parameters; complete prepared components remain in `dispatch`.

The staged dispatch is not always the final wire request: an attachment's asset reference is replaced with an uploaded Meta media ID at dispatch, and attempt-specific callback data is added later. The exact final request is not separately snapshotted today.

Retries can physically insert the same logical content more than once. Reads group by message ID and use `any(payload)`; PostgreSQL keys decide bubble uniqueness. This assumes content for one logical message remains immutable. ClickHouse background merging is not the unread/deduplication authority.

### 5.2 `inbox_events`

| Column | Meaning |
| --- | --- |
| Scope/conversation/message columns | Event destination |
| `attempt_id` | Attempt UUID or empty string for a local/non-attempt event |
| `event_id` | Stable logical event identity |
| `created_at` | Receipt/local event time, UTC millisecond precision |
| `payload` | Complete callback item, provider outcome/response, local error or reaction data as JSON text |

Engine: `ReplacingMergeTree`, monthly `created_at` partitions. Sort key includes scope, conversation, message, attempt and event IDs. TTL is 13 months.

Message reads select the strongest status/error event by rank and event creation time, and separately select the latest reaction event. The complete event history is stored, but there is no dedicated public per-message event-history endpoint yet. Operational delivery state comes from send-intent/attempt coordination.

### 5.3 `webhook_archive`

`receipt_id String`, `received_at DateTime64(3, 'UTC')`, `body String`.

The body is Base64 of the exact signed HTTP body bytes. Decoding restores the original bytes, including formatting or malformed JSON. The receipt digest is checked again before processing. A raw archive includes the whole delivery, whereas `inbox_content.raw` contains one incoming message element.

Engine: `ReplacingMergeTree`, ordered by receipt ID, with **no unconditional TTL**. Application cleanup deletes only eligible completed receipts. Pending/quarantined references must not disappear merely because they are old.

Request headers, the app secret and access token are not deliberately copied into this archive. `app_ref`/business scope and digest are in the broker envelope/PostgreSQL receipt.

### 5.4 `inbox_template_usage`

`message_id`, `waba_id`, `phone_number_id`, nullable `contact_id`, `destination`, `created_at`.

Accepted outside-window template sends add usage here. Engine: `ReplacingMergeTree`; monthly partitions; sort key `(waba_id, message_id)`; 13-month TTL.

The daily audience estimator unions distinct broadcast contact identities with these inbox identities. Known contacts use a contact-ID identity, otherwise a phone identity. This is conservative local accounting, not authoritative portfolio billing: it cannot see external senders, and ambiguous acceptance can leave incomplete usage evidence.

### 5.5 Storage confirmation and schema lifecycle

Writes use `async_insert=1, wait_for_async_insert=1`; the caller waits for ClickHouse storage confirmation. UTC timestamps are serialized at millisecond precision. Query values use typed parameters rather than user text interpolated into SQL.

Startup calls the shared ClickHouse initializer, which creates missing inbox tables alongside the existing broadcast schema. An unreachable ClickHouse does not prevent API startup. That is not a complete schema self-healing guarantee: inbox write helpers do not independently rerun schema initialization on every retry. Recovery when ClickHouse was absent during the first schema creation belongs in the remaining-work checklist.

## 6. Private files and volumes

The current `LocalObjects` implementation stores files beneath `INBOX_MEDIA_DIR`. Without Compose the default is `data/inbox-media` relative to the API working directory. Both Compose configurations set `/private-media` and mount the named `inbox_media` volume there.

```text
PostgreSQL asset:
  id = <asset UUID>
  object_key = <same UUID>
  filename = invoice.pdf        # display/download metadata only

Private volume:
  /private-media/<asset UUID>   # actual bytes; no customer-supplied path
```

New directories use mode `0700`; committed files use `0600`. Transfers write a temporary file, flush and `fsync` it, atomically replace the deterministic destination, then `fsync` the directory. The database is updated after the file commit. A crash between those operations can leave a recoverable object/orphan rather than a second bubble.

The API does not publish this directory as static content. A session-authenticated, business-scoped endpoint serves each asset. Documents use attachment disposition; other supported media can be inline. Responses set `nosniff`, `private, no-store` and a sandbox content-security policy.

Every worker/API process accessing media must see the same volume. The current `LocalObjects` class is the storage implementation, not an implemented cloud-storage adapter. Independent hosts with separate local disks will not work correctly without additional storage work.

## 7. Conversations, contacts and identities

### 7.1 Business scope and one shared conversation

The durable business boundary is `(waba_id, phone_number_id)`, not the user viewing the screen and not a particular connection-row ID. Identity aliases are unique within that boundary. Conversation IDs are deterministic UUIDs derived from the scope and initial identity. Reconnecting the same business/number can reuse its conversations; changing the active business makes the previous scope inaccessible through ordinary inbox endpoints.

All authenticated users see the same active-business conversations and unread state. There is no per-agent inbox, assignment or private unread table. `sent_by` records who requested an outgoing message; it does not make that conversation private.

`active_scope()` consults the authoritative connection record when database credentials are in use. Environment mode uses the configured environment scope. A stale settings mirror must not expose the previous database connection's conversations. Scope is checked on conversation access, media access, quote targets and callback routing.

### 7.2 Phone normalization and automatic contact association

Incoming phones must be a complete value matching an optional `+` followed by 7–15 ASCII digits. The `+` is removed for the normalized identity. The receiver does not apply a default country code or extract digits from arbitrary opaque identifiers.

For a valid phone:

1. Lock the scoped identity so concurrent deliveries cannot create separate conversations.
2. Look up the shared contact by its normalized `phone_digits`.
3. Reuse the contact without replacing its existing name with a webhook profile name.
4. If missing, create it using the connected account's actor for provenance. In environment mode this requires `INBOX_CONTACT_ACTOR_ID` to identify an existing user.
5. If no actor is available, keep the conversation's phone and message; leave `contact_id` empty rather than dropping the message.
6. A later inbound from a phone whose conversation is still unlinked repeats steps 2–4, so senders first seen before an actor was configured are linked on their next message.

An opaque sender can have an identity alias and conversation without a phone/contact. Its raw sender value is preserved. Sending to that conversation is rejected until a usable destination exists. Verified linking of phone and alternate opaque identities, alias merging and identity-change reconciliation are future work.

### 7.3 Provider time and the reply window

Incoming Unix timestamps are accepted for window calculations only when they are at least 1 January 2000 and no later than the receipt time. Invalid/future timestamps remain in the raw content but do not establish a valid `provider_at`. An older delivery cannot move `last_inbound_at` backwards.

The implemented window is 24 hours after the latest eligible valid inbound timestamp. The current eligibility test excludes the literal kinds `system`, `reaction`, `unknown` and `unsupported`; it is **not yet an explicit allowlist of all verified user-interaction types**. That distinction matters for unfamiliar future webhook types.

Opening a conversation from a contact, sending an outgoing message, marking read and receiving a delivery receipt do not open this window. Outside it, the composer requires an approved template. `can_reply` is advisory metadata derived from the phone/time; the sender still validates suppression, configuration, template status and feature gates.

## 8. Webhook verification and durable acceptance

### 8.1 Verification handshake

`GET /webhooks/whatsapp` checks the configured verify token with a constant-time comparison, requires subscribe mode and returns the challenge as plain text. Invalid credentials return 403, an invalid/missing challenge returns 400, and missing configuration returns 503.

### 8.2 Signed POST intake

`POST /webhooks/whatsapp` streams a bounded body, defaults to a 4 MiB maximum, and requires `X-Hub-Signature-256: sha256=...`. The HMAC is calculated over the original bytes with the trusted configured app secret. There is no unsigned development bypass. The body cannot select its own verification secret or trusted business scope.

After verification the endpoint publishes an envelope containing:

| Envelope field | Purpose |
| --- | --- |
| Receipt UUID | Identifies this delivery, including a later replay |
| `received_at` | Server receipt time used for validation/retention |
| SHA-256 digest | Detects archive/envelope corruption |
| Base64 body | Preserves the exact signed bytes |
| `app_ref` | Currently the configured primary-app reference |
| Trusted WABA/number | Processing boundary captured at intake |

Access tokens and the app secret are not put in the envelope. A provider retry creates another receipt; message deduplication is handled later with the scoped provider identifier.

The queue is `webhook.ingress.v1`: durable, quorum type, persistent mandatory publications, publisher confirmations, reject-publish overflow, a default 1 GiB queue byte limit, no message TTL and no delivery-count limit. Confirmation requires an explicit broker `Basic.Ack`, with a 10-second confirmation timeout. A single local RabbitMQ node still provides only one node's availability.

```mermaid
sequenceDiagram
    participant Meta
    participant API
    participant PG as PostgreSQL
    participant MQ as RabbitMQ
    participant Worker
    participant CH as ClickHouse
    Meta->>API: Exact body + signature
    API->>PG: Resolve trusted active scope
    API->>API: Enforce size and verify HMAC
    API->>MQ: Persistent envelope, mandatory publish
    MQ-->>API: Publisher confirmation
    API-->>Meta: 200 received + receipt_id
    MQ->>Worker: Deliveries (prefetch 500, taken as one batch)
    Worker->>CH: Archive the batch's exact bytes (one insert)
    Worker->>PG: Receipts + attempt count (one transaction)
    Worker->>CH: Status rows for the whole batch (one insert)
    Worker->>PG: Commit projection and progress (one transaction)
    Worker-->>MQ: ACK after completion or durable quarantine
```

The 200 response means RabbitMQ confirmed acceptance, **not** that the message is already visible. Broker unavailability/uncertain publication returns 503 so the provider can retry. Invalid signatures return 401; oversized bodies return 413. Intake also depends on PostgreSQL for active-scope lookup, and not every unexpected database failure is currently normalized into an explicit 503 response.

## 9. Processing an incoming delivery

### 9.1 Archive, enumerate and process independently

The ingress consumer reconnects to RabbitMQ as needed and processes archived envelopes in the background. It verifies the envelope digest, confirms the ClickHouse archive write, then creates or resumes the PostgreSQL receipt. Already complete/expired receipts are guarded against unnecessary raw-data recreation.

The parser walks entries, changes and their individual messages/statuses. Each element gets a stable path in `Receipt.progress`. Mixed batches are not treated as one all-or-nothing transaction:

```text
receipt
  entry[0] / change[0] / message[0]  -> DONE
  entry[0] / change[0] / message[1]  -> QUARANTINED, malformed content
  entry[0] / change[0] / status[0]   -> DONE
  entry[0] / change[1]              -> RETRY, temporary dependency error
```

The webhooks waiting in the queue, up to 500, are processed together: the batch's receipts are locked in id order in one transaction, each element runs in its own savepoint, and the batch's status rows go to ClickHouse in one insert before the commit. If the batch as a whole fails, it is retried one webhook at a time so a single bad delivery is requeued alone. Scope must match the envelope's trusted WABA and, for message/status families, number. Unsupported families and malformed elements are quarantined while valid neighbors continue.

Value/type/key errors are quarantined directly. Other element failures retry; after ten receipt processing attempts an unresolved failing element is quarantined. Failures before receipt-attempt bookkeeping, such as an unavailable archive/database, can continue broker redelivery rather than reaching that ten-attempt limit.

The receipt becomes `COMPLETE` only when all elements are done. Retryable work makes it `RETRY` and the broker delivery is requeued. Otherwise quarantined elements leave it `QUARANTINED`, which is durably inspectable before the broker delivery is acknowledged. Requeue delay is approximately two seconds; broker reconnect delay is approximately three seconds.

### 9.2 One message, one projection

For a message element the receiver:

1. Resolves its scoped conversation/contact/identity.
2. Takes a transaction advisory lock for `(WABA, number, wamid)`.
3. Reserves/reuses the stable message key. An already projected or expired key is not projected again.
4. Validates known structures and prepares a readable summary plus raw element.
5. For incoming media, reserves an asset and durable retrieval job in the same element transaction.
6. Confirms the ClickHouse content write.
7. Locks the conversation, assigns its next sequence, marks the key projected, updates activity/window, increments shared unread once and adds a revision/change record.
8. Applies consent changes where relevant and commits element progress.

The key reservation at step 3 is inside the PostgreSQL element transaction; it is not independently committed before ClickHouse. If ClickHouse succeeds and PostgreSQL rolls back, the retry uses the same deterministic IDs. Repeated physical ClickHouse rows do not make duplicate PostgreSQL bubbles or unread increments. A new receipt carrying the same scoped `wamid` also resolves to the existing key.

For a known expired key, replay must not restore old content or create a new bubble. Unsupported content is retained as raw content with a readable placeholder rather than silently discarded. Text, button/list/interactive summaries, media captions/filenames, location information and placeholders for contacts/orders/system content are supported; this is not a full renderer for every WhatsApp rich-content family.

### 9.3 Delivery, template and consent handling

Statuses first try inbox-attempt correlation. Otherwise the worker preserves broadcast delivery handling in the existing `message_events` storage and records scoped provider routes. A broadcast status does not create an inbox conversation by itself. Unmatched eligible message identifiers get a pending-status record and correlation job backed by the retained raw receipt.

Template status, quality, category and component changes still call the existing template handlers. Component fetching has a five-request budget per processing attempt and a five-second timeout; inability to fetch safely leaves retryable work. The existing template handlers' lookup by Meta template ID needs a further all-family scope audit; the document does not claim every template handler performs an additional WABA predicate.

Consent commands are exact, case-normalized whole phrases:

| Suppress | Resume automated consent |
| --- | --- |
| `STOP`, `STOP PROMOTIONS`, `UNSUBSCRIBE`, `OPT OUT` | `START`, `SUBSCRIBE` |

The consent clock uses validated provider time to prevent an older START undoing a newer STOP. An invalid-time START is ignored; uncertain ordering is handled conservatively. START does not remove a manually imposed opt-out. Ordinary inbound questions do not clear suppression. The current consent parser requires an ASCII-digit sender; aligning its handling of a leading `+` with the conversation normalizer remains work.

## 10. Message order, shared unread and revisions

### 10.1 Sequence is display order

Every projected message receives a strictly increasing sequence within its conversation under a row lock. Both incoming and outgoing messages occupy this sequence. It reflects durable local projection order, not a promise that delayed provider timestamps are displayed chronologically. Provider and creation times are retained separately.

`last_activity_at` is a local activity timestamp used to sort the conversation list. `last_message_id` points at the latest projected message. Status/media changes publish revisions so the existing bubble can update without requiring a new message sequence.

### 10.2 Shared read watermark

`read_seq` is one monotonically increasing watermark for the whole team. A read request is clamped to `next_seq`, cannot move the watermark backwards, and recomputes unread from projected incoming keys beyond that watermark. Every projected incoming key currently counts, including reaction/system placeholders; outgoing messages do not increment unread.

```mermaid
sequenceDiagram
    participant A as Agent A
    participant API
    participant PG as Conversation lock
    participant In as Incoming worker
    participant B as Agent B
    A->>API: Read through sequence 10
    API->>PG: Lock, advance read_seq, recount unread
    PG-->>API: Commit shared read + revision + read job
    In->>PG: Lock and project incoming sequence 11
    PG-->>In: unread_count increases once
    B->>API: Poll conversation changes
    API-->>B: read_seq 10, message 11 remains unread
```

Read and inbound projection serialize on the conversation lock. If the inbound arrives first, a read through an older sequence still leaves it unread. If the read arrives first, the later inbound increments unread after that commit.

The provider read acknowledgement is separate: an upserted/coalesced job tries to acknowledge the latest eligible incoming provider message at or below the shared watermark. Local read state is committed before that external request and remains useful if Meta is unavailable. This is not a guarantee that the provider has acknowledged every preceding message individually.

### 10.3 Conversation revisions

`changed()` flushes pending work, atomically increments the database revision with `UPDATE ... RETURNING`, and inserts a unique `(conversation_id, revision)` change in the same transaction. Message, status, media, reaction and read changes can therefore be fetched through one cursor.

`GET .../changes` returns rehydrated affected messages, allowing a later READ or completed download to replace the same bubble. The change feed is retained for seven days. A cursor ahead of the conversation or before the first retained revision requests a full reset. A client behind the current revision also resets when all retained changes have expired.

## 11. Creating an outgoing reply

### 11.1 Request validation and idempotency

The reply endpoint requires a nonempty `Idempotency-Key` of at most 200 characters. It validates a typed body with unknown fields forbidden. Supported types are text, template, image, audio, video, document, sticker and reaction, subject to feature gates.

Text is nonempty and at most 4,096 characters. Image/video/document captions are at most 1,024 characters; audio/sticker/reaction/template messages do not accept text captions. Template variables must satisfy the existing broadcast-variable schema, be finite JSON and fit the 16,384-character serialized bound. Attachments require an asset; reactions require a target. These are implemented input checks, not a claim that every account/provider contract has been live-certified.

The server hashes the canonical validated request plus conversation ID. A transaction advisory lock and unique `(sent_by, request_key)` coordinate simultaneous requests:

| Submission | Result |
| --- | --- |
| Same actor, same key, same normalized request/conversation | Existing message/intent; no second automatic send |
| Same actor/key, different request | 409 conflict |
| Different key or actor | A distinct logical request; not automatically deduplicated by matching text |

Before staging, checks include active scope/configuration, destination, suppression, feature flag, local reply window or approved same-WABA template, scoped quote target and usable attachment. The same relevant conditions are rechecked at dispatch.

### 11.2 Two-phase durable staging

```mermaid
sequenceDiagram
    participant UI
    participant API
    participant PG as PostgreSQL
    participant CH as ClickHouse
    participant Repair as Stage repair worker
    UI->>API: Reply + Idempotency-Key
    API->>PG: Commit OUT key, STAGING intent, stage job
    API->>CH: Store content + prepared dispatch snapshot
    CH-->>API: Confirmed
    API->>PG: Commit projected bubble, QUEUED intent and send job
    API-->>UI: 202 message_id + state
    opt Crash after content write, before projection
        Repair->>CH: Read content by stable message ID
        Repair->>PG: Project once and enqueue send
    end
```

Before anything is reserved, the request is validated and its dispatch prepared, so missing template values or other request errors return 422/409 without writing rows. Staging then commits the intent, key and repair job. The content snapshot then goes to ClickHouse before the bubble is projected/queued. A media asset is linked to the message and its retention timestamp refreshed in the normal completion path.

If the HTTP request fails mid-stage, the caller must retry the same body/key. The repair worker can finish when the content exists. If validation fails after the reservation (for example the template stops being approved in between), the intent is marked `FAILED` before the error is returned: nothing was staged or sent, and a STAGING row would otherwise block the conversation's FIFO indefinitely. If the content never arrived because of a crash, repair cannot invent the missing request; the intent can remain STAGING until a client retry, and its repair job retries every 100 ms meanwhile. There is no abandoned-stage cancellation UI yet. The repair path also does not currently repeat the normal media-link/retention update, a gap that needs fixing.

For templates, the staged dispatch includes the prepared template components and the visible text after variable filling. The sender compares this against a freshly prepared template at dispatch and fails locally if the approved content has changed. The final wire request later adds the callback token and provider media ID, so the stored prepared dispatch is not a separate byte-for-byte final HTTP request archive.

### 11.3 UNKNOWN and operator resends

The browser keeps an in-memory request/key pair for a failed network submission. Retrying reuses it; choosing to discard it warns that the message may already be queued. These maps do not survive a page reload.

An UNKNOWN provider outcome is never automatically retried as a new send. An operator may intentionally create a **separate** message using `resend_of` and `confirm_duplicate_risk=true`; the server validates that the original is UNKNOWN and belongs to the same conversation. The current UI offers this for text. The original remains part of the record.

## 12. Dispatch, attempts, statuses and retries

### 12.1 Dispatch gates and the point of ambiguity

The dispatcher obtains the shared per-number sender turn, locks the message, and respects FIFO among older STAGING/QUEUED/IN_FLIGHT intents in that conversation. A terminal UNKNOWN does not permanently block newer conversation messages.

It loads the retained content, revalidates the destination/window/suppression/connection/template/asset, checks outside-window template allowance, prepares any provider media upload, reserves the pacing slot, and refreshes/revalidates the conversation after the pacing wait. Local policy rejection fails without a message-send attempt. An exhausted known daily allowance defers the intent by an hour; an unknown allowance does not itself block sending.

Immediately before the message POST, the sender commits a new `IN_FLIGHT` attempt and stores its ID on the intent. The provider request includes:

```text
biz_opaque_callback_data = inbox:v1:<conversation_id>:<message_id>:<attempt_id>
```

The current implementation uses Graph `v21.0`; this work does not silently upgrade it. The message HTTP client has a 15-second timeout. A media upload occurs before the committed message-send attempt and is not the message-send acceptance boundary.

### 12.2 Acceptance and monotonic receipts

```mermaid
sequenceDiagram
    participant Sender
    participant PG as PostgreSQL
    participant Meta
    participant WH as Webhook worker
    participant CH as ClickHouse
    Sender->>PG: Commit attempt IN_FLIGHT
    Sender->>Meta: Send message + callback token
    Meta->>WH: Early READ with same callback token
    WH->>CH: Persist READ event
    WH->>PG: Bind provider ID, advance attempt/intent
    Meta-->>Sender: HTTP success + provider ID
    Sender->>CH: Persist ACCEPTED result
    Sender->>PG: Bind route and retain stronger READ
```

An HTTP success with a provider message ID means ACCEPTED. SENT, DELIVERED and READ require corresponding callbacks. Success without an ID is UNKNOWN. The state rank used to protect stronger evidence is:

```text
STAGING < QUEUED < IN_FLIGHT < UNKNOWN < ACCEPTED < SENT < FAILED < DELIVERED < READ
```

FAILED ranks above SENT, while an actual later DELIVERED/READ can correct a failure summary. This is an evidence precedence rule, not the chronological order of every send. Older attempts' failures do not overwrite a newer attempt; delivered/read evidence from an older attempt can still matter to the logical message. More permutations across retries remain to be verified.

Callbacks validate conversation/message/attempt membership, scope and recipient when supplied. The callback namespace can correlate a receipt before the HTTP response. Otherwise a scoped `(WABA, number, wamid)` route is used. Unmatched callbacks retain their raw receipt via pending-status records; creating the route can rearm correlation. `PLAYED` is preserved as an event but is not promoted to READ by the status rank.

### 12.3 Definite rejection versus uncertain acceptance

| Outcome | Operational treatment |
| --- | --- |
| Valid success with provider ID | ACCEPTED; bind provider route |
| Explicit Meta 4xx rejection with error code, except HTTP 408 | FAILED, or retry only an eligible definite rejection |
| Timeout, transport failure, HTTP 5xx, success without ID, uncertain response | UNKNOWN; no automatic second message request |
| Restart finds a committed unfinished attempt | Record UNKNOWN; do not resend automatically |
| Failure writing result after provider call | Retry bookkeeping/recovery, not the provider send |

Eligible explicit retry codes are currently `4`, `80007`, `130429`, `131056`, `131057`, `133016`. There are at most five total attempts; delays before subsequent attempts are 10, 20, 40 and 80 seconds. Number-wide blocks apply to the corresponding throttles, except pair-specific `131056`. A generic HTTP 429 without eligible definite error evidence is not a license to resend.

Result events are confirmed in ClickHouse before their PostgreSQL outcome is committed. If recording fails, the already committed attempt provides the ambiguity guard on recovery. A ClickHouse outage can delay recording UNKNOWN, but must not turn that attempt into an automatic retransmission.

The UI distinguishes ACCEPTED from SENT. SENT shows one grey tick, DELIVERED two grey ticks and READ two blue ticks. The database preserves fuller error payloads than the current generic UI summary consistently exposes.

## 13. Sharing the sender with broadcasts and tests

### 13.1 One turn and pacing budget per number

Chat, broadcast and template-test sends use a PostgreSQL session advisory lock derived from the sender number. Only one holder services that number at a time across processes; different numbers have separate turns. Unlock runs in a shielded cleanup path.

Within that turn, a `SenderBudget` row is locked to reserve the next slot:

```text
reserved_at = max(now, next_at, blocked_until)
next_at = reserved_at + 1 / effective_messages_per_second
commit reservation, then wait until reserved_at
```

The budget persists across worker restarts and shares throttle delays across send paths. Incoming webhook traffic does not directly consume this outgoing budget.

Current capability defaults use a fixed 90% headroom:

| Capability | Effective default | Default concurrency calculation |
| --- | --- | --- |
| Standard 80/s | 72/s | `ceil(72 × 0.25) = 18` |
| Business-app or no capability response: 20/s | 18/s | `ceil(18 × 0.25) = 5` |

Configured rate/concurrency caps can lower these. Capability results are cached for 600 seconds. A response with an unrecognized throughput level falls back to the standard 80/s base, whereas no capability response uses the conservative 20/s base; neither automatically enables a 1,000/s tier. The 90% factor is currently code, not a separate environment knob.

### 13.2 Bounded campaign slices

```mermaid
flowchart LR
    A[Claim shared number turn] --> W{Caller path}
    W -->|Broadcast| B[Service up to 4 due interactive intents]
    B --> C[Run bounded broadcast slice]
    C --> P[Persist campaign progress]
    P --> D[Release number turn]
    W -->|Inbox job| I[Dispatch due inbox intent]
    I --> D
    W -->|Template test| T[Run synchronous test send]
    T --> D
```

The broadcast consumer runs in sliced mode. A normal slice is bounded by `min(500, max(1, int(rate × INBOX_BROADCAST_SLICE_SECONDS)))` messages. At the default one-second target and standard budget that is 72 messages. Before a campaign slice it services up to four due interactive intents when replies are enabled.

This is a **message-count bound**, not a guaranteed one-second wall-clock latency. Provider latency, database work and retry batches can stretch the turn; existing retry batches can include up to 500 entries. The retained smoke test is evidence for one workload, not a universal interactive latency guarantee.

Between normal slices, a campaign remains queued with its persisted run time/progress and sender hold, rather than allowing another campaign to overtake it. Chat can still be serviced between turns. Claims increment a lease generation; campaign progress uses generation comparisons, heartbeats run every 15 seconds with a 60-second lease, and `_send_one` checks ownership/suppression again after pacing before its provider call.

Template tests use the same number turn/budget and return a busy response if unavailable. They retain their synchronous API; they are not durable inbox send intents and do not acquire chat-request idempotency semantics. Existing broadcast recovery/history are preserved rather than rewritten into chat messages.

### 13.3 Daily template audience accounting

Outside-window inbox template acceptance contributes to the existing local audience-limit calculation, alongside accepted broadcast contacts. This prevents the two local send paths from ignoring each other's known usage. It cannot observe sends performed outside OpenPing, and uncertain acceptance/identity changes need further accounting reconciliation. Meta remains authoritative about the actual account/portfolio limit.

## 14. Attachments from receipt to download

### 14.1 Supported local formats and bounds

These are the current application's limits, not a substitute for verifying the intended Graph version/account:

| Kind | Maximum bytes | Allowed MIME/container and additional checks |
| --- | --- | --- |
| Image | 5 MiB | JPEG or PNG; header signature. Outgoing uploads must also be 8-bit RGB/RGBA: PNG IHDR bit depth 8 with colour type RGB/RGBA; JPEG frame header 8-bit precision with 3 components (CMYK, grayscale, 12-bit and frameless files are rejected). Incoming media is not held to this rule |
| Audio | 16 MiB | AAC, AMR, MPEG audio, MP4 audio, Ogg; no video; AAC/AMR-NB/AMR-WB/MP3/Opus codecs; Ogg requires Opus header |
| Video | 16 MiB | MP4 or 3GPP; exactly one H.264 video stream and at most one AAC audio stream |
| Document | 100 MiB | Plain text, PDF, legacy Word/Excel/PowerPoint, OpenXML Word/Excel/PowerPoint; corresponding signature checks |
| Sticker | 100 KiB | Static WebP, 512 × 512, no audio; animated WebP is rejected |

Type detection examines the first 4,096 bytes. Audio/video/sticker stream checks use `ffprobe` with a 15-second timeout. OpenXML validation currently verifies a ZIP signature, not the full internal document structure; text checks reject null bytes in the inspected prefix, not all possible invalid text. There is no malware scanner, transcoder or full archive-content validator.

### 14.2 Incoming attachment pipeline

```mermaid
sequenceDiagram
    participant WH as Webhook worker
    participant PG as PostgreSQL
    participant CH as ClickHouse
    participant MW as Media worker
    participant Meta
    participant Disk as Private volume
    participant API
    participant UI
    WH->>PG: Reserve PENDING asset + media job
    WH->>CH: Message snapshot with asset_id/caption
    WH->>PG: Project message and commit
    UI->>API: Read thread
    API->>PG: Read message/asset keys
    API->>CH: Read retained message content
    API-->>UI: Bubble visible, media PENDING
    MW->>Meta: Get fresh media metadata/URL
    Meta-->>MW: URL, MIME, size, checksum
    MW->>Disk: Stream bounded bytes to temporary file
    MW->>MW: Validate length, hash, type and codecs
    MW->>Disk: Flush, fsync, atomic commit
    MW->>PG: READY + metadata + conversation revision
    UI->>API: Poll changes
    API->>PG: Read revision and READY metadata
    API-->>UI: Same bubble, READY asset
    UI->>API: Authenticated download by asset UUID
    API->>PG: Check login scope and asset state
    API->>Disk: Read private object
    API-->>UI: Protected file response
```

The browser never receives the provider token or a permanent unauthenticated storage URL. It accesses both history and private objects through the API.

Retrieval requires that the original asset's WABA/number is still the active connection. It resolves fresh metadata using the provider media ID on each attempt, rather than assuming the old media URL remains valid. The URL must use HTTPS, port 443 if specified, no username, and an approved hostname suffix under `facebook.com`, `fbsbx.com` or `whatsapp.net`. Redirects are not followed.

The download streams in 64 KiB chunks with a 60-second HTTP timeout and 10-second connect timeout. It enforces actual size while streaming, compares any declared size, checks SHA-256 against webhook/provider values (hex or Base64), and validates the local format. Only after committing the file does the worker mark the asset READY and publish a revision.

Temporary failures retry through the durable job. Permanent validation/provider failures, or exhausted ordinary retries, mark the asset FAILED and update its existing bubble. Disabling media leaves incoming assets/jobs pending while the message/caption remains viewable. Authorized users can explicitly retry a FAILED incoming asset with a provider ID; there is no corresponding general outgoing-preparation retry endpoint.

### 14.3 Outgoing upload and send

`POST /inbox/media?kind=...` accepts authenticated multipart data only when media is enabled. Middleware bounds parsing as well as the later file copy: at most two active uploads per API process, a body allowance of the kind's byte limit plus 64 KiB for multipart overhead, and both declared/streamed body checks. Busy uploads return 429; oversize returns 413.

The API copies bounded chunks, computes the checksum, validates format/codecs, atomically stores the private file, then creates a READY unlinked asset row and returns its UUID. A file name is display metadata, reduced to its basename and truncated; it cannot choose the object path.

The later message request references `asset_id`. It must be READY, of the selected kind, in the same business scope, and, if already linked, in the same conversation. At dispatch the server uploads the private bytes to `/{phone_number_id}/media` and uses the returned provider ID in the message payload. It does not send a public application URL. That provider upload result is not durably cached for reuse by every later attempt.

An unused upload expires after a day. A normally staged message links the asset and advances its retention anchor. The incomplete staging-repair path and concurrent expiry/transfer cases need additional hardening before claiming complete attachment lifecycle safety.

### 14.4 Download behavior

`GET /inbox/media/{asset_id}` requires login and the active business scope, even when rendered in an `<img>`, `<audio>` or `<video>`. Existing READY downloads are not disabled merely by switching off new media processing.

| Asset condition | Response |
| --- | --- |
| Foreign scope or unknown UUID | 404 |
| PENDING or FAILED | 409 with state |
| EXPIRED | 410 |
| READY but private file missing | 503 |
| READY with file | Authenticated file response with protected headers |

Stable asset IDs survive API restarts because metadata is in PostgreSQL and bytes are on the named volume. Recovery still depends on preserving **both** stores.

## 15. Quoted replies, broadcast context and reactions

### 15.1 Local quotes

An outgoing `reply_to` is an internal message ID. The server requires a projected, unexpired target in the same conversation and business scope with a provider ID, then sends the provider context ID. An incoming quote's `raw.context.id` is resolved through scoped message keys. If retained content exists, its stored text is shown; otherwise a clear original-unavailable label is used.

The current UI's outgoing quote display is simpler than the resolved incoming quote representation. It does not yet provide a complete retained quote snapshot/card for all content families.

### 15.2 Broadcast reply context

`inbox_provider_routes` is the reverse index from scoped provider ID to either an inbox attempt or a broadcast/contact. New handling populates it, and maintenance incrementally indexes retained legacy broadcast events without rewriting `message_events`.

Backfill captures the maximum broadcast ID as a high-water mark, reads up to 500 grouped provider IDs per pass, and persists a `(broadcast_id, contact_id, wamid)` cursor. Only events within 13 months and with a known business number are eligible. The singleton cursor survives restart; it is not a continuous full-history rescan.

If an incoming context matches a broadcast, the thread can show its campaign name **only to its owner**, with matching WABA. Shared inbox membership does not reveal another user's private campaign metadata. Other users see a generic original-unavailable label.

Legacy broadcast sends do not have an immutable exact-sent-content snapshot for every recipient. Therefore the inbox deliberately says the original sent text is unavailable. Rendering today's template with today's contact variables would not prove what was originally sent. Exact historical quotes require a new snapshot path for future broadcasts, plus explicit behavior for old history.

### 15.3 Reactions

An incoming reaction can write a reaction event against a known scoped target in the same conversation, publish a revision and refresh that target bubble. The incoming reaction element also receives its own incoming message projection/unread increment. Hydration returns the latest reaction payload for a target; it does not aggregate a full set by reacting actor or robustly model removals/reordering.

Outgoing reactions are behind `INBOX_REACTIONS_ENABLED`. They use the selected target's provider ID and emoji, with a current local rule requiring a target `provider_at` within 30 days. The UI action currently offers a thumbs-up.

This is incomplete: outgoing message keys do not populate `provider_at`, so the eligibility rule rejects those targets even if the UI exposes the action. Account/version-specific reaction rules, target timestamp handling and the full reaction model must be validated and completed before enabling this feature broadly.

## 16. The API

Paths below are API paths. By default the frontend calls them through its `/api` proxy, for example `/api/inbox/conversations` in the browser; `VITE_API_URL` can override that base. Authentication uses the application's existing session cookie.

### 16.1 Inbox endpoints

| Method/path | Request/pagination | Result and important behavior |
| --- | --- | --- |
| `GET /inbox/conversations` | `q` ≤ 200 characters; `unread`; optional cursor; `limit` default 50, max 100 | Active-scope metadata, preview, flags, next cursor; can return metadata when history is unavailable |
| `POST /inbox/conversations` | `{ "contact_id": 123 }` | Start/reuse a shared-contact conversation; does not open the 24-hour window |
| `GET /inbox/conversations/{cid}/messages` | `before_seq` ≥ 1; limit default 50, max 100 | Ascending page of latest eligible keys, hydrated content/events/media/quotes, conversation, `before_seq`, `through_seq`, revision |
| `GET /inbox/conversations/{cid}/changes` | `after_revision` ≥ 0; limit default 100, max 200 | Changed bubbles and conversation metadata; `reset` or `has_more` |
| `POST /inbox/conversations/{cid}/read` | `{ "through_seq": 12 }`, nonnegative | Advance shared watermark, recount unread, coalesce provider-read work |
| `POST /inbox/conversations/{cid}/messages` | Typed send body + required `Idempotency-Key` | 202 with stable `message_id` and current intent state |
| `POST /inbox/media?kind=image` | Multipart `file` | 201 with READY private asset UUID; feature-gated |
| `GET /inbox/media/{asset_id}` | Asset UUID | Scoped authenticated file response |
| `POST /inbox/media/{asset_id}/retry` | Failed incoming asset UUID | 202, reset/requeue media work and publish revision |

Conversation list cursors encode WABA, number, last activity and conversation ID. They are scope-validated and use descending `(last_activity_at, id)` keyset pagination. Search escapes SQL wildcard characters and matches profile name, phone and linked contact name. It is not full-text message search. Activity changes can move rows between list pages; the client reconciles by ID.

Message pagination uses the PostgreSQL sequence, not a ClickHouse offset. Only projected keys are visible. Expired/missing content returns a readable unavailable placeholder; database keys can outlive the content. Main hydration failures return 503; quote hydration has additional reads outside that initial error wrapper, so not every downstream failure is yet normalized identically.

A representative text submission is:

```http
POST /inbox/conversations/<conversation-id>/messages
Content-Type: application/json
Idempotency-Key: <unique-client-request-key>
Cookie: <application session cookie>

{"type":"text","text":"Thanks, we received your request.","reply_to":"<optional-message-id>"}
```

`reply_to` may be omitted. Do not replace a key when retrying an uncertain HTTP submission. Templates use `type: "template"`, `template_id` and validated `variables`; attachments use their kind plus `asset_id` and an allowed caption; reactions use `type: "reaction"`, `reply_to` and `emoji`.

### 16.2 Webhook and operator endpoints

| Method/path | Protection | Behavior |
| --- | --- | --- |
| `GET /webhooks/whatsapp` | Verify-token handshake | Return provider challenge |
| `POST /webhooks/whatsapp` | HMAC + size bound + trusted scope | 200 only after confirmed broker publication |
| `GET /webhooks/events` | Login + Manage WhatsApp | Retained receipt metadata/progress; optional state filter, default 50/max 100, UUID cursor |
| `GET /webhooks/events/{receipt_id}` | Login + Manage WhatsApp | Receipt + `body_base64`; 410 if raw expired |
| `POST /webhooks/events/{receipt_id}/replay` | Login + Manage WhatsApp | 202; clear element progress, reset attempts, record last actor and upsert replay job |

Operator receipt access intentionally includes retained scopes beyond the currently connected business. It is broader than ordinary inbox access. Receipt pagination sorts UUID descending; it is not a chronological timestamp cursor.

Replay reprocesses the archived delivery under its captured scope. It is not an outgoing-send retry endpoint. Scoped keys and attempt correlation prevent a replay from intentionally creating a second automatic send/bubble. Quarantined work may become processable after a code/data correction. `replayed_by` stores only the latest actor, so a complete append-only operator audit is still missing.

### 16.3 Error vocabulary

| HTTP status | Typical inbox meaning |
| --- | --- |
| 401 | Missing login, or invalid webhook signature |
| 403 | Missing operator permission, or failed handshake token |
| 404 | Unknown/foreign conversation or asset; missing contact/receipt |
| 409 | Disabled feature, closed window, suppression, body/key conflict, unusable asset or retry state |
| 410 | Expired raw archive or attachment |
| 413 | Webhook or media request too large |
| 422 | Invalid body, cursor, key, quote, asset parameters or media validation |
| 429 | Upload slots busy; shared sender unavailable for a synchronous test |
| 503 | Broker confirmation failure, unavailable history/file, incomplete staging or missing required configuration |

This is a guide to explicit handlers; it is not a claim that every unexpected dependency exception has a normalized public error. The remaining-work section includes that audit.

## 17. The frontend

### 17.1 Conversation list and thread

`/dashboard/inbox` is linked in the dashboard navigation and supports the existing mail shortcut. The desktop layout has list/thread panes; mobile uses a back action between them. Users can search, filter unread, page conversations, start a contact conversation and load earlier messages.

The initial thread page is 50 messages, with additional sequence-based pages. Incoming/outgoing styles, readable unsupported placeholders, media controls/downloads, quote labels, status indicators and shared unread badges are rendered from hydrated API results. React escapes text rather than injecting provider HTML.

Starting a conversation currently offers only the first 100 shared contacts. Template selection initially fetches the first 200 approved templates. Those selectors do not implement complete server-side search/pagination, and initial selector fetch errors can be silently ignored. Loaded thread history accumulates in browser memory without virtualization or a fixed cap.

### 17.2 Composer

When enabled, the composer supports text in the local service window, approved-template fallback, an attachment picker, quoted replies and the gated reaction action. Server-side validation remains authoritative even when a control looks available.

Text drafts and pending request/key pairs live in component `useRef` maps by conversation. Network retry reuses the frozen request/key and prevents editing that pending submission until retry/discard. Quote/template/asset selections are not all preserved consistently when changing conversations, and a reload loses these maps.

UNKNOWN text messages offer an explicit duplicate-risk confirmation before making a separate resend request. Media retry only works for the failed incoming-download state accepted by the server; the current generic failed-media action needs clearer UI eligibility. Detailed nested provider errors are not consistently surfaced.

### 17.3 Live updates and revision recovery

`WS /inbox/live` uses the existing HTTP-only session cookie. The handshake
checks Origin and account access; active sockets recheck JWT expiry, account
existence, and the connected WABA/number every 15 seconds.

`changed()` publishes a PostgreSQL notification in the same transaction as
the conversation revision. Each API process has one dedicated LISTEN
connection and fans out invalidations only to sockets in that WABA/number.
Notifications contain no message content. A bounded queue coalesces bursts;
the durable revision feed supplies the actual changed bubbles.

| Concern | Behavior |
| --- | --- |
| New messages, statuses, media, reactions, shared read | Socket invalidation refreshes the list and selected thread |
| Initial connection / reconnect | `ready` triggers reconciliation using the saved revision |
| Backlog | Drain `has_more` pages in bounded passes; reset to a fresh page if the cursor expired |
| Live transport | Heartbeats every 15 seconds; browser reconnects with backoff up to 30 seconds plus jitter |
| Hidden / offline tab | Close the socket; reconnect and reconcile on return |
| WebSocket unavailable | List/thread HTTP fallback at 10/3 seconds, backing off on failures |
| Healthy connection | 60-second HTTP sweep catches changes outside the notification path |
| Shared mark-read | Visible selected thread near the bottom, with a 250 ms settling delay |

Sending still uses the idempotent HTTP POST endpoint. WhatsApp delivery uses
Meta HTTP APIs and webhooks; the WebSocket is between the browser and OpenPing.
The UI shows Live, Connecting, Reconnecting, or Offline. Mark-read still uses
visibility/bottom heuristics rather than exact per-bubble viewport observation.

Vite forwards WebSocket upgrades under `/api`. Production app proxies must
forward `/api/inbox/live` to backend `/inbox/live` with upgrade support and
preserve the session cookie. Set `FRONTEND_URL` or explicit `CORS_ORIGINS` for
a separate frontend origin. The webhook-only Caddy hostname intentionally
exposes neither the inbox HTTP API nor this socket. PostgreSQL LISTEN requires
a session connection, not a transaction-pooled connection.

Transport checks: `api/tests/inbox/test_inbox_websocket.py` uses a fresh
`openping_tests_ws_*` database; `pnpm --dir frontend test:inbox-live` covers
browser connection, heartbeat, visibility, and reconnect behavior.

### 17.4 Recovery screen

`/dashboard/inbox/events` lists receipts with state filtering, manual refresh and load-more. Inspection decodes the Base64 body with `TextDecoder`, pretty-prints JSON where possible and safely displays raw text otherwise. Replay calls the authorized operator API.

This screen is not a complete failed-job/send-attempt console: it does not automatically poll all job families, provide stage cancellation, maintain a full replay history or sort by receipt timestamp. Authorization is enforced on the API regardless of what the UI shows.

## 18. Workers, claims and recovery

### 18.1 Processes and loops

API lifespan starts four top-level background tasks: broadcast consumer, contact-import consumer, webhook consumer and inbox scheduler. The inbox scheduler creates these child loops per API process:

| Loop | Work |
| --- | --- |
| One send loop | `send` jobs; per-number coordination required |
| One combined control loop | `read`, `replay`, `stage`, `correlate` jobs |
| Two media loops | Incoming retrieval; sleep while media is disabled |
| One maintenance loop | Bounded cleanup, then broadcast route backfill, approximately every 60 seconds |

Webhook ingress uses RabbitMQ prefetch 500, consumed as batches. These are bounded local concurrency defaults, not a cluster-wide four-delivery/two-media limit.

### 18.2 PostgreSQL job claims

The claim query chooses the earliest due PENDING or expired RUNNING job with `FOR UPDATE SKIP LOCKED`, increments attempts/generation, sets RUNNING and moves `due_at` five minutes ahead. The claim commits before running the operation.

Completion uses a compare-and-set on job ID, generation and RUNNING state. A stale worker cannot mark a newly claimed job done. An explicit retry/read/replay upsert increments generation to invalidate an earlier finish. The job table is unique on `(kind, reference)`.

Inbox jobs currently have no lease heartbeat. Generation protection on job completion is not proof that every external operation or asset metadata write is fully fenced after a job exceeds five minutes. Broadcast leases have a separate heartbeat/generation mechanism. Multi-process and long-transfer fencing need further fault testing.

### 18.3 Deferral, retry and restart

Worked loops wait about 50 ms; idle loops wait about 500 ms. Disabled media loops sleep one second. A send/stage operation returning unfinished is deferred by 100 ms; ordinary unfinished work uses exponential delay, whose current formula tops out at 256 seconds.

Most nonpermanent job exceptions retry while attempts are below ten. Send/stage bookkeeping failures can continue retrying beyond ten; this is not permission for a second ambiguous provider send. Permanent send preparation failures become FAILED if no attempt exists, or UNKNOWN if an attempt already exists. Non-retryable media failures become FAILED on the asset and publish a revision.

Unmatched-status correlation can quarantine its receipt after repeated misses while retaining the unresolved raw reference. A newly learned provider route can rearm correlation later. Maintenance failure in cleanup can skip backfill for that pass because they run sequentially inside one maintenance try block.

| Interruption point | Recovery behavior |
| --- | --- |
| Before confirmed webhook publication | Endpoint has not promised durable processing; provider retry remains necessary |
| After confirmation, before archive | Persistent broker delivery remains available |
| After archive, before receipt/progress commit | Archive can be written again under the same receipt; retry resumes |
| After inbound content, before projection commit | Stable scoped IDs prevent an extra logical bubble |
| After one batch element commits | Progress skips done elements while other elements retry |
| After send reservation, before content | STAGING; same-key client retry needed if content is missing |
| After outgoing content, before projection | Stage repair can queue the retained request |
| After committed attempt, before known outcome | UNKNOWN recovery; no automatic resend |
| After private file commit, before READY commit | Retry can recover; orphan cleanup handles unreferenced objects |
| During claimed PostgreSQL job | Reclaim after lease deadline; generation guards finish |

These are the intended implemented boundaries. They do not replace testing actual process kills, storage failures and multi-process timing across every boundary.

## 19. Retention and deletion

### 19.1 Policy and mechanisms

| Data | Current policy/mechanism | Important boundary |
| --- | --- | --- |
| `inbox_content`, `inbox_events`, `inbox_template_usage` | ClickHouse 13-calendar-month TTL from each row's creation time | Physical deletion is asynchronous; readers also bound content age |
| Message keys | Mark expired after 13 calendar months; retain rows | Tombstones prevent old provider IDs from creating new bubbles on replay |
| Linked attachment bytes | Delete after asset retention anchor exceeds 13 calendar months; mark EXPIRED | Normal outgoing linking refreshes anchor; lifecycle races need tests |
| Unlinked uploads | Delete after one day | Prevent abandoned uploads remaining for 13 months |
| Completed raw archive | Eligible seven days after `completed_at`, with reference protection | No unconditional raw-table TTL |
| RETRY/QUARANTINED raw archive | Retain while unresolved | Needs an operational aged-data review policy |
| Change feed | Delete rows older than seven days | Old clients need reset/refetch |
| DONE jobs | Delete eligible rows older than seven days by `due_at` | Failed/pending jobs survive |
| Provider routes | Delete after 13 calendar months | Minimal message-key tombstones remain |
| Orphan private files | Delete objects older than one day with no asset row | Bounded scan currently lacks a continuation cursor |

Content retention uses the inbound receipt/local outbound creation anchor, not an untrusted future provider timestamp. Event TTL is anchored to each event, so a late event can outlive the original content. PostgreSQL expiration and file cleanup run in bounded maintenance passes, not a single giant delete transaction.

### 19.2 Raw receipt protection

```mermaid
flowchart TD
    R[Consider retained raw receipt] --> C{COMPLETE and completed over 7 days ago?}
    C -->|No| K[Keep raw bytes]
    C -->|Yes| J{Referenced by non-DONE receipt job?}
    J -->|Yes| K
    J -->|No| P{Unresolved pending status references it?}
    P -->|Yes| K
    P -->|No| D[Delete ClickHouse archive with mutation confirmation]
    D --> E[Mark PostgreSQL archive_expired and commit]
```

Cleanup locks candidate receipts with skip-locked semantics. If a raw delete fails, it must not commit a successful-expiry marker. Retained receipt metadata/progress can still be listed after raw bytes expire, while inspection/replay returns 410. Old broker deliveries for complete/expired receipts must not recreate purged raw bodies.

### 19.3 Bounded cleanup and remaining lifecycle work

Each pass considers up to 200 message keys, 100 assets, 100 eligible raw receipts, 1,000 changes, 1,000 done jobs and 1,000 routes. The orphan scan checks at most the first 500 directory entries; without a scan cursor, a large directory can repeatedly hide later orphans.

Cleanup does not currently emit conversation revisions for key/asset expiration. An already loaded bubble can therefore show its old content/state until it is rehydrated; the download endpoint still enforces EXPIRED. Expiration refresh needs explicit coverage alongside receipt/media-completion refresh.

Minimal keys, idempotency hashes, attempts, conversations, receipt metadata, consent clocks and resolved pending statuses do not all have a complete deletion/compaction policy. Their growth and personal-data footprint require explicit decisions. The system has no complete conversation-erasure endpoint or defined backup erasure workflow. A 13-month TTL is not an immediate legal-erasure guarantee, and retained raw unresolved work can include customer content beyond the normal message window.

Do not delete unresolved raw data merely to make a cleanup metric look good. Resolve, explicitly archive under an agreed policy, or close the work through an auditable operator action first.

## 20. Permissions and failure behavior

### 20.1 Access boundaries

Ordinary inbox/list/thread/read/send/media endpoints require login, but do not require a separate inbox-specific role or send permission. That implements the agreed shared inbox for all logged-in users. Administrative raw inspection/replay requires **Manage WhatsApp**, with the existing administrator permission behavior.

Conversation and media endpoints validate the active WABA/number. Local quotes must belong to the same conversation. Inbound messages/statuses must match the trusted intake scope, and callback targets must match their stored scope/attempt. Broadcast-name exposure additionally respects the campaign owner.

Raw operator access is intentionally more powerful and can expose customer content from retained earlier scopes. It needs careful role assignment and a fuller audit trail. Current controls do not implement per-team queues, private notes, granular send approval or per-agent thread visibility.

### 20.2 Dependency failure matrix

| Failure | Current effect |
| --- | --- |
| PostgreSQL unavailable | Scope resolution, read/write APIs, job claims and send coordination fail; no claim of broker-only intake independence |
| RabbitMQ unavailable/full/uncertain confirm | Webhook intake returns explicit 503 for publication failures; no acknowledged in-memory-only fallback |
| ClickHouse unavailable during receive | Confirmed ingress remains queued/retried; content is not projected before its write confirms |
| ClickHouse unavailable during conversation list | Return PostgreSQL metadata with `content_unavailable`; previews may be absent |
| ClickHouse unavailable during main thread hydration | Explicit 503 rather than pretending the thread is empty |
| ClickHouse unavailable during reply staging | Incomplete STAGING can be retried with the same key; no invented content |
| ClickHouse unavailable after a provider request | Committed attempt protects against automatic resend; outcome recording/recovery waits |
| Private volume unavailable/missing object | Upload/retrieval fails or file download returns 503; metadata alone cannot restore lost bytes |
| Invalid/expired provider token | Local UI/health can work while provider operations fail; requires credential correction |
| Malformed batch element | Quarantine that element; preserve successful neighbors and raw bytes |
| Connection changes | Ordinary access hides old scope; original-scope media cannot silently use the new business credentials |

Secrets are not intentionally included in broker envelopes or public media URLs. Full raw delivery/content/error storage still contains customer information. Authentication and a private volume are access controls, not at-rest encryption or a complete privacy/backup policy.

## 21. Configuration, startup and operations

### 21.1 Configuration reference

See [the API environment example](../api/.env.example) and [settings](../api/modules/environment_variable_settings/settings.py). Relevant configuration is:

| Setting | Default/example | Purpose |
| --- | --- | --- |
| `DATABASE_URL` | PostgreSQL async URL | Operational records, locks and durable jobs |
| `CLICKHOUSE_URL` | ClickHouse HTTP URL | Content/events/raw/history; Compose overrides service hostname |
| `RABBITMQ_URL` | AMQP URL | Durable ingress and existing broadcast/import transport |
| `META_CREDENTIALS_SOURCE` | `auto` | Select environment or connected database credentials; `environment` and `database` are explicit modes |
| `META_WABA_ID`, `META_PHONE_NUMBER_ID` | Account-specific | Environment-mode business scope |
| `META_ACCESS_TOKEN` | Secret | Provider operations in environment mode |
| `META_APP_SECRET` | Secret | Signed webhook verification |
| `META_WEBHOOK_VERIFY_TOKEN` | Secret | Subscription handshake |
| `META_GRAPH_VERSION` | `v21.0` | Implemented Graph version; validate before changing |
| `INBOX_CONTACT_ACTOR_ID` | Unset | Existing user to attribute auto-created contacts in environment mode; without it, environment-mode senders are not linked to contacts |
| `INBOX_REPLIES_ENABLED` | `false` | Enable accepting/dispatching inbox reply work |
| `INBOX_MEDIA_ENABLED` | `false` | Enable new upload and incoming media-worker processing |
| `INBOX_REACTIONS_ENABLED` | `false` | Additional outgoing-reaction gate |
| `INBOX_MEDIA_DIR` | `data/inbox-media`; Compose `/private-media` | Private object root shared by API/worker processes |
| `INBOX_BROADCAST_SLICE_SECONDS` | `1` | Target used to derive normal campaign slice size |
| `WEBHOOK_MAX_BYTES` | `4194304` | Maximum signed POST body |
| `WEBHOOK_QUEUE_MAX_BYTES` | `1073741824` | Declared ingress queue capacity |
| `BROADCAST_RATE_LIMIT`, `BROADCAST_CONCURRENCY` | `0` | Existing optional caps for sender pacing/concurrency |
| `VITE_API_URL` | `/api` | Frontend build-time API base; defaults to the same-origin proxy |
| Session/JWT/cookie/origin settings | Deployment-specific | Existing authentication and browser API access |

Settings are loaded by the application process; environment-file edits need a process/container recreation to take effect. RabbitMQ queue properties are declarations: changing a configured capacity/type does not imply an existing differently declared queue will be transparently migrated.

`DEFAULT_COUNTRY_CODE` is relevant to contact import, not permission to invent a number for a phone-less webhook sender. The existing MM Lite setting belongs to the provider/broadcast integration; it is not evidence of a complete inbox capability/pricing engine.

### 21.2 Startup and additive schema changes

The normal startup sequence is:

1. Register SQLModel tables and run PostgreSQL initialization under the existing boot advisory lock. Missing inbox tables are created; existing tables receive additive changes, including broadcast lease-generation coordination.
2. Initialize existing and inbox ClickHouse tables without deleting broadcast history. Failure is logged and does not fail the whole API startup.
3. Load/validate the selected WhatsApp connection and perform existing sender-number backfill.
4. Start broadcast, import, inbox and webhook tasks.
5. Serve the API and frontend; maintenance handles incremental route backfill and retention.

This is the repository's startup schema workflow, not a newly introduced independently versioned migration service. Review backups/schema changes before production rollout. Preservation of broadcast history is a required regression boundary.

Development uses [docker-compose.yml](../docker-compose.yml). Webhook deployment uses [deployment/compose.webhook.yml](../deployment/compose.webhook.yml). Both mount the private `inbox_media` volume. The webhook deployment's existing public proxy policy still applies: the inbox belongs behind the authenticated application origin; publishing the webhook URL alone does not expose the full dashboard.

Typical local startup from the repository root:

```bash
docker compose up -d --build
docker compose ps
docker compose logs --tail=100 api
```

Starting services can validate credentials read-only, but does not authorize a live message exchange. Do not remove named volumes to “restart” the app: PostgreSQL, ClickHouse, broker backlog and media each carry durable state needed for recovery.

### 21.3 Rollout order

1. **Receive/view:** leave replies/media/reactions false. Configure a valid signed subscription, durable broker, database/history and running consumers. Verify one signed inbound, duplicate handling and shared read behavior.
2. **Replies:** after sender-coordination/recovery checks and a separately authorized account exchange, enable replies. Verify text in-window, approved template outside-window, quotes, callback ordering and UNKNOWN handling.
3. **Media:** verify shared-volume persistence, backup/restore, disk headroom, codec tooling and authenticated access before enabling media. Pending incoming media can then be processed.
4. **Reactions:** keep disabled until the version-specific contract and the known target/model gaps are addressed and verified.

The milestones describe rollout gates, not proof that all acceptance work is complete merely because the modules exist.

### 21.4 Health and useful operational observations

`/health` confirms the API process answers. `/health/analytics` returns an explicit ClickHouse status in a 200 response; an HTTP 200 alone is not proof that history is reachable. The dashboard returning HTML also does not prove login, provider credentials or background processing works.

For read-only troubleshooting, inspect the following without manually resetting attempts or replaying production data:

- RabbitMQ ready/unacknowledged deliveries, consumer count, reject/confirm failures and disk capacity.
- Receipt state counts, oldest unresolved receipt and per-element reasons.
- Jobs by kind/state/due time, oldest STAGING/IN_FLIGHT intent, and job generations.
- ClickHouse availability, insert/query latency, table growth and TTL/delete backlog.
- Asset state counts, private-volume capacity, missing-file errors and failed media validations.
- Number budgets/throttle deadlines, campaign slice progress and interactive latency.

For example, this PostgreSQL query counts scheduled work without changing it:

```sql
SELECT kind, state, count(*) AS jobs, min(due_at) AS earliest_due
FROM inbox_jobs
GROUP BY kind, state
ORDER BY kind, state;
```

There is not yet a complete metrics/alerts package or job administration screen for these observations. API logs use error categories in several paths, while retained content/events contain more detail.

### 21.5 Last local startup evidence

On 20 October 2026 the local five-service Compose stack was started successfully. API health, analytics health, frontend home/inbox route and frontend API proxy answered successfully; unauthenticated inbox API access returned 401. The ingress consumer was active, its queue empty, and `ffprobe` was installed.

That startup also reported **Meta error 190: invalid/expired access token** for the environment-selected credentials. Therefore that check establishes local service availability, not a working live provider exchange. Repair/revalidate the intended account credentials before live verification. This dated observation may change after configuration is corrected; no credential values are recorded here.

Later the same day the token was replaced (another short-lived user token, not a System User token) and the API recreated: startup validation passed and the live exchange in [22.4](#224-live-account-exchange-20-october-2026) followed. A temporary token expires within hours; production needs a non-expiring System User token.

## 22. What has actually been tested

### 22.1 Retained automated evidence

The reports are retained alongside the earlier rollout notes:

| Artifact | Evidence |
| --- | --- |
| [52 inbox assertions](Messaging/verification/inbox-checks-2026-10-20.json) | Each named assertion and pass result |
| [Regression/frontend/Compose summary](Messaging/verification/inbox-validation-2026-10-20.json) | 15 passing regression suites; 38 broadcast-consumer assertions; frontend build, TypeScript and inbox ESLint; both Compose configurations |
| [Mixed workload smoke report](Messaging/verification/inbox-smoke-2026-10-20.json) | Measured synthetic campaign, interactive/query/confirmation timings, sampled backlog and Python RSS |

Inbox checks use isolated PostgreSQL, ClickHouse and RabbitMQ, temporary private media and mocked/blocked Meta calls. They cover:

- Signed acceptance, byte preservation, broker failure, duplicate/restarted delivery and one visible bubble/unread increment.
- Partial malformed batches, existing contact-name preservation, new contact provenance, opaque senders, invalid future time and foreign scope.
- Shared monotonic read behavior and later-arrival protection.
- Required/concurrent idempotency keys, body conflicts, concurrent dispatch and a single automatic provider request.
- Early READ, later SENT, reverse-ID correlation, existing-bubble revisions and retry-attempt correlation.
- Closed-window text rejection, approved-template fallback, dispatch-time recheck, eligible definite retries and UNKNOWN recovery without resending.
- Bounded private upload/download, MIME spoof rejection, incoming streaming, checksum failures/retry and media revision refresh.
- Reaction target refresh, suppression ordering, connection changes, replay deduplication, scoped broadcast context/private campaign metadata.
- Stale campaign generation protection, processed raw cleanup, expired-message tombstones and explicit history-unavailable responses.

The regression suites cover contact parsing/sharing, templates/payload mapping, broadcasts/APIs/consumer recovery, media, pacing, duplicate sends, webhook reliability/logging, connection handling and ClickHouse schema preservation. The frontend evidence is build/type/lint validation, not a full real-browser end-to-end accessibility/device suite.

### 22.2 The measured smoke workload

The retained run used a 1,000-recipient synthetic campaign, a 10 ms mocked provider response and eight interleaved chat requests:

| Measurement | Recorded result |
| --- | --- |
| Campaign calls | 1,000; zero duplicate campaign calls |
| Elapsed run | 18.11 seconds |
| Interactive dispatch | 8 samples; p50 819.95 ms; p95/max 1,318.74 ms |
| List/thread queries | 16 samples; p50 30.77 ms; p95/max 54.48 ms |
| Broker confirmations | 20 samples; p50 1.46 ms; p95/max 17.94 ms |
| Maximum sampled webhook backlog | 20 |
| Remaining send jobs at finish | 0 |
| Peak Python-process RSS | 123.54 MiB |
| Configured concurrency boundaries | Webhook prefetch 500 (batches); two media workers; 72-message normal broadcast slice |
| Production capacity validated | **False** |

These small sample counts, mocked latency and Python-only memory figure must remain attached to the results. They exclude browser polling delay, real provider variance, and PostgreSQL/ClickHouse/RabbitMQ memory. They do not demonstrate 1,000/s sends, 3,300 events/s ingestion, six-million-recipient mixed operation or 500 simultaneous agents.

### 22.3 Reproducing isolated checks

The harnesses enforce specific test database names and deliberately reset those test tables. Prepare the isolated databases/services first; do not substitute operational data. From the repository root, with the API environment installed:

```bash
DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests_inbox \
  PYTHONPATH=api api/.venv/bin/python -m tests.inbox.test_inbox
DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests_inbox_load \
  PYTHONPATH=api api/.venv/bin/python -m benchmarks.benchmark_inbox --contacts 1000
```

See [test_inbox.py](../api/tests/inbox/test_inbox.py) and [benchmark_inbox.py](../api/benchmarks/benchmark_inbox.py) for isolation, dependency setup and report behavior. Increase dataset size only with measured resource budgets and preserve machine/service configuration with results. The checks above were run for the implementation; this documentation update does not claim a new runtime test run.

### 22.4 Live account exchange (20 October 2026)

Run against the development Compose stack with `META_CREDENTIALS_SOURCE=environment`, Graph `v25.0`, Meta's test business number (`+1 555-629-5575`) and one consenting tester phone. The public callback was ngrok → [dev_webhook_relay.py](../api/scripts/dev_webhook_relay.py) → API, which exposes only `/webhooks/whatsapp`.

| Check | Result |
| --- | --- |
| Verify handshake through the public URL | 200 with the configured token; 403 with a wrong token |
| Unsigned/badly signed POST | 401 |
| Same signed bytes posted twice | Two receipts, one conversation, one bubble, unread 1 |
| Real inbound: 5 texts (4 within ~5 s) and 1 JPEG | Six receipts `COMPLETE`, sequences 1–6 in arrival order, no quarantine |
| Contact association | Linked to the existing shared contact; no duplicate contact |
| Shared read | Watermark advanced to 6, unread 0; provider read acknowledgement jobs `DONE` on first attempt |
| Image while `INBOX_MEDIA_ENABLED=false` | Message visible, asset `PENDING` ("Attachment: pending" in the UI) |
| Enable media + recreate API | Pending asset downloaded on first attempt: `READY`, 211,629 bytes, valid 1280×720 JPEG; `media` revision published so the open thread re-renders the image |
| Download | 401 without login; 200 `image/jpeg` directly and through the frontend `/api` proxy |
| Enable replies; quoted text reply to the image | 202 `QUEUED` → `IN_FLIGHT` → `ACCEPTED` → `DELIVERED` within ~6 s; payload carried `context.message_id` of the quoted wamid |
| Same `Idempotency-Key` resubmitted / key omitted | Same `message_id`, still one send attempt / 422 |
| Outgoing image: text bytes named `.png` | 422 at upload |
| Outgoing image: 16-bit RGB PNG (before fix) | Upload 201, Meta `ACCEPTED`, then failure callback `131053 Media upload error` ("supported are … 8 bit/channels"); bubble `FAILED` |
| Outgoing image: same 16-bit PNG (after fix) | 422 "PNG images must be 8-bit RGB or RGBA for WhatsApp" before any provider call |
| Outgoing image: 8-bit RGB PNG with caption | 201 upload → `QUEUED` → `IN_FLIGHT` → `ACCEPTED` → `DELIVERED` within ~6 s |
| `INBOX_CONTACT_ACTOR_ID=41` + recreate; signed inbound from a sender first seen without an actor | Existing unlinked conversation linked to a new contact created by user 41 |
| Closed window (local `last_inbound_at` set 25 h back, restored afterwards) | Conversation `can_reply=false`; free text 409 "The 24-hour reply window is closed. Choose an approved template." |
| Template with missing header/button values (before fix) | 422, but a `STAGING` intent and spinning stage job remained and blocked every later reply in the conversation |
| Same request (after fix) | 422 with no reservation; zero `STAGING` intents |
| Approved utility template `openping_test_order_update` with header, body and URL-button values | `ACCEPTED` → `DELIVERED`; rendered bubble text shows filled variables |
| Stage job orphaned by an API hot reload | Reclaimed after its five-minute claim expired and finished `DONE` |

The closed window was simulated locally because the tester's real window was open; this exercises OpenPing's gate and the template path, not Meta's own outside-window rejection of free text (error 131047), which needs a number with no inbound for 24 hours.

A read job for a synthetic (never-existing) wamid failed permanently with a Meta error once the token was valid; that is the expected definite-rejection path, not a defect.

Not exercised live: Meta's own outside-window enforcement, outgoing audio/video/document/sticker, reactions, UNKNOWN recovery, restart during a send, and any capacity target.

Fixed during this pass: a broadcast paused mid-chunk recorded contacts stopped by the pre-dispatch lease fence as `UNKNOWN`, so Resume skipped them although nothing was sent; they are now requeued for retry. `test_inbox.py` and `test_broadcast_consumer.py` now pin the database credential source so a developer `api/.env` in environment mode cannot change their scope. Outgoing PNG uploads are now rejected unless they are 8-bit RGB/RGBA (Meta's stated image rule), instead of failing only after a provider send; incoming media is not subject to this rule. Outgoing JPEG uploads are checked the same way: the marker segments are walked to the frame header, which must declare 8-bit precision and 3 components, so CMYK, grayscale and 12-bit JPEGs get a 422 before any send. Real baseline, progressive, large-APP-segment and phone-camera JPEGs were accepted by the running API; CMYK and grayscale were rejected. Grayscale is rejected because Meta's stated rule lists only RGB/RGBA. All 17 regression suites and 54 inbox checks pass after these fixes.

## 23. Where the code is

| Responsibility | Source |
| --- | --- |
| Operational records, indexes and uniqueness | [inbox/model.py](../api/modules/inbox/model.py) |
| Scope, identity, contact association, projection and revision helpers | [inbox/service.py](../api/modules/inbox/service.py) |
| ClickHouse inbox content/event/archive access | [inbox/storage.py](../api/modules/inbox/storage.py) |
| ClickHouse schema including existing broadcasts | [analytics/clickhouse.py](../api/modules/analytics/clickhouse.py) |
| Required-key staging, dispatch, attempts, callback correlation | [inbox/sender.py](../api/modules/inbox/sender.py) |
| Shared sender turn, slot reservations and blocks | [inbox/coordinator.py](../api/modules/inbox/coordinator.py) |
| PostgreSQL scheduling, read acknowledgements, repair and cleanup | [inbox/worker.py](../api/modules/inbox/worker.py) |
| Private file storage, upload/download, media validation/retrieval | [inbox/media.py](../api/modules/inbox/media.py) |
| Multipart parsing admission and byte bounds | [inbox/upload_guard.py](../api/modules/inbox/upload_guard.py) |
| Historical broadcast provider-ID indexing | [inbox/backfill.py](../api/modules/inbox/backfill.py) |
| Inbox API and history hydration | [inbox/route.py](../api/modules/inbox/route.py) |
| WebSocket delivery across workers | [inbox/realtime.py](../api/modules/inbox/realtime.py), [browser connection](../frontend/src/lib/inbox-live.ts) |
| Signed webhook intake and publication | [webhooks/controller.py](../api/modules/webhooks/controller.py) |
| Archive-first, per-element receiver | [webhooks/worker.py](../api/modules/webhooks/worker.py) |
| Authorized raw inspection/replay | [webhooks/recovery.py](../api/modules/webhooks/recovery.py) |
| Provider HTTP client and Graph payloads | [whatsapp/client.py](../api/modules/whatsapp/client.py) |
| Connection resolution and environment mode | [whatsapp/connection.py](../api/modules/whatsapp/connection.py) |
| Broadcast slice scheduling/claim generations | [broadcasts/consumer.py](../api/modules/broadcasts/consumer.py) |
| Broadcast sender integration/fencing | [broadcasts/sender.py](../api/modules/broadcasts/sender.py) |
| Capability defaults and headroom | [broadcasts/pacing.py](../api/modules/broadcasts/pacing.py) |
| Shared local audience accounting | [broadcasts/allowance.py](../api/modules/broadcasts/allowance.py) |
| PostgreSQL startup schema lifecycle | [db/session.py](../api/modules/db/session.py) |
| API startup/background tasks/router wiring | [main.py](../api/main.py) |
| Settings and rollout gates | [settings.py](../api/modules/environment_variable_settings/settings.py), [.env.example](../api/.env.example) |
| Main inbox UI, local response types and request helper | [inbox/index.tsx](../frontend/src/routes/dashboard/inbox/index.tsx) |
| Operator receipt UI | [inbox/events.tsx](../frontend/src/routes/dashboard/inbox/events.tsx) |
| Shared browser API base URL | [api.ts](../frontend/src/lib/api.ts) |
| Dashboard navigation | [app-sidebar.tsx](../frontend/src/components/app-sidebar.tsx) |
| Development and webhook deployment volumes | [docker-compose.yml](../docker-compose.yml), [compose.webhook.yml](../deployment/compose.webhook.yml) |
| Integration checks and synthetic benchmark | [test_inbox.py](../api/tests/inbox/test_inbox.py), [benchmark_inbox.py](../api/benchmarks/benchmark_inbox.py) |

## 24. What remains to complete the inbox

The code covers the three milestone areas, but the following work prevents calling the inbox fully verified and operationally complete. Fixes below are identified from current implementation boundaries; they are not features silently assumed to exist.

### 24.1 First: make the intended account work and prove the live flow

- [x] Correct the invalid/expired environment credential observed at the last local startup, or select the intended database connection, then validate WABA/number/permissions. *(Done on Meta's test number with a short-lived token; a System User token is still needed for anything durable.)*
- [ ] Perform a **separately authorized** live inbound/reply exchange on the intended account and Graph version. Verify signature/subscription, text, outside-window approved template, exact callback fields/order, quotes, shared local read and provider read acknowledgement. *(Done on the test number, see [22.4](#224-live-account-exchange-20-october-2026): signature/subscription, text, quoted reply, approved template under a locally closed window, delivery, shared read and provider read acknowledgement. Meta's own 131047 rejection with a genuinely closed window and the intended production account remain.)*
- [ ] Verify incoming/outgoing supported media, private download after restart, caption/codec/size behavior and static stickers using that account. *(Incoming JPEG retrieval, authenticated download and outgoing PNG image with caption verified; other formats, restart persistence and stickers remain.)*
- [ ] Keep reactions disabled until their version-specific contract is verified and target/model gaps below are fixed.
- [ ] Enable rollout flags in receive → reply → media → reaction order with retained evidence and a rollback procedure. A healthy dashboard must not be treated as successful provider validation.

**Exit evidence:** retained account/version test results without secrets, real messages/receipts correlated once, restart evidence, and an explicit record of which features are enabled.

### 24.2 Finish staging, coordination and ambiguous-outcome recovery

- [ ] Provide an auditable resolution/cancellation path for STAGING intents whose content never arrived. *(Request validation failures no longer leave STAGING rows; crash-orphaned stages still need this.)* Prevent abandoned stages indefinitely blocking conversation FIFO while preserving same-key safety.
- [ ] Make stage repair perform the same asset ownership/retention bookkeeping as normal staging, and test expiry against incomplete/reused attachment references.
- [ ] Persist pending client request keys/bodies and complete drafts through reload/reconnect, or provide a server-backed recovery flow that lets users recover an uncertain submission safely.
- [ ] Test process kills and multiple API processes across every commit boundary, long pacing waits, broker confirmation uncertainty, file/metadata handoffs and five-minute job expiry. Add lease renewal/fencing where the evidence shows it is needed.
- [ ] Recheck active credentials/scope and rollout-state transitions at the final dispatch boundary, including a connection changed during a pacing wait. Decide whether to retain a separate exact final provider-request snapshot.
- [ ] Expand callback permutation tests across multiple attempts: old/new failures, early/late delivered/read, result-write outages, route learning and intent-versus-history summary consistency.
- [ ] Reconcile uncertain template acceptance and audience identities conservatively; document limits for external/portfolio activity. Add operator handling for account/template holds instead of assuming a complete automatic resume engine exists.
- [ ] Normalize dependency errors consistently, including quote hydration, PostgreSQL intake failures and incomplete staging. Make schema initialization recover after ClickHouse was unavailable during first startup.

**Exit evidence:** no automatic duplicate provider request after ambiguous outcomes, no invisible permanent FIFO blockage, consistent attempt/bubble state, and recovery proven under actual fault injection.

### 24.3 Complete identity, window, consent and reaction rules

- [ ] Define a verified allowlist of inbound user-interaction types that open/extend the window. Unknown future kinds should not gain permission accidentally.
- [ ] Reconcile verified phone/opaque aliases and identity changes without inventing numbers or merging unrelated customers.
- [ ] Align consent sender normalization, including leading `+`; define operator resolution for uncertain timestamp order while preserving manual suppression.
- [ ] Audit every webhook family and template handler for business-scope isolation, including reconnect/replay cases.
- [ ] Fix outgoing reaction eligibility for outgoing targets, establish a reliable timestamp basis, and validate provider rules for age, emoji/removal and target availability.
- [ ] Represent reactions by actor with removal/reordering semantics rather than a single latest payload. Decide whether reaction/system items should create their own unread bubbles.
- [ ] Keep animated stickers unsupported unless validation, limits, UI and account/version tests are implemented deliberately.

**Exit evidence:** scoped identity/rule tests, no window extension by unsupported types, no consent regression from reordered data, and tested reaction eligibility/state behavior.

### 24.4 Finish retained context and UI recovery

- [ ] Store immutable actual-sent snapshots for future broadcasts so quoted historical text can be exact. Preserve honest unavailable labels for older unsnapshotted sends.
- [ ] Expose route-backfill progress and verify its high-water/cursor behavior over large multi-scope retained history.
- [x] Reset expired revision cursors and drain `has_more` pages on catch-up.
- [ ] Expand real-browser reconnect/focus/read race coverage.
- [ ] Preserve text/template/quote/attachment drafts consistently; paginate/search contact and template selectors and surface fetch errors.
- [ ] Bound accumulated browser history and add virtualization where measured thread size requires it.
- [ ] Improve structured content/quotes, detailed provider-error display and media-retry eligibility. Verify mobile, keyboard, screen-reader and real-browser session/download behavior.
- [x] Add WebSocket invalidations backed by transactional PostgreSQL notifications across workers and durable-cursor catch-up.

**Exit evidence:** old bubbles refresh reliably after long offline periods, selectors cover the full dataset, uncertain sends can be recovered, and memory/accessibility behavior is measured.

### 24.5 Finish media, retention, audit and operational tooling

- [ ] Add an object-storage implementation before distributing API/workers across hosts with separate disks. Verify backup/restore of files and metadata together.
- [ ] Test concurrent cleanup/download/upload/retry and storage-outage races; publish expiration changes to open threads and add a continuation cursor for orphan scans. Validate long-media download/range behavior and disk-full admission.
- [ ] Add stronger document/container validation, malware inspection and global upload/storage quotas if required by the deployment's accepted file policy. Current prefix checks are not those features.
- [ ] Define minimal-tombstone, metadata-compaction, erasure and backup retention policies for keys, attempts, hashes, receipt metadata, consent and resolved pending statuses. Preserve deduplication and unresolved raw references while reducing retained personal data.
- [ ] Add aged unresolved-work review rather than automatically deleting quarantined evidence.
- [ ] Provide a job/attempt recovery console, queue-age and failure alerts, storage/TTL/backfill monitoring, and per-number latency/throttle visibility.
- [ ] Add append-only replay/operator audit entries with actor, time, reason and processing version; the latest `replayed_by` value is insufficient.

**Exit evidence:** restore/failure drills, predictable cleanup over a large directory/dataset, usable incident tooling and an agreed retention/erasure policy.

### 24.6 Measure the actual capacity gates

The specification's targets remain targets. The 1,000-contact smoke run does not close these items:

| Required measurement | Proposed gate/workload |
| --- | --- |
| Retained dataset | 10 million messages, 100,000 conversations, cross-month duplicates and hot-thread skew |
| Mixed campaign | Six-million-contact synthetic campaign with concurrent chat, callbacks, media and restart/replay |
| Ingress | 300 events/s baseline, 3,300/s stretch, realistic batches, 2× bursts and outage backlog drain |
| Agents/reads | 50 then 500 active agents; latest/deep list/thread p95 ≤ 500 ms under status/reconnect churn |
| Interactive reply latency | Eligible dispatch p95 ≤ 2 seconds during campaign work when capacity is available; report provider latency separately |
| Resource limits | Per-process and total PostgreSQL/ClickHouse/RabbitMQ/browser memory, CPU, WAL, disk, raw/content/event amplification and retention cost |
| Durability | Duplicate correctness and loss protection during storage/broker/API failure and recovery at the measured rate |

Measure before optimizing. Potential bottlenecks visible in the current design include per-element receipt progress writes, individual ClickHouse HTTP clients/inserts, frequent job deferrals and cumulative browser history. Tune batching, pooling, indexes, worker counts and admission only with durability/idempotency regression coverage. Publish the tested hardware, payload distribution, replication, queue depth, resource budget and failure conditions with every capacity claim.

### 24.7 Later product extensions

Assignment, open/resolved workflows, internal notes, labels, canned replies, bots, groups/calls and coexistence workflows are not implemented by this shared inbox. They are separate product decisions rather than evidence that the existing receive/send paths have been verified. Complete the durability, live-provider, lifecycle and operational gates above before expanding scope.

## 25. Status summary: not complete yet

**The inbox is not complete.** Core receive and reply paths work and were live-tested on 20 October 2026 on Meta's test number ([22.4](#224-live-account-exchange-20-october-2026)), but the items below are still untested, unfinished or unsafe for production. Details for each are in [section 24](#24-what-remains-to-complete-the-inbox).

### 25.1 Working and live-tested

- Signed webhook intake, duplicate delivery handling and per-element processing.
- Incoming text and image, in order, linked to shared contacts (including late linking).
- Shared unread/read watermark and provider read acknowledgement.
- Text replies, quoted replies, approved-template reply under a closed 24-hour window.
- Incoming image download and authenticated viewing; outgoing image with caption.
- Upload rejection of images Meta would fail (16-bit/non-RGB PNG; CMYK, grayscale, 12-bit JPEG).
- Request errors (for example missing template values) no longer leave a blocking `STAGING` reservation.

### 25.2 Needed before production use

- [ ] Replace the short-lived access token with a non-expiring System User token.
- [ ] Move from Meta's test number to the intended production account and Graph version, then repeat the [22.4](#224-live-account-exchange-20-october-2026) checks there.
- [ ] Replace the ngrok tunnel with a stable public HTTPS webhook endpoint.
- [ ] Record which rollout flags are enabled in each environment, with a rollback procedure.

### 25.3 Not yet tested live

- [ ] Meta's own outside-window rejection of free text (error 131047), using a number with no inbound for 24 hours.
- [ ] Outgoing audio, video, document and sticker messages.
- [ ] Incoming formats other than JPEG (PNG, audio, voice notes, video, documents, stickers).
- [ ] Media download after an API restart and after a volume backup/restore.
- [ ] UNKNOWN send outcome and its operator resend flow.
- [ ] Exact callback ordering across multiple attempts (early read, late sent, failures after retries).
- [ ] Reactions (`INBOX_REACTIONS_ENABLED` must stay off until verified).

### 25.4 Unfinished implementation

- [ ] Recovery/cancellation for `STAGING` intents left by a crash between reservation and content write; their repair job retries every 100 ms until a client retry.
- [ ] Stage repair does not repeat the media-link/retention update of normal staging.
- [ ] Reactions: target eligibility, per-actor model, removal semantics.
- [ ] Verified allowlist of inbound types that open the 24-hour window; phone/opaque identity reconciliation.
- [ ] JPEG/PNG checks cover outgoing images only; documents are signature-checked, with no malware scan or quotas.
- [ ] Media storage is a local volume (one host only); no object storage.
- [ ] No lease heartbeat for inbox jobs longer than five minutes.

### 25.5 Not yet tested for failures

- [ ] Process kills at every commit boundary, and multiple API processes competing for the same jobs and sender.
- [ ] RabbitMQ, ClickHouse, PostgreSQL and private-volume outages during receive and send.
- [ ] Disk-full, concurrent cleanup/download/upload races, and connection changes during a pacing wait.

### 25.6 Frontend gaps

- [ ] Drafts, pending submissions, quotes and attachment selections are lost on reload.
- [ ] Contact picker shows only the first 100 contacts, template picker the first 200; fetch errors can be silent.
- [x] Drain change-feed pages and reset clients behind expired revisions.
- [ ] Thread history grows in memory without a cap or virtualization.
- [ ] No real-browser, mobile, keyboard or screen-reader testing.
- [x] WebSocket push with reconnect, heartbeats, and HTTP fallback.

### 25.7 Operations, retention and audit

- [ ] Job/attempt recovery console, queue-age and failure alerts, per-number latency/throttle visibility.
- [ ] Append-only operator audit for replay and other raw-data access (only the latest `replayed_by` is kept).
- [ ] Erasure, backup-retention and compaction policy for keys, attempts, receipts and consent records.
- [ ] Review policy for old unresolved/quarantined raw data.
- [ ] Orphan-file scan continuation cursor; expiry changes are not pushed to open threads.

### 25.8 Capacity not measured

- [ ] 10 million retained messages and 100,000 conversations.
- [ ] Webhook ingestion at 300 events/s (baseline) and 3,300 events/s (stretch), with bursts and backlog drain.
- [ ] 50, then 500, active agents with list/thread p95 ≤ 500 ms.
- [ ] Interactive reply p95 ≤ 2 s during a six-million-contact campaign.
- [ ] Memory, CPU, disk and WAL budgets for PostgreSQL, ClickHouse, RabbitMQ and the browser.

Only the 1,000-contact mocked smoke run in [22.2](#222-the-measured-smoke-workload) exists today; it is not a capacity claim.
