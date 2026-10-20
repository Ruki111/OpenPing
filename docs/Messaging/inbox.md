# Inbox: two-way WhatsApp chat and implementation plan

This is the earlier product specification. For what is implemented now, database/storage details, data-flow diagrams and the remaining completion work, read [How the shared WhatsApp inbox works](../inbox.md). The baseline/status statement below describes the planning revision, not the current implementation inventory.

Updated **20 October 2026**, against repository baseline `ba521ba`. **Product scope approved; inbox not built.** Architecture choices, API shapes and acceptance targets below are proposed implementation requirements, not existing features or measured capacity. This revision replaces the 19 October PostgreSQL message-storage plan and the earlier note that inbox planning was on hold.

Read [how broadcasts work today](../broadcast.md) for the current implementation. The [webhook research](whatsapp-webhooks.md), [event catalog](whatsapp-webhook-event-types.md), [DLR guide](whatsapp-delivery-reports.md) and [incoming-message study](incoming-message-handling.md) provide background; their descriptions of old recipient tables and contact ownership are historical. [Research notes and sources](#research-notes-and-sources) distinguish freshly checked guidance from details still requiring verification.

## 1. Product scope

Build one shared inbox for the connected WhatsApp business number. Every logged-in user can view conversations and reply, following the previously approved access policy. An active inbox must not expose a different business connection's conversations after the connection changes.

| Capability | First version |
| --- | --- |
| Receive | Store text, media metadata, button/list responses, locations, contact cards, reactions, orders, system events and unknown types; render a suitable bubble or placeholder. |
| Reply | Text, image, audio, video, document, supported sticker, quoted reply, reaction and approved template. Gate each type on the pinned API version's verified contract. |
| Contacts | Link a shared contact by normalized phone; create a missing contact when a valid phone is known. Keep messages without a phone. |
| Delivery | Show queued, sending, accepted, sent, delivered, read, failed and unknown outcomes accurately. |
| Media | Download incoming files in background work, upload outgoing attachments, and serve private stored files through authenticated access. |
| Read state | Shared unread state across agents, with a separate best-effort request to mark an incoming WhatsApp message read. |
| Broadcast context | Show the original broadcast context when a customer's reply identifies it. Create a thread when someone replies or an agent starts one. |
| Recovery | Retain authenticated webhook deliveries for inspection and replay, including unsupported and malformed payloads. |

Assignment, open/resolved workflows, private notes, labels, canned responses, bots, calling, groups and WhatsApp Business app coexistence are later features. Preserve unfamiliar payloads so adding a handler later does not require losing the original event.

## 2. Current repository and required changes

| Area | Existing behavior | Inbox work required |
| --- | --- | --- |
| [Contacts](../../api/modules/contacts/model.py) | Shared globally; `created_by` is provenance. PostgreSQL computes `phone_digits`; database initialization enforces uniqueness. | Reuse this identity; never create owner-specific duplicates or overwrite an existing contact's name from a profile update. |
| [Connection](../../api/modules/whatsapp/model.py) | One deployment-wide WABA, phone number, credentials and `connected_by`. | Scope conversations, events and routes to the connection/WABA/phone. Multiple active connections remain future work. |
| [Webhooks](../../api/modules/webhooks/controller.py) | Verifies signatures, handles templates and STOP/START, writes status events directly to ClickHouse. Other inbound content has no chat history. | Durable acceptance, asynchronous processing, inbound storage, chat status routing and replay. |
| [ClickHouse](../../api/modules/analytics/clickhouse.py) | Append-only broadcast `message_events`; 13-month TTL by receive time. | Separate inbox content, event and raw-delivery tables with conversation query keys. |
| [Broadcasts](../../api/modules/broadcasts/model.py) | Uploaded audience plus `taken_through`, `in_flight` and `retry`; no `broadcast_recipients`. Callback data is `broadcast_id:contact_id`. | Inbox callback namespace and a reverse route index for replies referring to broadcast wamids. |
| [Workers](../../api/modules/broadcasts/consumer.py) | RabbitMQ per number, single active consumer, one whole broadcast run per job; PostgreSQL lease protects claims. | Bounded sender turns so chat replies get service during a large broadcast. |
| [Pacing](../../api/modules/broadcasts/pacing.py) | Per-process/per-number limiter, safe because only one broadcast sends on a number. | Coordinated budget for broadcast, chat and test sends across processes. |
| [Graph client](../../api/modules/whatsapp/client.py) | Template sends, media upload and pooled `_request`; Graph version defaults to `v21.0`. | Chat, read-ack and media-download helpers; verified version compatibility. |
| UI/lifecycle | No inbox route, models or worker. Consumers start in [main.py](../../api/main.py). | New API, navigation/thread, worker lifecycle, migrations and tests. |

Existing six-million-contact broadcast measurements do not establish inbox performance, mixed chat/broadcast capacity, or webhook replay throughput.

## 3. Meta contract and corrections to the earlier plan

### Receive messages and send replies

Customer messages and outgoing reports use the same `messages` subscription. Iterate every `entry`, `change`, `messages[]` and `statuses[]` item; both arrays can occur together. For ordinary message events, `entry.id` identifies the WABA and `metadata.phone_number_id` identifies our receiving number. Other event families need their own parsers. Meta's [official webhook examples](https://www.postman.com/meta/whatsapp-business-platform/documentation/wlk6lh4/whatsapp-cloud-api) show this envelope.

Send chat through `POST /{phone_number_id}/messages`. A quoted reply includes `context.message_id` for the original wamid. A successful response supplies the provider ID used in subsequent status reports. Sources: Meta's [Messages collection](https://www.postman.com/meta/whatsapp-business-platform/folder/13382743-ba8d099d-007e-4b52-b9f2-3cf3c60e4fbc), [text example](https://www.postman.com/meta/whatsapp-business-platform/request/8gvd47s/send-text-message) and [contextual reply](https://www.postman.com/meta/whatsapp-business-platform/request/6aeppv7/send-reply-to-document-message-by-url).

Proposed text-reply payload, with placeholder identifiers:

```json
{
  "messaging_product": "whatsapp",
  "to": "<customer_phone_digits>",
  "type": "text",
  "context": {"message_id": "<original_wamid>"},
  "text": {"body": "Yes, we have that size available.", "preview_url": false},
  "biz_opaque_callback_data": "inbox:v1:<conversation_uuid>:<message_uuid>:<attempt_uuid>"
}
```

The callback namespace is our proposed correlation format. Confirm it is accepted/echoed for each enabled type before relying on it. It is not a Meta idempotency key. Keep scoped wamid lookup for callbacks without it and for quoted replies.

### Customer service window, suppression and pricing

An incoming user message opens/resets a **24-hour customer service window**. Outside it, send an approved template. Agent replies, DLRs and opening the UI do not extend it. Use the latest valid provider timestamp for an eligible user message; retain invalid/future timestamps for review instead of letting them extend permission. Recheck permission when queued work is dispatched. Meta's [Business Messaging Policy](https://business.whatsapp.com/policy) defines the window and template requirement.

The earlier plan's claims about a new 1,000-service-message charge threshold and a seven-day ad reply window are removed. The freshly retrieved [Meta pricing page](https://business.whatsapp.com/products/platform-pricing) describes free service replies within the window, free utility replies in response to users, and an eligible 72-hour ad/page free entry point. **Pricing exemptions do not by themselves extend free-form sending permission.** Use the ordinary 24-hour permission check in v1 and verify special cases separately. This is reference guidance, not a billing implementation.

Keep STOP/START handling alongside inbound storage. An inquiry never removes an opt-out or proves marketing permission. For v1, preserve the existing WABA suppression scope and reject suppressed destinations on inbox sends until explicit service-versus-marketing suppression categories are designed. Explain that restriction to the agent. Order consent changes by verified provider time/source so an older START cannot undo a newer STOP during replay; uncertain ordering preserves suppression for review.

### Identity when a phone is unavailable

Meta's [official usernames presentation](https://developers.meta.com/resources/videos/whatsapp-usernames/) describes business-scoped user IDs and changes to phone visibility. Its indexed description was accessible; the detailed developer reference was not. Previous exact rollout dates, mandatory Graph-version bumps and the claim that all BSUID sends use a `recipient` field are **not re-certified here**.

Use an internal conversation UUID plus typed identity aliases scoped to the business connection. Preserve opaque provider IDs unchanged; do not strip them to digits or use a username as a permanent key. A verified payload supplying phone and opaque ID together can attach both transactionally. A phone-only thread that later gains another identity must not fork. Conflicting aliases and identity-change system events need explicit reconciliation; matching profile names is insufficient to merge threads.

For a phone-less sender, leave `contact_id` null and retain the message/identity. The current contact model requires a phone: never invent one. Enable outbound opaque-ID addressing only after fixtures and an authorized live check establish exact fields for our pinned version. Until then, show that the message was received and that replying through that identity is unavailable.

### Media and content types

Incoming media references provide a media ID. Retrieve its URL with `GET /{media_id}`, then download with authorization. The returned URL lasts **five minutes**; an ordinary browser GET without credentials is insufficient. Resolve it using the receiving number's credentials and fetch a fresh URL when necessary. Source: Meta's [Retrieve Media URL](https://www.postman.com/meta/whatsapp-business-platform/request/fpj02x0/retrieve-media-url).

Meta's [Media collection](https://www.postman.com/meta/whatsapp-business-platform/folder/13382743-ecb27be5-4d27-4763-bbee-6a8002c04bf3) lists images up to 5 MB, audio/video up to 16 MB, documents up to 100 MB, and static WebP stickers up to 100 KB, with MIME/codec restrictions. Verify animated stickers separately. These upload constraints are not a guarantee every inbound payload has the same shape. Do not implement the old unverified seven-day incoming-media expiry or thirty-day upload-validity assumption: download promptly, retain our copy, and show confirmed permanent provider unavailability as an attachment error.

| Incoming family | Retain/render | Reply behavior |
| --- | --- | --- |
| Text | Exact text, provider time and quoted context. | Text with optional quote. |
| Image, video, audio, document, sticker | Caption, media ID, MIME/hash/file metadata; placeholder until downloaded. | Upload attachment and send its Meta media ID. |
| Location, contacts, order | Structured content and readable summary. | Text/template; composing these structured types comes later. |
| Template button, interactive button/list/Flow | Stable response IDs, label and original payload; validate embedded JSON separately. | Supported text/template/attachment. |
| Reaction | Target wamid, sender, emoji, time; removal is an event. | Verify endpoint capability before enabling send. |
| System/identity | System line and original data. | Apply only verified identity-change semantics. |
| Unsupported/unknown | Type and complete payload/error details. | Placeholder; supported replies remain available when permitted. |

Meta exposes [reaction sends](https://www.postman.com/meta/whatsapp-business-platform/request/st3lkd6/send-reply-with-reaction-message), but its fetched request page did not expose detailed age/window rules. Verify these before enabling the action; remove the earlier blanket exemption from the 24-hour rule. Check each type's current contract instead of assuming ordinary text rules cover it.

### Delivery reports and marking incoming messages read

Meta's [status table](https://www.postman.com/meta/whatsapp-business-platform/folder/tduohwq/webhook-payload-reference) relates `sent`, `delivered` and `read` to single, double and blue double check marks. Inbox must distinguish initial `ACCEPTED` from the later `SENT` webhook. Acceptance never earns delivered/read indicators. Keep the existing broadcast API vocabulary compatible.

For one provider attempt, retain `SENT < FAILED < DELIVERED < READ`: a direct READ implies delivery, and reordered weaker evidence cannot undo it. Keep all events, provider times and error-array entries. Preserve playback separately; `PLAYED` must not become a universal text read receipt. Missing read confirmation is not proof the person did not read it.

| Inbox state | Evidence and display |
| --- | --- |
| `STAGING` / `QUEUED` | Preparing/queued locally; no sent tick. |
| `IN_FLIGHT` | Committed attempt is running; show sending. |
| `ACCEPTED` | Meta returned wamid; show accepted, with delivery unconfirmed. |
| `SENT` | Actual `sent` callback; one grey tick. |
| `DELIVERED` | Actual `delivered` callback; two grey ticks. |
| `READ` | Actual `read` callback; blue double tick and implied delivery. |
| `FAILED` | Local/provider rejection or failed DLR; show stage, code and explanation. |
| `UNKNOWN` | An attempt may have reached Meta but lacks conclusive evidence; no delivered/read tick or automatic resend. |

Marking an **incoming** message read is a separate Graph operation. Meta's [read acknowledgment guide](https://www.postman.com/meta/whatsapp-business-platform/request/ltlvmyf/mark-message-as-read?tab=body) recommends doing so within 30 days and excludes marking our outgoing messages read. Keep local unread updates successful even if this provider call fails. Coalesce acknowledgments and verify the exact behavior for earlier messages during implementation.

## 4. Architecture and storage responsibilities

Message bodies, full provider payloads and message-event history live in ClickHouse. PostgreSQL handles transactional identity, access, ordering, idempotency and work claims. Its small operational indexes must not become a second transcript. Binary files live in private file/object storage.

```mermaid
flowchart TD
    Meta[Meta signed webhook] --> Ingress[Verify signature and size]
    Ingress -->|persistent publish and confirm| MQ[RabbitMQ webhook ingress]
    MQ --> Archive[Archive raw bytes in ClickHouse]
    Archive --> Process[Normalize and apply idempotently]
    Process --> CH[(ClickHouse content and events)]
    Process --> PG[(PostgreSQL conversations and work indexes)]
    Process --> Media[Background media jobs]
    Media --> Objects[(Private media storage)]
    UI[Shared inbox] --> API[Authenticated inbox API]
    API --> PG
    API --> CH
    API -->|durable intent| Sender[Per-number sender coordinator]
    Sender -->|chat and bounded broadcast work| Meta
```

New inbox components are proposed. There is no atomic transaction across PostgreSQL, ClickHouse, RabbitMQ and Meta; the following handoffs specify recovery from partial completion.

### PostgreSQL operational records

| Proposed table | Fields/invariants |
| --- | --- |
| `inbox_conversations` | UUID, connection/WABA/phone, nullable shared contact, profile name, last message reference/activity, `last_inbound_at`, sequence counter, shared read watermark, unread count and revision. No transcript or text preview. |
| `inbox_identity_aliases` | Scoped alias kind/value to conversation UUID; unique alias; transactional concurrent creation/linking. |
| `inbox_message_keys` | Stable message UUID, conversation, direction, scoped nullable wamid, content reference, pending/projected marker and display sequence. Unique `(waba_id, phone_number_id, wamid)` when present. No text/file bytes/full payload. |
| `inbox_send_intents` | Message/actor/request key, canonical payload hash, sender snapshot, state, due time, lease generation and attempt reference. Unique `(sent_by, request_key)`; a different body/conversation with the same key returns 409. |
| `inbox_send_attempts` | Intent/attempt UUID, times, committed request-start marker, wamid, outcome category and retry eligibility. Full response content stays in ClickHouse. |
| `webhook_receipts` | Receipt UUID, trusted app reference, raw archive location, parser/progress/completion state and processing times. No raw body. Supports partial-batch recovery and safe archive cleanup. |
| `inbox_jobs` | Durable references for send publication, media, read acknowledgments, replay and projection repair; due time, attempts, lease/generation and error category. Insert with associated state changes; scheduler republishes after broker failure. |
| `inbox_media_assets` | Scoped asset/message IDs, private object key, MIME/hash/size, processing state and Meta media ID. No file bytes. |
| `inbox_changes` | Conversation/revision, changed message/asset references and event kind; no content. Transactional bounded reconnect feed. |

Index conversations on `(connection_id, last_activity_at DESC, id DESC)` with an optional partial unread index; message keys on `(conversation_id, display_seq DESC)`; jobs on due state/time. Unique constraints precede concurrent worker rollout. Connection identity stays stable across credential rotation and changes when the business identity changes; define its migration alongside the current singleton connection.

Automatic contacts reuse the global unique phone index and preserve existing values. WhatsApp profile information belongs on the conversation. Set a new contact's `created_by` from the connection's configured actor, initially `connected_by`. Missing/deleted attribution is a recoverable setup error; keep the inbound message rather than assigning an arbitrary user. Respect the current parser's limitations and retain unmatched phones/identities instead of guessing country rules.

### ClickHouse content and history

Keep the current broadcast `message_events` contract. Add separate inbox tables, initially without materialized summary copies:

| Proposed table | Rows and query key |
| --- | --- |
| `webhook_deliveries` | Exact bytes encoded for storage, digest, trusted app/endpoint reference, receive time, receipt UUID and parser version. Key by receive day/receipt; monthly receive-time partitions. JSON alone does not preserve original bytes. |
| `inbox_message_content` | Stable message UUID, scoped conversation, direction/type, text/structured content, quoted wamid, provider/receive times and content version. Key by scope/conversation/message UUID. |
| `inbox_message_events` | Stable event UUID, message/attempt/conversation IDs, wamid, status/reaction/media event, source, times, errors and metadata. Key by scope/conversation/message/event UUID. |
| `provider_message_routes` | Scoped wamid to inbox-message or broadcast/contact IDs, with original content/event reference. Key by WABA/phone/wamid; a narrow reverse index for quoted replies. |

Assign body versions once and reuse them on retries. Logical provider-event identity uses scoped wamid, event kind/time and relevant data; our own events keep stable UUIDs. Broker redelivery keeps the receipt UUID; a distinct Meta delivery can have a new raw UUID while normalizing to the same message/events. Keep the original partition timestamp across internal retries. Separate Meta retries crossing months still require logical read-time deduplication across the retained range.

`ReplacingMergeTree` background merges do not guarantee immediate uniqueness. Read content by logical ID/version; deduplicate events before reducing state. Fetch a page's 50 content/status records in bounded batched queries, not 50 HTTP connections or a whole-history scan. Benchmark keys and partition pruning before finalizing DDL. References: ClickHouse [replacement behavior](https://clickhouse.com/docs/en/guides/replacing-merge-tree) and [async inserts](https://clickhouse.com/docs/en/optimize/asynchronous-inserts). Keep `async_insert=1, wait_for_async_insert=1` where using buffered inserts; flush confirmation does not replace replication/backups.

Do not copy all campaign recipients into inbox threads. Create conversations for actual incoming messages or agent-started chats. Populate the narrow reverse-route index from future broadcast results/statuses and backfill retained history in bounded batches. Existing broadcast events lack WABA: derive/verify it from the owning broadcast. A quoted wamid must never be matched using recipient phone alone.

## 5. Durable webhook acceptance and receiving flow

### HTTP acceptance

1. Enforce bounded raw body size; verify HMAC using the trusted endpoint's app secret before trusting body IDs. Preserve the GET verification flow; production never uses the development unsigned bypass.
2. Assign receipt UUID/time/digest and publish raw bytes plus trusted endpoint context persistently to a **durable quorum ingress queue**, with mandatory routing and publisher confirms.
3. Return 200 only after a positive confirm. Broker unavailability, rejected capacity, nack, unroutable publish or uncertain confirm returns 503. An uncertain confirm can produce duplicates; processing must handle them.
4. Parse, archive, refetch templates, download media and update domain state in workers. Signed malformed input can be accepted into quarantine because it is durably queued.

This changes today's immediate ClickHouse-failure webhook 503: after cutover, RabbitMQ can buffer while ClickHouse is down. It requires tested durable queue deployment. The current single-node broker provides no replicated-node-loss guarantee; replicated quorum availability requires a real multi-node quorum.

Choose proxy/queue byte limits after confirming current Meta payload limits and measuring the backlog budget. Earlier webhook research records historical provider batching/retry bounds, but these pages could not be re-fetched for this revision. Configure overflow to reject new publications rather than evict accepted work, and do not expire accepted callbacks silently with queue TTL. RabbitMQ documents [confirm/ack boundaries](https://www.rabbitmq.com/docs/confirms) and [quorum overflow/dead-letter configuration](https://www.rabbitmq.com/docs/quorum-queues).

### Worker processing and acknowledgment

1. Archive exact bytes in ClickHouse and await storage confirmation. On failure, retain/retry the broker delivery with bounded prefetch/concurrency and backoff.
2. Create/reuse the PostgreSQL receipt progress record. Normalize all elements; only route verified WABA/phone pairs for active or explicitly retained connections. Keep malformed/unknown elements and reasons; process their valid neighbors.
3. For an inbound message, reserve/reuse its scoped message key and conversation in PostgreSQL. Pending keys are not visible or unread yet.
4. Insert content/events in ClickHouse using stable logical IDs and await confirmation.
5. In a PostgreSQL transaction, lock the conversation, assign the next display sequence, mark the key projected, update activity/valid window time, increment unread once and create media/change jobs. Conditional pending-to-projected state makes repeats harmless.
6. Process templates and consent idempotently with event ordering. Broadcast DLRs remain ClickHouse events and create no chat keys/unread increments. Chat DLRs append events and a durable change revision.
7. Acknowledge only after each element completed or has a durable retry/quarantine job referencing the confirmed raw archive. Record receipt completion/progress. Downstream publication comes from transactional job rows, so a broker failure after PostgreSQL commit loses no job.

A crash after ClickHouse insert but before projection is repaired by repeat insert plus one projection. A crash after projection but before acknowledgment cannot increment unread/create contacts again. Concurrency safety comes from scoped keys and transactions, not a process-local cache or eventual ClickHouse merges.

Retry jobs carry IDs/archive references; raw bodies exist transiently in ingress and durably in ClickHouse. Use increasing delays/jitter with an initial proposed limit of 10 handling attempts, then alert/quarantine for manual replay. Never ack a failed retry/dead-letter handoff. Unresolved receipt references protect raw archives from cleanup. Replaying an inbound event never automatically resends an outbound reply.

## 6. Sending replies, delivery and shared scheduling

### Durable outgoing intent

1. Authenticate, scope the conversation and validate destination, type/body, attachment, quote and suppression. Require `Idempotency-Key`. Reserve a stable message UUID and `STAGING` intent with canonical payload hash; repeats reuse it. This state cannot send.
2. Store immutable outgoing content/dispatch specification in ClickHouse and await confirmation. Then assign its visible sequence, mark `QUEUED` and create a sender job transactionally; return 202 with the message ID. On interruption, retrying the same key resumes staging. A repair worker verifies the content reference before queueing; missing content never becomes sendable.
3. The per-number coordinator claims the intent with a lease generation. Reload credentials and recheck suppression, template, attachment readiness and service window immediately before dispatch. A connection change cannot redirect old work to a new business number.
4. Commit a unique attempt and mark `IN_FLIGHT` before the external call. A conditional claim permits at most one automatic provider call for that attempt. Read bounded dispatch content; use the pooled Graph client and verified callback/quote format.
5. Append outcome to ClickHouse, then update operational attempt/intent fields to stop resending/finish the job. Definite rejection can become FAILED or an eligible delayed retry. Timeout, possible request transmission, success without wamid or process death after the committed attempt becomes UNKNOWN and is never automatically resent.
6. If Meta accepted but recording failed, retain unresolved operational state and retry recording. Stop new sends when required storage is unavailable. A correlated callback can resolve the uncertainty; absent recoverable evidence remains UNKNOWN. Broker redelivery resumes bookkeeping, not the HTTP send.

There is no exactly-once transaction with Meta. Mark-before-send can leave UNKNOWN even when a crash happened before transmission; that is the duplicate-prevention tradeoff. An operator may explicitly create a new message referencing an unknown predecessor after a duplicate-risk confirmation. Keep the old attempt/provider IDs rather than resetting them.

| Outcome | Retry rule |
| --- | --- |
| Validation/window/attachment failure before transmission | No provider call; show an actionable local failure. |
| Verified explicit throttle rejection before acceptance | Bounded backoff/jitter and a new attempt after rechecking permission; preserve the old rejection event. |
| Credential/account or template rejection | Hold affected work with a visible reason; retry only after repair and revalidation. Scope a template restriction to work using that template. |
| Permanent rejection or asynchronous failed DLR after acceptance | Show FAILED; no automatic resend. |
| Timeout, 5xx, interrupted request or lost outcome | UNKNOWN; never classify as safe solely because the HTTP request failed. |

Every retry has a new attempt UUID and preserves the logical message/request key. Associate callbacks with their own attempt before deriving the logical message state: an older rejected attempt must not outrank a later accepted one merely because FAILED has a higher rank. A prior accepted/uncertain attempt prevents automatic retry; its later delivery evidence remains authoritative for that attempt. Define concrete error-code mappings from the verified endpoint contract during implementation.

### One sender budget for chat, broadcasts and tests

A separate inbox semaphore would bypass current process-local pacing. Queueing chat after an entire campaign could delay it for hours. Before enabling mixed outbound traffic, refactor dispatch to **one coordinator per phone number**, with PostgreSQL lease/fencing and RabbitMQ single active consumer across processes.

Dispatch bounded turns from chat intents and the one active broadcast. Preserve the invariant that two broadcasts never overlap on a number. Yield between broadcast slices while preserving its reserved progress, lease generation, `in_flight` recovery and duplicate protection. Paused/cancelled campaigns and stale workers still stop at the documented boundary.

Proposed fairness: prioritize interactive work, keep FIFO within a conversation, and reserve turns for the active broadcast to avoid starvation. Begin with a configurable maximum one-second broadcast slice and bounded consecutive-chat budget, then measure. Include test sends in the same rate/concurrency budget. Account/number-wide throttle affects relevant work; a template-specific pause or per-customer refusal must not freeze unrelated support threads.

Refresh the shared budget from Meta's capability response. Current pacing leaves headroom for incoming traffic; make that configurable and measure bursts rather than treating a percentage as a guarantee. Keep portfolio allowance, number throughput, per-customer limits and service-window permission distinct. The current allowance estimator excludes chat/external traffic: update applicable usage accounting before using it for inbox templates. Do not apply the business-initiated audience limit indiscriminately to service replies.

### Correlation and quoted broadcast context

Dispatch callback formats explicitly: legacy numeric `broadcast:contact`, proposed `inbox:v1:<conversation>:<message>:<attempt>`, or unmatched retained data. Verify WABA, phone, conversation and attempt; a signed event cannot authorize another business's conversation ID. Register the inbox message/attempt before dispatch so early READ can be attached before the send response is saved. Missing correlation falls back to scoped wamid lookup; unmatched statuses remain available for reconciliation.

For incoming `context.id`, query the scoped reverse-route index to find the original inbox or broadcast message. Retain an unresolved quote if the original expired or is unavailable; never infer a campaign by phone alone. Do not expose another user's private broadcast name/metadata: enforce current broadcast ownership or show only quoted content the agent is permitted to view. Keep current broadcast status/count contracts working through migration.

Current broadcast status rows do not contain the exact sent message body. A route hit can establish campaign context but cannot manufacture the original text. Show an exact quoted body only when an immutable sent-content snapshot exists; otherwise show permitted campaign context plus a content-unavailable placeholder. A future template/personalization snapshot scheme must preserve what was sent, rather than reconstructing it from a template or contact that may have changed.

## 7. Shared unread state, API and frontend

Display sequence follows **first successful local projection**, not provider time. A late message appears as newly received with its original timestamp. Assign sequence only after content is stored, so pending messages cannot be marked read before becoming visible.

The browser submits `through_seq` from the rendered thread page. Atomically advance the shared read watermark and update unread for visible inbound keys through that sequence. A later projected message gets a higher sequence and stays unread. Concurrent reads are monotonic; replay never changes a sequence. Enqueue/coalesce the separate provider read acknowledgment for the latest eligible incoming wamid actually viewed.

Proposed authenticated, connection-scoped API:

| Endpoint | Contract |
| --- | --- |
| `GET /inbox/conversations?cursor=&limit=50&q=&unread=` | Keyset page on `(last_activity_at, id)`; capped page, unread/window/revision metadata and batched content previews. |
| `POST /inbox/conversations` | Start/reuse thread for a shared contact; does not open a service window. |
| `GET /inbox/conversations/{id}/messages?before_seq=&limit=50` | Projected PostgreSQL keys plus bounded batched ClickHouse content/status; stable cursor and `through_seq`. |
| `GET /inbox/conversations/{id}/changes?after_revision=&limit=100` | New messages and changes to existing status/reaction/media; reset indication for expired cursors. |
| `POST /inbox/conversations/{id}/read` | `{through_seq}` and durable provider-ack job. |
| `POST /inbox/conversations/{id}/messages` | Required idempotency header; validated text/media/template/reply/reaction; 202 after durable staging/queueing. |
| `POST /inbox/media`, `GET /inbox/media/{asset_id}` | Bounded upload/progress reference; authenticated scoped file streaming. |
| `GET /webhooks/events?cursor=&state=` | Raw archive/progress inspection under existing `MANAGE_WHATSAPP` permission. |
| `POST /webhooks/events/{receipt_id}/replay` | Authorized audited processing replay; 410 for expired archive; never a resend. |

Cap body/search/page sizes and validate cursor scope. Avoid full-history offsets and unbounded ID lists. A ClickHouse outage returns explicit history/status 503; a list may return operational metadata with `content_unavailable`, never an authoritative empty transcript. Use 409 for closed window/idempotency conflict, 422 for invalid content and 429 for local admission; explain whether anything was queued.

Frontend `/dashboard/inbox`: searchable conversation list, shared unread, thread, attachment/reply composer and approved-template picker when free-form sending is unavailable. Preserve drafts and request keys over network retries. Show UNKNOWN with duplicate-risk explanation, outgoing ticks, attachment progress and unsupported placeholders. Render text safely.

Initially poll bounded changes every 3 seconds for the open thread and refresh the first list page every 10 seconds, with jitter/backoff and pause while hidden. Fetch **change revisions**, not just new message IDs: READ, reaction and attachment updates modify existing bubbles. Do not stop at DELIVERED; reconcile on focus/reconnect. Assign a conversation's revision under its row lock and insert its change reference in that same transaction, so a cursor cannot skip a later-committing revision. At larger agent counts, add authenticated SSE backed by shared notifications and the same durable cursor; an in-memory bus cannot reach clients on other replicas.

## 8. Media access, retention and deletion

Use private object storage before workers/API servers run on different hosts. A shared development volume works on one machine; unrelated local paths do not. Keep an object-store interface from the first implementation. Existing `aws_credentials` rows are not a working storage integration.

Use a separate bounded transfer pool; stream bytes, enforce size/MIME/hash checks, and resolve downloads from authorized provider media IDs. Do not fetch arbitrary webhook/user URLs with the business token. Restrict redirects/destinations, keep tokens out of URLs/logs and validate reply/attachment scope. Serve through authenticated proxying or short-lived scoped URLs; send untrusted documents as attachments with `nosniff`. A 100 MB transfer never holds webhook acknowledgment open.

Media jobs use stable asset IDs and deterministic private keys. Retry metadata completion after a crash between object upload and database commit without storing another copy. Refresh expired provider URLs when appropriate, cap attempts and keep captions/messages visible on permanent failure. Clean orphaned uploads. Verify attachment readiness before dispatch.

Proposed policy; finalize before deployment:

| Data | Retention/recovery requirement |
| --- | --- |
| Processed raw callbacks | Initially 7 days after successful processing; receipt state/jobs protect unresolved/quarantined references. No unconditional receive-time TTL that erases pending work. |
| Chat content/events/routes | Initially 13 months to match broadcast history; this is a proposal, not inherited approval to retain private chat. Related message keys cover supported reads/reconciliation. |
| Media | Expire with owning content unless separately retained; object deletion, asset metadata and UI state agree. |
| Jobs/attempts | Unresolved/unknown retained until resolution or explicit archival; bounded cleanup of completed work. |
| Idempotency | Keep minimal consumed-key/hash tombstones independently of content expiry so replay cannot become a fresh send. |
| Change feed | Initially 7-day reconnect window; older clients reset from a fresh page. |

Deletion must cover derived previews, files, raw copies and indexes according to policy. A durable deletion marker prevents old raw replay from recreating deleted content. Include backups and restores. ClickHouse TTL/merges are asynchronous; do not promise instant removal from TTL alone. See [retention planning](messaging-data-retention.md).

## 9. Scalability and proposed capacity gates

Measure callback acceptance, status writes, incoming projection, send dispatch, media and agent reads separately. A six-million-recipient campaign is not six million active chats. Model replies and receipts independently, with variable batching and duplicate/retry traffic.

Let `S` be sends/second, `R` inbound user messages/second and `k` observed status events per send. Plan ingestion as `k × S + R`, then add burst/replay allowance. `k=3` is a **synthetic assumption**, not a Meta guarantee. `S=1,000`, `R=300`, `k=3` means 3,300 normalized events/second before retries, not necessarily 3,300 HTTP requests. This does not prove our number supports 1,000 sends/second.

Budget measured raw/content bytes, event amplification, PostgreSQL indexes/WAL, queue replication, replicas/backups and media. Illustratively, 3,300 events/s × 1 KiB × 86,400 s is approximately **272 GiB/day uncompressed**, before media and extra archive/content copies. Measure compression and real payloads before choosing retention/disks. A backlog `B` drains in about `B / (D - A)` when drain rate `D` exceeds new-arrival rate `A`; scaling merely to steady ingress cannot recover an outage backlog.

**No inbox capacity test has run.** Proposed gates:

| Workload | Scenario and target |
| --- | --- |
| Dataset | 10 million retained chat messages, 100,000 conversations, hot-thread skew and a six-million-contact synthetic campaign; cross-month duplicates. |
| Ingress | Baseline 300 events/s; stretch 3,300/s; 2× bursts and outage replay. Test unbatched and realistic batches plus largest verified body. |
| HTTP acknowledgment | OpenPing target p95 ≤250 ms, p99 <1 s on healthy provisioned services. Measure bytes, HMAC and confirm latency separately; this is not a freshly verified Meta SLA. |
| Visibility | Text/status queryable through the API p95 ≤2 s after durable acceptance; proposed browser visibility p95 ≤5 s including active polling. Record p99/oldest backlog. Media has a separate transfer SLO. |
| Reads | Latest/deep thread and list p95 ≤500 ms, fixed pages, 50 then 500 active agents and reconnect/status churn. |
| Interactive sends | Eligible chat dispatch p95 ≤2 s during the large campaign when capacity is available; provider response latency reported separately. |
| Correctness | Zero duplicate automatic calls under injected failures, exact unread and no status regression/cross-scope exposure. |
| Resources | Fixed prefetch/batches, no unbounded tasks/lists, measured memory/pool/queue-byte limits. Record numerical budgets alongside deployment hardware before passing. |

Batch inserts with bounded rows/flush intervals, reuse HTTP pools, cap worker concurrency and separate media/archive/send pools. Batch PostgreSQL projection work; broadcast DLRs must not create conversation writes. Add ClickHouse summaries or a fixed number of queue shards only after measuring a bottleneck; avoid a queue per customer. Version/drain shard changes so old/new consumers cannot bypass ordering.

Expose queue bytes/oldest age, confirm failures, quarantine/parser counts, archive/projection lag, CH insert/read latency and part pressure, PostgreSQL pool/lock waits, send queue age by class, UNKNOWN count, media failures and change lag. Log IDs without bodies/tokens. Alert before backlog outlives archive or provider-media availability. Provider retry is not a replacement for our replay archive.

## 10. Build sequence and acceptance evidence

All items are pending. Documentation/research is not implementation or executed testing.

1. **Compatibility and schema design**
   - [ ] Verify unavailable Meta references, permissions, webhook bounds, media/reaction rules, opaque-ID fields and supported Graph version. Upgrade the pinned version only as a separately tested compatibility change.
   - [ ] Finalize scoped IDs, operational indexes, content/event schema, retention/deletion and connection-identity migration; preserve broadcast history.
2. **Durable ingress and replay**
   - [ ] Implement confirmed quorum acceptance, raw archive, progress, retry/quarantine and authorized replay. Cut over template/consent/status handling without duplicated side effects.
   - [ ] Prove broker/archive outages, uncertain confirms, malformed elements and partial-batch crashes retain accepted work.
3. **Receiving and read API**
   - [ ] Add shared conversations/aliases, message keys, ClickHouse content, idempotent unread projection, keyset pages and change revisions.
   - [ ] Cover phone/opaque fixtures, all listed message families and broadcast quotes; unknowns remain inspectable.
4. **Shared sender coordinator**
   - [ ] Refactor whole-run dispatch into bounded turns while preserving active-broadcast lease/cursor/recovery invariants; share budget with chat and tests.
   - [ ] Verify chat latency, campaign fairness, independent numbers, stale workers, pause/cancel and throttles.
5. **Replies, media and delivery**
   - [ ] Add staged idempotent intents, explicit attempts, pooled Graph helpers, private storage/transfers, read acknowledgment and scoped status routing.
   - [ ] Verify window recheck, early receipts, UNKNOWN preservation and no automatic resend after ambiguous acceptance.
6. **Frontend**
   - [ ] Add navigation/list/thread/composer, template fallback, attachments/quotes, accurate ticks and reconnect-safe updates to old bubbles.
7. **Verification and rollout**
   - [ ] Run the matrix below against isolated PostgreSQL/ClickHouse/RabbitMQ with provider calls stubbed; record results/resource budgets.
   - [ ] Run existing broadcast/webhook/contacts/template regressions and frontend type/build checks.
   - [ ] Run a separately authorized live exchange: receive text/media, reply/quote, mark read, verify sent/delivered/read and recovery. This documentation work performs no sends, subscription changes or deployment.

| Failure/scenario | Required evidence |
| --- | --- |
| Concurrent duplicate wamids, changed batches, cross-month retry | One bubble/contact/conversation and one unread increment. |
| Invalid/late/future timestamps | Original time retained; permission cannot extend incorrectly; newly projected late messages remain unread. |
| Agent read races inbound | Only submitted rendered sequence becomes read. |
| Concurrent alias creation and identity change | No fabricated phone, accidental thread merge or silent loss. |
| Crash before/after archive, content insert, projection and broker ack | Stable IDs, durable repair and retained neighboring elements. |
| Reused outbound key, altered body and lost response | One intent/automatic attempt; conflicts are 409. |
| Crash after attempt commit or Meta acceptance | UNKNOWN or stronger evidence; recovery never blindly sends. |
| Early READ, late SENT/FAILED, duplicate DLR | Strongest per-attempt evidence; change feed updates old bubble. |
| Missing/foreign callback and quoted IDs | No cross-WABA/phone/thread attachment or private broadcast metadata leak. |
| Broker full/down, CH/PG outage and replay | Correct rejection/queued/unknown boundary; no silent eviction; backlog drains. |
| Reordered STOP/START and opt-out near dispatch | Source/time ordering and send-time suppression. |
| Media URL refresh, size/hash failure, object-upload crash | Bounded transfer, private credentials, deterministic object and visible error. |
| Deleted/expired content followed by replay | No resurrection; explicit expired-content/cursor response. |
| Read hours later, hidden tab and reconnect | Event retained; UI refresh independent of new message IDs. |

## Research notes and sources

Reviewed **20 October 2026**. This revision involved repository inspection and documentation research. Architecture recommendations are OpenPing proposals inferred from constraints, not a design prescribed or approved by Meta.

| Primary source | Evidence/limitations |
| --- | --- |
| [Meta Business Messaging Policy](https://business.whatsapp.com/policy) | Retrieved current policy (dated 23 September 2026): service window, templates and opt-outs. |
| [Meta Platform Pricing](https://business.whatsapp.com/products/platform-pricing) | Retrieved service pricing and eligible 72-hour free entry point; replaces unsupported older pricing claims. |
| [Meta Messages](https://www.postman.com/meta/whatsapp-business-platform/folder/13382743-ba8d099d-007e-4b52-b9f2-3cf3c60e4fbc), [quoted reply](https://www.postman.com/meta/whatsapp-business-platform/request/6aeppv7/send-reply-to-document-message-by-url) | Official Meta Postman endpoint/ID/context references; examples can use older versions and do not establish feature eligibility for `v21.0`. |
| [Meta webhook payloads](https://www.postman.com/meta/whatsapp-business-platform/folder/tduohwq/webhook-payload-reference), [Cloud examples](https://www.postman.com/meta/whatsapp-business-platform/documentation/wlk6lh4/whatsapp-cloud-api) | Status meanings/envelopes; collection contains legacy fields/pricing. Do not assume every listed status, including `deleted`, applies to our version. |
| [Meta read acknowledgment](https://www.postman.com/meta/whatsapp-business-platform/request/ltlvmyf/mark-message-as-read?tab=body) | Incoming-message operation and recommended timing; verify actual method/body against pinned version because other collection entries are inconsistent. |
| [Meta media](https://www.postman.com/meta/whatsapp-business-platform/folder/13382743-ecb27be5-4d27-4763-bbee-6a8002c04bf3), [media URL](https://www.postman.com/meta/whatsapp-business-platform/request/fpj02x0/retrieve-media-url) | Limits and authenticated five-minute download URL. |
| [Meta usernames presentation](https://developers.meta.com/resources/videos/whatsapp-usernames/) | Indexed official description confirms business-scoped identity/phone visibility changes; full page unavailable. Exact fields/addressing remain verification gates. |
| [RabbitMQ confirms](https://www.rabbitmq.com/docs/confirms), [quorum queues](https://www.rabbitmq.com/docs/quorum-queues) | Ack/confirm boundaries, overflow and safer dead-lettering; retrieved docs include 4.4 behavior, so check the deployed broker before selecting settings. |
| [ClickHouse replacement](https://clickhouse.com/docs/en/guides/replacing-merge-tree), [async inserts](https://clickhouse.com/docs/en/optimize/asynchronous-inserts) | Read-time duplicate handling and waiting for flush; verify settings on deployed 26.3. No cross-store atomicity assumed. |

Direct retrieval of Meta's [webhook overview](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/overview), [send guide](https://developers.facebook.com/documentation/business-messaging/whatsapp/messages/send-messages), [throughput](https://developers.facebook.com/documentation/business-messaging/whatsapp/throughput) and [BSUID reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/business-scoped-user-ids) returned fetch errors. Earlier research records additional limits; they are not freshly verified here. Recheck maximum body/batch size, retry horizon, pair limits, media lifetime, reaction constraints, opaque-ID addressing and account-specific capability before implementation. Do not fill these gaps using request formats copied from a third-party provider API.
