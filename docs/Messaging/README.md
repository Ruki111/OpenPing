# Messaging study and implementation checklist

Use this checklist to study the messaging flow, document decisions, and verify the implementation. Check off each item after reviewing the current code and recording the relevant decision or test evidence.

## Documentation status and reading order

The study guides describe concepts, current code, options, and future verification plans. Creating a guide does **not** complete its implementation task. Proposed schemas, policies, and technologies remain pending decisions unless explicitly identified as existing behavior. No application tests or provider sends are performed by this documentation work.

Research baseline: **19 October 2026**. Provider pages and product documentation can change; recheck version-specific behavior before implementation. Some Meta developer pages returned HTTP 429 during research. Where noted, guides use Meta's official Postman collection and the existing webhook research, and flag details that still need direct confirmation.

Start with the [messaging system overview](messaging-system-overview.md), then use the [study and implementation roadmap](messaging-implementation-roadmap.md) to understand dependencies and pending decisions.

| Checklist group | Reference documents | Documentation status |
| --- | --- | --- |
| 1. Webhooks | Six existing messaging guides, plus existing deployment instructions | Preserved; existing verification evidence remains separately documented. |
| 2. Message lifecycle | Five guides and a [decision record](message-lifecycle-decision.md) | All items done; incoming messages, attempt tracking and reporting implemented, inbox live-tested on Meta's test number on 20 October 2026. |
| 3. Databases | Six guides plus the [decision record](clickhouse-decision.md) | ClickHouse selected for message history and implemented; live-tested locally, not yet deployed. |
| 4. Queue system | Six guides plus the [decision record](queue-decision.md) | RabbitMQ selected and implemented; production configuration prepared, not yet deployed. |
| 5. Sender scheduling and locking | Four guides | Design options and future verification plan prepared; implementation remains pending. |
| 6. Large audiences | Seven guides | Design options and future capacity plan prepared; seven-million-contact support remains unverified. |
| 7. Shared inbox | [Detailed inbox document](../inbox.md) | Receive, shared read, text/quoted/image replies and incoming image download live-tested on Meta's test number; templates, other media, reactions, recovery drills and capacity remain. |
| Cross-group orientation | System overview and roadmap | Reading order, code map, and decision gates prepared. |

The collection adds **30 guides** across Groups 2–6 and cross-group orientation. Checked documentation items mean the research/reference files have been prepared; they do not claim that the reader has finished studying them. Decisions, implementation, and executed verification remain separate milestones. Their tasks stay unchecked until completed.

Completed cross-group documentation:

- [x] Prepare the [messaging system overview](messaging-system-overview.md).
- [x] Prepare the [study and implementation roadmap](messaging-implementation-roadmap.md).

## 1. Webhooks — Study and understand

Research guide: [Meta WhatsApp webhooks: verification, subscriptions, callbacks, and signatures](whatsapp-webhooks.md).

Event catalog: [WhatsApp webhook event types and OpenPing coverage](whatsapp-webhook-event-types.md).

Listener walkthrough: [How OpenPing receives, validates, parses, and handles webhook requests](openping-webhook-listener.md).

Delivery reports: [How Meta reports delivery, reads, and failures, and how OpenPing tracks them](whatsapp-delivery-reports.md).

Comparison guide: [Broadcast vs. webhook vs. DLR: differences and interaction in OpenPing](broadcast-vs-webhook-vs-dlr.md).

- [x] Study Meta WhatsApp webhooks: Understand how webhook verification, subscriptions, callbacks, and signed payloads work. See the [research guide](whatsapp-webhooks.md).
- [x] Identify all webhook event types: Study incoming messages, sent/delivered/read/failed statuses, template updates, and other relevant events. See the [event catalog](whatsapp-webhook-event-types.md).
- [x] Understand webhook listeners: Check how OpenPing receives events, validates signatures, parses payloads, and handles errors. See the [listener walkthrough](openping-webhook-listener.md).
- [x] Understand DLR (Delivery Reports): Learn how Meta reports message delivery, read receipts, and failures through webhooks. See the [delivery reports guide](whatsapp-delivery-reports.md).
- [x] Understand broadcast vs. webhook vs. DLR: Document how they differ and how they interact. See the [comparison guide](broadcast-vs-webhook-vs-dlr.md).
- [x] Test webhook reliability: Check duplicate events, out-of-order events, retries, invalid signatures, and missed callbacks. See the [executed reliability checks and limits](webhook-reliability.md).
- [ ] Set up a stable production webhook: Replace the temporary tunnel with a public HTTPS endpoint. [Deployment configuration and cutover instructions](../../deployment/README.md) are prepared; deployment awaits a confirmed hostname and reachable server.

