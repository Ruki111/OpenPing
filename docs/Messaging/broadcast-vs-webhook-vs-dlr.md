# Broadcast vs. webhook vs. DLR

Reviewed: **19 October 2026**. OpenPing source baseline: **`aabcef9`** and the current working tree.

**A broadcast organizes outgoing sends. A webhook carries events back to OpenPing. A DLR is the delivery-status information inside some of those events.** They describe different parts of the same messaging workflow.

This guide compares the concepts, follows a broadcast through OpenPing, and explains how to interpret completion, delivery, failures, and retries. It documents existing behavior; suggested architecture changes are labeled separately.

## Contents

1. [Comparison](#1-comparison)
2. [Broadcast: the outgoing operation](#2-broadcast-the-outgoing-operation)
3. [Webhook: the event transport](#3-webhook-the-event-transport)
4. [DLR: evidence about a message](#4-dlr-evidence-about-a-message)
5. [How they interact in OpenPing](#5-how-they-interact-in-openping)
6. [Identifiers connect the workflow](#6-identifiers-connect-the-workflow)
7. [Three meanings of success](#7-three-meanings-of-success)
8. [Separate states and reporting](#8-separate-states-and-reporting)
9. [Failures, retries, and operator actions](#9-failures-retries-and-operator-actions)
10. [Queues, locking, and scale](#10-queues-locking-and-scale)
11. [Common questions and misconceptions](#11-common-questions-and-misconceptions)
12. [Source map and verification](#12-source-map-and-verification)

## 1. Comparison

| Question | Broadcast | Webhook | DLR |
| --- | --- | --- | --- |
| What is it? | An application operation that sends a message/template to an audience | An HTTP callback that reports an event | A report of an outgoing message's delivery/read/failure status |
| Who initiates it? | An authorized user/API action, then OpenPing's worker | Meta, after a subscribed event occurs | Meta generates the status information; a webhook transports it |
| Main direction | OpenPing → Meta → recipient | Meta → OpenPing | Delivery evidence flows back from Meta |
| Scope | A campaign/send run and many recipients | One HTTP request, potentially containing multiple updates | A particular message/attempt, with participant context for applicable group features |
| OpenPing entry point | `POST /broadcasts`, followed by the worker | GET/POST `/webhooks/whatsapp` | `statuses[]` in a `field="messages"` callback |
| Main identifiers | Broadcast ID, recipient ID | Receiving app/account context and identifiers inside each event | Provider message ID (`wamid`), WABA, sender/recipient context |
| Stored result today | Broadcast row and recipient rows | Recognized domain changes; no general raw-event inbox | Latest receipt and recipient projections |
| What does success mean? | Work was queued or sending work finished, depending on the stage | The endpoint acknowledged a callback | The provider reported a particular outcome |
| Is it a separate queue? | Uses the existing PostgreSQL-backed broadcast worker | Currently handled directly in API requests | Data processed by the listener, not a queue technology |

Meta's [messages reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages) shows both incoming messages and outgoing status reports inside the webhook system. The [status reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/status) defines the delivery outcomes.

## 2. Broadcast: the outgoing operation

In OpenPing, a broadcast represents **one run of one approved template to a chosen audience**. OpenPing supplies the audience selection, scheduling, deduplication, opt-out checks, progress, and operator controls.

The current template-broadcast implementation makes one provider send request per recipient. A single `POST /broadcasts` request does not become one provider request that delivers the whole campaign.

### Current creation flow

[`create_broadcast`](../../api/modules/broadcasts/controller.py#L271):

1. Resolve the authenticated user and configured WABA.
2. Check sending configuration and template sendability.
3. Load selected/all contacts and normalize phone numbers.
4. Deduplicate the audience by normalized phone number.
5. Exclude numbers already opted out.
6. Create the `Broadcast` and its `PENDING` recipients.
7. Commit the records and return the queued broadcast.

The worker later submits messages. Creating the broadcast successfully does not mean Meta has accepted every recipient's message.

Audience preparation currently happens inside the creation request. This matters for large audiences: background sending does not eliminate the separate request-size, query-parameter, and memory problems during preparation. See the [large-audience checklist](README.md#6-large-audiences--support-7-million-contacts).

### Worker responsibilities

The [RabbitMQ consumers](../../api/modules/broadcasts/consumer.py) receive due work, one queue per sending number, and the [sender](../../api/modules/broadcasts/sender.py) claims the broadcast and recipient chunks, checks configuration/opt-outs, makes provider requests, records results, and honors pause/cancel boundaries.

Its role is to **attempt sends safely and record what it knows**. It does not wait for every customer to open WhatsApp or read the message before finishing the send run.

## 3. Webhook: the event transport

A webhook is the mechanism Meta uses to tell OpenPing that something happened. The configured public callback URL routes to the API listener.

There are two HTTP interactions:

| Method | Purpose |
| --- | --- |
| GET | Verify the callback using `hub.mode`, `hub.verify_token`, and `hub.challenge` |
| POST | Deliver an event body authenticated with `X-Hub-Signature-256` |

The verification GET is setup traffic, not a message-delivery report. For normal POST validation, OpenPing computes the HMAC from the original body bytes and app secret before parsing JSON. The current development missing-secret bypass is documented in the [listener guide](openping-webhook-listener.md#5-post-signature-validation).

### Not every webhook is a DLR

| Callback contents | Classification |
| --- | --- |
| Customer sends “hello” | Incoming message event |
| Customer sends STOP | Incoming message event that OpenPing interprets as an opt-out |
| Template is approved/paused | Template lifecycle event |
| Template quality changes | Template quality event |
| Provider reports a message delivered/read/failed | DLR/status event |
| Provider marketing preference changes | Preference event; distinct from a typed STOP message |

Some provider events are not currently implemented by OpenPing. The [event catalog](whatsapp-webhook-event-types.md) distinguishes the documented surface from actual code coverage.

One callback can carry several entries, changes, messages, and statuses. There is no fixed one-callback-per-broadcast or one-callback-per-recipient rule.

## 4. DLR: evidence about a message

DLR means **delivery report**. In this guide, it includes the outgoing status reports describing sending, device delivery, reading, and failures.

Under the `messages` subscription field, Meta distinguishes:

```text
value.messages[] → incoming message content
value.statuses[] → outgoing message status information
```

The important statuses are:

| Provider status | Meaning |
| --- | --- |
| `sent` | Sent from Meta's servers; device delivery is not yet established |
| `delivered` | Reached the recipient's device |
| `read` | Displayed in the recipient's open chat; delivery is implied |
| `failed` | Sending or delivery failed; examine associated errors |
| `played` | Voice-message playback evidence for the applicable feature |

OpenPing currently maps the first four. It does not process `played` as a delivery status.

A read report is evidence about the identified message, not proof that the user understood it, clicked a link, bought something, or gave consent. An absent report means evidence is missing; it does not immediately prove failure or lack of reading.

Meta documents that READ can arrive without a separate DELIVERED notification. Therefore, read-confirmed recipients also count as delivery-confirmed. See the [DLR guide](whatsapp-delivery-reports.md) for payloads, errors, TTL, and metrics.

## 5. How they interact in OpenPing

```mermaid
sequenceDiagram
    participant U as Authorized OpenPing user
    participant A as Broadcast API
    participant D as PostgreSQL
    participant W as Broadcast worker
    participant M as Meta
    participant C as Customer
    participant H as Webhook listener
    U->>A: Create broadcast
    A->>D: Save broadcast and recipient rows
    A-->>U: Queued broadcast ID
    W->>D: Claim due broadcast and pending recipients
    W->>M: Send one template per recipient
    M-->>W: Send response and provider message ID
    W->>D: Persist accepted / failed / uncertain result
    M->>C: Attempt delivery
    M->>H: Signed webhook containing a DLR
    H->>D: Reconcile receipt and recipient status
    H-->>M: HTTP acknowledgment
    U->>A: Read broadcast progress
    A->>D: Query current recipient counts
    A-->>U: Worker status, counts, delivery outcome
```

The diagram shows a typical sequence. Customer delivery and callbacks can happen before OpenPing finishes saving its send response. Callback arrival order is not a reliable timeline of provider events.

### Step-by-step example

1. A user queues broadcast `42` for three recipients.
2. OpenPing creates three recipient rows, initially PENDING.
3. The worker claims them as IN_FLIGHT and sends three provider requests.
4. Successful responses assign provider IDs such as `wamid.A`, `wamid.B`, and `wamid.C`; OpenPing records acceptance as local SENT.
5. Meta reports READ for A and DELIVERED for B. No delivery confirmation for C has been observed yet.
6. The webhook listener updates A and B using their provider IDs.
7. The worker can already be COMPLETED, while current counts are READ 1, DELIVERED 1, SENT 1.
8. OpenPing reports `delivery_outcome="AWAITING_DELIVERY"` because C still lacks delivery evidence.

The broadcast groups the work. The webhook transports the later events. The DLR describes each reported message outcome.

## 6. Identifiers connect the workflow

| Identifier | Answers |
| --- | --- |
| Broadcast ID | Which OpenPing send run is this? |
| Broadcast recipient ID | Which audience member/recipient row is this? |
| Internal attempt ID | Which attempt is this? A dedicated historical attempt model is recommended but not present today |
| WABA ID | Which business account owns the message context? |
| `phone_number_id` | Which business sender is involved? |
| Provider message ID (`wamid`) | Which individual provider message is being reported? |

The status webhook normally does not carry OpenPing's broadcast ID. OpenPing connects the callback to the campaign through the provider ID stored on a recipient and the associated WABA.

Do not match a DLR solely by recipient phone number. One customer can be in several campaigns, several accounts can contact that customer, and a retry can produce a new provider ID.

### Early callbacks

OpenPing stores an unmatched `DeliveryReceipt` when a known status arrives before the recipient association exists. The sender later reconciles through the same receipt row.

If the response containing the provider ID is permanently lost, an unmatched receipt does not automatically reveal which uncertain send attempt it belongs to. A future correlation/attempt model must solve that association explicitly rather than guessing.

## 7. Three meanings of success

| Statement | Accurate interpretation |
| --- | --- |
| “The create-broadcast API succeeded” | Audience/recipient preparation committed and the broadcast was queued |
| “Meta accepted this send” | A provider message was accepted/identified for processing; delivery is still asynchronous |
| “The worker completed” | The worker finished its processing run; inspect per-recipient results |
| “The callback returned 200” | Our endpoint acknowledged that callback; this is not a customer-delivery status |
| “The message is delivered” | We have provider delivery evidence, directly or implied by READ |
| “The customer read it” | We have a read/display report for that message |

OpenPing's UI labels a COMPLETED broadcast **SEND FINISHED**, which helps separate worker completion from delivery.

### Current acceptance terminology

The sender records a response with a `wamid` as local `SENT`. Meta's own `sent` webhook is a later provider observation. The same local status can therefore originate from acceptance or a status callback.

Likewise, local FAILED can originate from payload validation, a send API rejection, or a failed DLR. The current row alone does not preserve a complete explanation of which event path produced every historical state.

The listener still has acknowledged-ignore branches; failed commit persistence now rolls back and returns 503. Its HTTP 200 is not a uniform guarantee that every callback element was durably saved. See the [listener response matrix](openping-webhook-listener.md#11-error-and-response-matrix).

## 8. Separate states and reporting

### 8.1 Campaign processing state

The current broadcast states include:

```text
QUEUED, SENDING, COMPLETED, FAILED, PAUSED, CANCELLED
```

These describe the campaign worker and operator controls. QUEUED can mean scheduled, waiting to start, or waiting for rate-limit backoff.

### 8.2 Recipient state

Current recipient buckets are:

```text
PENDING, IN_FLIGHT, SENT, DELIVERED, READ, FAILED, SKIPPED
```

IN_FLIGHT means a recipient was claimed and can include an active request. After interrupted/uncertain processing it can represent an unknown send outcome, displayed as **UNKNOWN**.

### 8.3 Callback transport outcome

HTTP 200/401/503/500 describe processing of the webhook HTTP request. They are not recipient delivery states. For example, an invalid signature can produce HTTP 401 without changing any recipient.

### 8.4 Worked reporting snapshot

Suppose a 100-recipient broadcast has finished its send run:

| Current recipient bucket | Count |
| --- | ---: |
| READ | 40 |
| DELIVERED | 30 |
| SENT | 20 |
| FAILED | 5 |
| SKIPPED | 5 |
| **Total** | **100** |

Then:

- Worker status can be **COMPLETED / SEND FINISHED**.
- Inclusive delivery-confirmed recipients: **70**, because READ also establishes delivery.
- Read-confirmed recipients: **40**.
- Twenty recipients still lack delivery confirmation.
- Five failures require their own context; five skipped recipients were not sent by this flow.
- The current `delivery_outcome` function returns **PARTIAL_FAILURE** for this snapshot.

These are current-state buckets, not a historical attempt ledger. Do not add an inclusive delivered count and an inclusive read count as if they were disjoint populations. Do not infer the historical provider-accepted attempt count from current buckets alone.

## 9. Failures, retries, and operator actions

### 9.1 The failing component matters

| Situation | Broadcast/send impact | Webhook/DLR impact |
| --- | --- | --- |
| Audience preparation fails | Broadcast may never be queued | No sends/DLRs from that unsuccessful creation |
| Template variable missing | Recipient can fail before a provider call | No provider DLR is required to establish that local failure |
| Provider explicitly rejects a send | Store rejection according to policy | A delivery callback is not required to record that response |
| Send request times out ambiguously | Acceptance may be unknown | A callback may still arrive; prevent blind resend |
| Provider accepts, then cannot deliver | Worker may already have finished | Later FAILED DLR updates the message outcome |
| Callback endpoint is unavailable | Sending can continue independently | Delivery evidence can be delayed, retried, or eventually lost |
| Invalid signature | Do not trust/update from that request | Transport rejection is not a customer delivery failure |
| Customer replies STOP | Future sends should respect opt-out state | Incoming webhook, not a delivery report |

### 9.2 Three retry operations

| Retry | Who performs it? | What repeats? |
| --- | --- | --- |
| Broadcast/send retry | OpenPing worker/operator | Another outbound send attempt for eligible work |
| Webhook redelivery | Meta | A notification HTTP request |
| Internal event processing retry | Our event worker, if implemented | Processing of an already durably received callback |

Webhook duplicates must not cause duplicate sends. OpenPing's ordinary resume targets PENDING recipients; UNKNOWN recipients require explicit opt-in before release. FAILED recipients are not automatically retried by ordinary resume.

Callback retries and message-delivery TTL are also different clocks. The detailed [DLR guide](whatsapp-delivery-reports.md#7-missing-reports-ttl-and-uncertainty) explains why a webhook outage, an expired campaign lease, and an expired provider message are different conditions.

### 9.3 Pause/cancel does not retract accepted messages

OpenPing stops a sending broadcast after its current chunk boundary. Already submitted/accepted messages can still progress to delivered/read or failed.

The receipt application code does not restrict updates to SENDING broadcasts. Legitimate callbacks can therefore update already-sent recipients after the broadcast becomes PAUSED, CANCELLED, or COMPLETED.

Cancelling controls future dispatch; it does not recall messages already accepted by Meta or make their later DLRs invalid. A cancelled campaign can have delivered recipients alongside unsent recipients.

### 9.4 Duplicate and out-of-order observations

OpenPing's receipt projection uses `SENT < FAILED < DELIVERED < READ`, with WABA checks and conditional updates. That preserves stronger delivery evidence against late lower-level events.

This protects a current-state projection. It does not supply a complete immutable event history or solve ordering for every other webhook family, such as STOP/START preferences or template lifecycle changes.

## 10. Queues, locking, and scale

### 10.1 Current implementation

| Work | Current OpenPing mechanism |
| --- | --- |
| Audience preparation | Runs inside the create-broadcast request |
| Outgoing broadcast scheduling | PostgreSQL rows, a 15-second scheduler, and RabbitMQ queues per sending number |
| Sending | Recipient chunks with bounded concurrency |
| Incoming callbacks | Direct FastAPI request processing |
| Delivery tracking | Receipt/recipient database updates during callback handling |
| Reporting | Queries derived recipient counts |

The outgoing queue is not a queue of incoming webhook events. The existing receipt table is a projection/reconciliation mechanism, not a general callback inbox.

Recommended future separation is: durable audience preparation, sender scheduling, durable webhook acceptance, event processing, and analytics ingestion. This does not require choosing a broker before understanding the workload; a PostgreSQL inbox/outbox can be a valid starting point.

### 10.2 Per-number exclusivity is a separate requirement

The current worker runs one broadcast at a time **per process**, and the sender atomically claims a particular broadcast row. That is not a distributed lock keyed by `phone_number_id` across different broadcast rows and multiple API processes.

The requirement “never run overlapping campaigns for the same sender” needs an explicit sender-level scheduling/locking design and concurrency tests. Neither DLR processing nor callback authentication enforces that outgoing rule.

### 10.3 Seven-million-recipient capacity spans several stages

| Stage | Capacity concern |
| --- | --- |
| Preparation | Giant ID lists, parameter limits, contact/recipient memory, request duration |
| Sending | Provider limits, sender fairness, concurrency, restart safety |
| Callback ingress | Event rate, batch size, signature verification, body limits, acknowledgment latency |
| DLR processing | Database writes, contention, unmatched receipts, duplicate/reordered events |
| Reporting/history | Query cost, retention, exports, attempt/event analytics |

Improving one stage does not validate the others. A fixed number of outgoing recipients also does not imply a fixed number of callback HTTP requests: events can be skipped, batched, retried, and supplemented by replies or other notifications.

No throughput/load test in this comparison establishes 7-million-recipient readiness.

## 11. Common questions and misconceptions

| Question or claim | Correct interpretation |
| --- | --- |
| “Is webhook another word for broadcast?” | No. Broadcast is outgoing orchestration; webhook is an incoming event mechanism |
| “Is DLR a separate endpoint we must deploy?” | In this integration, status data arrives through the existing WhatsApp webhook endpoint |
| “Every webhook is a delivery report” | Incoming messages, templates, preferences, and account events are also webhooks |
| “The broadcast create response proves messages were sent” | It proves the current preparation/queue operation succeeded |
| “COMPLETED means all customers received it” | It describes worker processing; inspect recipient outcomes |
| “Webhook HTTP 200 means customer delivery” | It acknowledges callback receipt/handling, not customer-device delivery |
| “There must be a delivered event before a read event” | READ can imply delivery without a separate DELIVERED callback |
| “No DLR means we should resend immediately” | Missing evidence and ambiguous acceptance require investigation and explicit retry policy |
| “Pausing means later delivery events are wrong” | Already submitted messages can legitimately produce later receipts |
| “A STOP reply is a failed DLR” | It is an inbound message that updates preference state |
| “The outgoing queue makes webhook processing durable” | The two paths have different storage and recovery requirements |
| “Matching by phone is sufficient” | Associate provider IDs with the correct account, sender, recipient, and attempt |

## 12. Source map and verification

### OpenPing code

| Source | Relationship documented |
| --- | --- |
| [`broadcasts/controller.py`](../../api/modules/broadcasts/controller.py) | Broadcast preparation, operator actions, recipient counts, `delivery_outcome` |
| [`broadcasts/consumer.py`](../../api/modules/broadcasts/consumer.py) | Per-number RabbitMQ consumers and the due-work scheduler |
| [`broadcasts/sender.py`](../../api/modules/broadcasts/sender.py) | Atomic broadcast claim, recipient dispatch, response classification, early receipt reconciliation |
| [`whatsapp/client.py`](../../api/modules/whatsapp/client.py) | Individual provider send requests |
| [`webhooks/route.py`](../../api/modules/webhooks/route.py) | Verification and callback entry points |
| [`webhooks/controller.py`](../../api/modules/webhooks/controller.py) | Signature validation, event dispatch, status/inbound/template handling |
| [`broadcasts/delivery.py`](../../api/modules/broadcasts/delivery.py) | Receipt projection and WABA-scoped recipient updates |
| [`broadcasts/model.py`](../../api/modules/broadcasts/model.py) | Campaign, recipient, and receipt records |
| [`frontend delivery helpers`](../../frontend/src/routes/dashboard/broadcasts/-delivery.tsx) | SEND FINISHED/UNKNOWN labels and current-state visualization |

### Provider references

- [WhatsApp webhook overview](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/overview): notifications and subscriptions.
- [Messages webhook reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages): incoming messages versus outgoing statuses.
- [Status webhook reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/status): delivery/read/failure meanings and omitted intermediate reports.
- [Create a webhook endpoint](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/create-webhook-endpoint): verification, signatures, and HTTP acknowledgment.

These official sources were retrieved during the preceding messaging research. This comparison also rechecked the relevant current repository paths. It is a conceptual/code walkthrough, not a new live broadcast, provider subscription change, or database concurrency/load test.

The worked examples use synthetic records. Completion of this study means the differences and interactions have been documented; it does not mean all recommended architecture or production-readiness work has been implemented.