## 2. Message lifecycle — Define the logic

Completed study documentation:

- [x] Prepare documentation: [Outgoing states and worker versus delivery completion](message-lifecycle.md).
- [x] Prepare documentation: [Incoming messages, identity, and contact association](incoming-message-handling.md).
- [x] Prepare documentation: [Send attempts, failure classification, and retries](send-attempts-and-retries.md).
- [x] Prepare documentation: [Duplicate prevention and webhook idempotency](messaging-idempotency.md).
- [x] Prepare documentation: [Campaign reporting definitions](campaign-reporting.md).

- [x] Define outgoing message states: Decide how messages transition through queued, sending, sent, delivered, read, and failed states. See [states and transitions](message-lifecycle-decision.md#allowed-transitions).
- [x] Define incoming message handling: Shared inbox storage and worker projection are implemented and live-tested (see [22.4](../inbox.md#224-live-account-exchange-20-october-2026)). See the [detailed inbox architecture and remaining work](../inbox.md) and [staged rollout](inbox-implementation.md); version-specific identity/reaction gates and full capacity validation are tracked in [Group 7](#7-shared-inbox).
- [x] Track every send attempt: Store attempt time, provider message ID (wamid), response, error code, and retry information. Inbox: one `inbox_send_attempts` row per provider request (start/finish time, wamid, state) under a durable intent, with dispatched payload and provider errors in ClickHouse; broadcasts: per-recipient ACCEPTED/UNKNOWN/FAILED events with wamid and error code, plus the `retry` list. Live reply produced exactly one attempt. An exact final provider-request snapshot is still open ([inbox 24.2](../inbox.md#242-finish-staging-coordination-and-ambiguous-outcome-recovery)).
- [x] Separate worker status from message status: A completed worker job must not automatically mean the message was delivered. Broadcast and recipient states are separate, and `delivery_outcome` reports delivery; see [broadcast states](message-lifecycle-decision.md#broadcast-states).
- [x] Define delivery-failure handling: Distinguish permanent failures from temporary errors and ambiguous timeouts. See [error categories](message-lifecycle-decision.md#error-categories) and [retry rules](message-lifecycle-decision.md#retry-rules).
- [x] Prevent duplicate sends: Make retries safe, particularly when Meta may have accepted a request but the response was lost. Idempotent broadcast creation and one row per number per broadcast, enforced in the database; see [duplicate sends](message-lifecycle-decision.md#duplicate-sends).
- [x] Handle webhook events idempotently: Receiving the same delivery or read event multiple times must not create duplicate records or incorrect state changes. Statuses only move up (`delivery.py`), tested in [webhook reliability](webhook-reliability.md); ClickHouse merges duplicate events.
- [x] Define final campaign reporting: Track total recipients, queued, sent, delivered, read, failed, and pending confirmation. ClickHouse counts with derived pending against the total, `delivery_outcome`, and `GET /broadcasts/{id}/report`; covered by [`test_campaign_report.py`](../../api/test_campaign_report.py).

## 3. Databases — Study and decide

Completed study documentation:

- [x] Prepare documentation: [PostgreSQL concepts for messaging](postgresql-for-messaging.md).
- [x] Prepare documentation: [ClickHouse concepts for analytics](clickhouse-for-messaging.md).
- [x] Prepare documentation: [Operational versus analytical responsibilities](database-responsibilities.md).
- [x] Prepare documentation: [Candidate operational and analytical schemas](messaging-database-design.md).
- [x] Prepare documentation: [Reliable analytics ingestion](analytics-ingestion.md).
- [x] Prepare documentation: [Retention and deletion planning](messaging-data-retention.md).

- [x] Study PostgreSQL for messaging: Understand transactions, relational data, indexes, constraints, and campaign/recipient relationships.
- [x] Study ClickHouse for messaging analytics: Understand column-oriented storage, event tables, aggregation, and high-volume analytical queries.
- [x] Define what belongs in each database: Decide which records are operational data and which are analytical events. See [what lives where](clickhouse-decision.md#what-lives-where).
- [x] Design the PostgreSQL schema: Cover campaigns, recipients, message records, provider IDs, attempts, statuses, and number-level scheduling. Existing tables plus `analytics_outbox` and `broadcasts.closed_out_at`; attempts are recorded as ClickHouse events. See the [decision record](clickhouse-decision.md#ingestion-transactional-outbox-and-relay).
- [x] Design the ClickHouse schema: Cover message events, status transitions, delivery latency, failure rates, and campaign analytics. See [`message_events`](clickhouse-decision.md#clickhouse-schema).
- [x] Plan PostgreSQL-to-ClickHouse ingestion: Decide how events are reliably transferred, retried, deduplicated, and reconciled. See [event-loss recovery](clickhouse-decision.md#event-loss-recovery) and [duplicate handling](clickhouse-decision.md#duplicate-handling).
- [x] Define retention policies: Decide how long to keep detailed message records and analytical events. ClickHouse 13 months; PostgreSQL recipient rows until close-out, at least 30 days after a broadcast finishes.
- [x] Implement ClickHouse ingestion, reporting, and close-out: Follow the [implementation steps](clickhouse-decision.md#implementation-steps).

## 4. Queue system — Study and choose

Completed study documentation:

- [x] Prepare documentation: [Queue concepts and terminology](queue-technologies.md).
- [x] Prepare documentation: [Redis queue study](redis-queues.md).
- [x] Prepare documentation: [RabbitMQ study](rabbitmq-for-messaging.md).
- [x] Prepare documentation: [Kafka study](kafka-for-messaging.md).
- [x] Prepare documentation: [Options, tradeoffs, and selection criteria](queue-options-and-tradeoffs.md).
- [x] Prepare documentation: [Worker responsibilities and handoffs](messaging-worker-architecture.md).

- [x] Study Redis queues: Understand job queues, delayed jobs, retries, concurrency controls, and worker processing.
- [x] Study RabbitMQ: Understand acknowledgements, durable queues, routing, redelivery, and dead-letter queues.
- [x] Study Kafka: Understand event streams, partitions, consumer groups, ordering, and replay.
- [x] Compare the options: Evaluate operational complexity, throughput, ordering, reliability, observability, and expected scale. The comparison included OpenPing's former PostgreSQL-backed polling worker, since removed. See the [decision record](queue-decision.md).
- [x] Select the queue technology: RabbitMQ selected; see the [decision record](queue-decision.md).
- [ ] Define worker architecture: Separate campaign scheduling, audience preparation, message sending, webhook processing, and analytics ingestion where useful. *Partly done: webhook ingress, broadcast sending and the inbox job scheduler run as separate loops ([inbox 18.1](../inbox.md#181-processes-and-loops)); they still run inside each API process, and audience preparation still runs in the API request (Group 6).*

## 5. Number-level queueing and broadcast locking

This is a priority requirement.

Completed study documentation:

- [x] Prepare documentation: [Sender identity and scheduling](sender-scheduling.md).
- [x] Prepare documentation: [Distributed ownership, leases, and recovery](distributed-broadcast-locking.md).
- [x] Prepare documentation: [Campaign ordering and fairness](campaign-ordering-and-fairness.md).
- [x] Prepare documentation: [Concurrency verification plan, not executed results](sender-concurrency-testing.md).

- [x] Define the sender identity: Use the WhatsApp `phone_number_id` as the key for sender-level scheduling and locking.
- [x] Prevent overlapping broadcasts: Do not allow two campaigns using the same phone number ID to send concurrently.
- [x] Allow different numbers to operate independently: Campaigns using different sender IDs can run concurrently, subject to rate limits.
- [x] Build a per-number queue: Ensure jobs for a particular sender are processed according to the selected ordering and concurrency policy.
- [x] Implement distributed locking or serialized workers: Enforce the rule across all worker processes and API instances, not just in application memory.
- [x] Handle lock expiry and worker crashes: Prevent a stale lock from permanently blocking a sender, without allowing a second campaign to start prematurely.
- [ ] Add campaign ordering and fairness: Decide what happens when multiple campaigns wait for the same number. *Partly done: a campaign keeps its place between bounded slices (sender hold) and interactive chat is serviced between turns ([inbox 13.2](../inbox.md#132-bounded-campaign-slices)); the order among several waiting campaigns is not yet defined or tested.*
- [x] Test concurrency: Attempt to start two campaigns simultaneously for the same sender and verify that only one is active. See [`test_broadcast_consumer.py`](../../api/test_broadcast_consumer.py) and the [decision record](queue-decision.md#as-built).

## 6. Large audiences — Support 7 million contacts

Completed study documentation (the capacity target is not a verified support claim):

- [x] Prepare documentation: [Scale requirements and current bottlenecks](large-audience-requirements.md).
- [x] Prepare documentation: [Compact selection APIs and audience snapshots](audience-selection-and-snapshots.md).
- [x] Prepare documentation: [Bounded, resumable audience preparation](audience-preparation.md).
- [x] Prepare documentation: [Deduplication, account scope, and consent](audience-deduplication-and-consent.md).
- [x] Prepare documentation: [Database parameters, indexes, and query planning](large-campaign-database-performance.md).
- [x] Prepare documentation: [Bounded reporting and exports](large-campaign-reporting-and-exports.md).
- [x] Prepare documentation: [Capacity and boundary verification plan, not executed results](messaging-capacity-testing.md).

### Findings verified on 2026-10-19

The current broadcast creation flow has several separate scaling problems:

- [`BroadcastCreate.contact_ids`](../../api/modules/broadcasts/schemas.py) accepts an unbounded `list[int]`. A compact JSON array containing IDs `1` through `7,000,000` occupies 54,888,897 bytes (about 52.35 MiB), before other request fields and parsing overhead.
- [`create_broadcast`](../../api/modules/broadcasts/controller.py) expands selected IDs into `Contact.id.in_(body.contact_ids)`. Local query compilation confirmed that 32,767 IDs produce 32,768 bound parameters because the query also binds `owner_id`.
- Choosing `audience="all"` avoids the large ID payload, but the same controller loads every contact with `.all()`, builds a phone-number dictionary, and passes every unique phone number into one opt-out `IN (...)` query. With a non-null WABA ID, 32,767 phone numbers also produce 32,768 parameters.
- The controller builds all `BroadcastRecipient` ORM objects in one list and commits them before responding. Memory use and request duration grow with the audience size.
- The [RabbitMQ consumers](../../api/modules/broadcasts/consumer.py) process sends after recipient preparation. The [sender](../../api/modules/broadcasts/sender.py) uses chunks of 50 recipients, but audience preparation still happens inside the API request.

The installed asyncpg version, 0.31.0, limits a query to 32,767 arguments ([source](https://github.com/MagicStack/asyncpg/blob/v0.31.0/asyncpg/protocol/prepared_stmt.pyx#L129-L132)). PostgreSQL itself documents a limit of 65,535 query parameters ([documentation](https://www.postgresql.org/docs/16/limits.html)). Exceeding the driver limit causes a query/request failure; it does not by itself establish that the whole server crashes.

Verification covered code inspection, local query compilation, request validation with 40,000 IDs, and payload-size calculation. The database was unreachable during the read-only reproduction attempt. Actual memory exhaustion, request timeouts, and performance at 7 million contacts remain unmeasured.

### Work to plan and verify

- [ ] Define the scale target: Support an audience of 7 million contacts with explicit budgets for API response time, peak memory, preparation time, database storage, and reporting latency. Measure send throughput separately against provider limits.
- [ ] Define a compact audience API: Use server-side filters, saved segments, or an uploaded audience reference for large selections. Keep explicit ID lists bounded with a documented validation limit.
- [ ] Define audience snapshot rules: Decide when membership becomes fixed and how edits, deletions, and new contacts affect a scheduled or partially prepared campaign.
- [ ] Move audience preparation into background work: Return a campaign/job reference promptly and expose preparation progress and failures.
- [ ] Bound database query parameters: Replace unbounded contact-ID and phone-number `IN (...)` queries with suitable database-side selection, joins, staging tables, or bounded batches.
- [ ] Bound application memory: Read contacts and write recipients in bounded batches, or use database-side insertion. Avoid loading the entire audience or constructing millions of ORM objects at once.
- [ ] Preserve deduplication and consent: Deduplicate normalized phone numbers across the entire campaign, enforce owner/account scope, and re-check opt-outs before sending.
- [ ] Make preparation resumable: Persist progress and make batch retries idempotent so a restart cannot lose recipients or insert duplicates. Define when sending can start relative to preparation.
- [ ] Review indexes and query plans: Verify recipient claiming, sender scheduling, status aggregation, and pagination at the target row count.
- [ ] Keep reporting memory bounded: Stream exports and avoid loading all recipients into memory. Decide how large-campaign counts are computed efficiently.
- [ ] Test parameter boundaries: Cover selected audiences and all-contact opt-out checks around 32,767 bound parameters.
- [ ] Load-test 7 million contacts in an isolated environment with provider calls stubbed: Measure preparation, memory, database load, API responsiveness, reporting, pause/cancel, and restart recovery.
- [ ] Record capacity evidence: Document hardware, configuration, measured limits, and unresolved bottlenecks before claiming support for 7 million contacts.

## 7. Shared inbox

Detailed reference: [How the shared WhatsApp inbox works](../inbox.md). Live evidence: [22.4](../inbox.md#224-live-account-exchange-20-october-2026), run 20 October 2026 on Meta's test number through the development stack and an ngrok tunnel.

### Done

- [x] Implement signed webhook intake with durable RabbitMQ publication, raw archive and per-element processing.
- [x] Project inbound messages into one shared conversation per sender, linked to an existing contact; duplicates create one bubble. Live: 5 texts and 1 image arrived in order with no quarantine.
- [x] Shared unread and read watermark, with provider read acknowledgement. Live: unread cleared, read jobs `DONE`.
- [x] Text replies with required idempotency key, durable intent and one committed attempt. Live: `QUEUED → ACCEPTED → DELIVERED`; same key returned the same message.
- [x] Quoted replies send the target wamid as context. Live: verified in the dispatched payload.
- [x] Incoming media retrieval and authenticated download. Live: pending JPEG downloaded once media was enabled; 401 without login.
- [x] Outgoing image upload and send. Live: 8-bit PNG with caption delivered.
- [x] Reject outgoing images Meta would fail after accepting (16-bit/non-RGB PNG; CMYK, grayscale, 12-bit JPEG) at upload.
- [x] Contact linking: `INBOX_CONTACT_ACTOR_ID` configured; new senders get a contact, and senders first seen while linking was unavailable are linked on their next message. Live-verified.
- [x] Approved-template reply outside the 24-hour window: OpenPing blocks free text (409) and delivers an approved template with header/body/button values. Live-verified with a locally closed window.
- [x] Invalid template requests (missing values) return 422 without leaving a `STAGING` reservation that would block the conversation.
- [x] Operator receipt inspection and replay screen.
- [x] Regression: 56 inbox checks and 17 suites pass; broadcast pause/resume no longer skips contacts stopped before dispatch.

### Left

- [ ] Replace the short-lived user token with a non-expiring System User token, and use the intended production account rather than Meta's test number.
- [ ] Stable public HTTPS webhook instead of the ngrok tunnel (Group 1).
- [ ] Confirm Meta's own outside-window rejection (131047) with a number that has not messaged for 24 hours.
- [ ] Live-test outgoing audio, video, document and sticker; incoming formats other than JPEG; download after restart.
- [ ] Reactions: verify the version-specific contract, fix target eligibility and model reactions per actor before enabling `INBOX_REACTIONS_ENABLED`.
- [ ] Recovery for STAGING intents whose content never arrived, and UNKNOWN-send recovery tested live.
- [ ] Fault drills: process kills, multiple API processes, broker/ClickHouse/storage outages and five-minute job expiry.
- [ ] UI: drain change-feed `has_more`, keep drafts across reload, paginate contact/template selectors, bound thread memory, accessibility checks.
- [ ] Media storage beyond one host (object storage), backup/restore, orphan-scan cursor, expiry refresh in open threads.
- [ ] Retention/erasure policy for keys, attempts, receipts and consent; append-only operator audit; job/attempt console and alerts.
- [ ] Capacity gates from [inbox 24.6](../inbox.md#246-measure-the-actual-capacity-gates): 10M messages, 300–3,300 events/s, 50–500 agents, mixed six-million-contact campaign.
