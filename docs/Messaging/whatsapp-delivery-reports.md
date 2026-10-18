# WhatsApp delivery reports: delivery, read receipts, failures, and OpenPing

Research date: **19 October 2026**. OpenPing source baseline: **`aabcef9`** and the current working tree.

A **delivery report (DLR)** is evidence about what happened to an outgoing message. Meta delivers that evidence asynchronously through signed webhook callbacks. An accepted API request, a successfully received webhook, and a message delivered to a customer's device are three separate facts.

This guide explains Meta's documented status behavior, OpenPing's actual storage/reporting logic, and the work needed for reliable delivery analytics. Proposed changes are labeled as recommendations.

Related guides: [webhook integration](whatsapp-webhooks.md), [event catalog](whatsapp-webhook-event-types.md), and [OpenPing listener walkthrough](openping-webhook-listener.md).

## Contents

1. [The three acknowledgments](#1-the-three-acknowledgments)
2. [Provider statuses and what they prove](#2-provider-statuses-and-what-they-prove)
3. [How a DLR reaches OpenPing](#3-how-a-dlr-reaches-openping)
4. [Payload fields and examples](#4-payload-fields-and-examples)
5. [Failure reports and retry decisions](#5-failure-reports-and-retry-decisions)
6. [Ordering, duplicates, and early receipts](#6-ordering-duplicates-and-early-receipts)
7. [Missing reports, TTL, and uncertainty](#7-missing-reports-ttl-and-uncertainty)
8. [Outgoing read reports versus marking incoming messages read](#8-outgoing-read-reports-versus-marking-incoming-messages-read)
9. [OpenPing storage and reconciliation](#9-openping-storage-and-reconciliation)
10. [Campaign reporting and metrics](#10-campaign-reporting-and-metrics)
11. [Recommended data and processing design](#11-recommended-data-and-processing-design)
12. [Testing and operational diagnosis](#12-testing-and-operational-diagnosis)
13. [Sources and verification limits](#13-sources-and-verification-limits)

## 1. The three acknowledgments

| Observation | What it proves | What it does not prove |
| --- | --- | --- |
| Send API returns a message ID (`wamid`) | Meta accepted/identified the outgoing message for processing | Customer-device delivery or reading |
| Our webhook endpoint returns HTTP 200 | Our endpoint acknowledged that callback request | That every message in a campaign was delivered, or every callback element was retained correctly |
| A valid `delivered` or `read` callback is processed | Provider-confirmed delivery/read evidence for the identified message | That other recipients or attempts succeeded |

The [Messages API reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/reference/whatsapp-business-phone-number/message-api) distinguishes response states such as `accepted` and `held_for_quality_assessment`. The [status callback reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/status) defines later delivery outcomes.

There is also a separate **campaign worker status**. A worker can finish processing while some recipients are rejected, awaiting delivery, or uncertain. OpenPing exposes that distinction through recipient counts and `delivery_outcome`.

```mermaid
sequenceDiagram
    participant S as OpenPing sender
    participant M as Meta
    participant U as Customer device
    participant W as OpenPing webhook listener
    participant D as Database
    S->>M: Submit outgoing message
    M-->>S: Acceptance / wamid
    M->>U: Attempt delivery
    M->>W: Signed messages callback with status
    W->>D: Reconcile receipt and recipient
    D-->>W: Commit
    W-->>M: HTTP 200 acknowledgment
```

This is a typical sequence, not a strict ordering guarantee. A webhook can arrive before the sender saves its response, and status notifications can be delayed or reordered.

## 2. Provider statuses and what they prove

### 2.1 Status definitions

Meta reports these values inside `value.statuses[]` under the **`messages`** subscription field:

| Provider status | Meaning | Correct interpretation |
| --- | --- | --- |
| `sent` | Message sent from Meta's servers | Sending progressed; customer-device delivery is not yet established |
| `delivered` | Message delivered to the recipient's device | Device delivery is confirmed |
| `read` | Message displayed in the recipient's open WhatsApp chat | Read/display evidence; delivery is implied |
| `failed` | Message could not be sent or delivered | Examine the associated error details |
| `played` | First playback of a voice message by the recipient's device | Playback evidence for the applicable voice feature |

Source: [official status reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/status).

Keep playback separate from the text-message delivery progression. OpenPing currently maps only `sent`, `delivered`, `read`, and `failed`; it ignores `played` and unknown status values.

### 2.2 Read implies delivered; intermediate reports can be absent

Meta documents that a message can become delivered and read together while the recipient already has the chat open. In that case, it can omit the separate delivered webhook.

Therefore:

- Accept a direct transition to `READ`.
- Include `READ` recipients in an inclusive delivered count.
- Do not require a prior `sent`/`delivered` callback before accepting stronger evidence.
- Do not fabricate a precise delivered timestamp if only a read timestamp was observed.

### 2.3 What silence means

No read report means **no read confirmation observed**. It is not proof that the message was unread, ignored, or unwanted. No delivery report likewise does not immediately prove failure: the device may be unavailable, processing may be delayed, or our callback path may have a problem.

A read report is also not evidence of comprehension, consent, a click, an order, or a conversion. Those require separate product signals.

The user-facing WhatsApp Help Center discusses read-receipt settings, but its full page body was not readable during this research. This guide does not infer detailed privacy or client-specific guarantees from an absent callback.

## 3. How a DLR reaches OpenPing

### 3.1 Subscription and authentication

Incoming customer messages and outgoing DLRs both arrive under `field="messages"`. Enable that field, verify the callback URL, and subscribe the correct Meta app to the WABA. There are no separate subscriptions named `sent`, `delivered`, `read`, or `failed`.

Meta POSTs the callback to the configured public endpoint. OpenPing's internal path is:

```text
POST /webhooks/whatsapp
    → verify X-Hub-Signature-256 over original body bytes
    → parse the WABA envelope
    → collect statuses by entry WABA ID
    → normalize and reconcile each receipt
    → commit
    → return acknowledgment
```

The listener uses an HMAC-SHA256 calculated with the configured app secret. DLRs should not update operational state merely because a JSON body claims `status="read"`. The [listener guide](openping-webhook-listener.md) documents the actual checks, development bypass, and error branches.

### 3.2 Correlation keys

| Identifier | Role |
| --- | --- |
| Receiving app context | Choose trusted signature credentials |
| `entry[].id` | WABA identity for ordinary message callbacks |
| `metadata.phone_number_id` | Business sender identity |
| `statuses[].id` | Outgoing provider message ID; normally matches the send response's `messages[].id` |
| `statuses[].recipient_id` | Recipient identity; not a campaign ID |
| Internal attempt ID | Identify which application send attempt the provider message belongs to |

Use IDs as strings. A customer can appear in multiple campaigns/accounts, and the same recipient can have more than one attempt. Phone number alone is insufficient for matching a delivery report.

## 4. Payload fields and examples

### 4.1 A delivered callback

The following fixture uses synthetic identifiers:

```json
{
  "object": "whatsapp_business_account",
  "entry": [
    {
      "id": "WABA_EXAMPLE",
      "changes": [
        {
          "field": "messages",
          "value": {
            "messaging_product": "whatsapp",
            "metadata": {
              "display_phone_number": "BUSINESS_NUMBER_EXAMPLE",
              "phone_number_id": "PHONE_ID_EXAMPLE"
            },
            "statuses": [
              {
                "id": "wamid.OUTGOING_EXAMPLE",
                "status": "delivered",
                "timestamp": "1792368010",
                "recipient_id": "CUSTOMER_EXAMPLE"
              }
            ]
          }
        }
      ]
    }
  ]
}
```

Loop over every entry, change, and status. One HTTP callback can contain several updates. `statuses` describes delivery information; it does not reproduce the outgoing message's full content.

### 4.2 Read and failure status items

These are individual elements for the same `statuses[]` location:

```json
{
  "id": "wamid.OUTGOING_EXAMPLE",
  "status": "read",
  "timestamp": "1792368020",
  "recipient_id": "CUSTOMER_EXAMPLE"
}
```

```json
{
  "id": "wamid.FAILED_ATTEMPT_EXAMPLE",
  "status": "failed",
  "timestamp": "1792368030",
  "recipient_id": "CUSTOMER_EXAMPLE",
  "errors": [
    {
      "code": 131049,
      "title": "Synthetic example of a provider marketing-delivery restriction",
      "message": "Keep the original provider message in stored event data",
      "error_data": {"details": "Keep the original provider details here"}
    }
  ]
}
```

The numeric code is documented by Meta; explanatory strings in this fixture are synthetic. Preserve the actual provider response, not these example labels.

### 4.3 Field interpretation

| Field | Meaning | Handling recommendation |
| --- | --- | --- |
| `id` | Provider message ID | Match the correct account and attempt |
| `status` | Provider status value | Apply a documented state projection |
| `timestamp` | Unix event timestamp, generally represented as a string | Parse safely; preserve the original and a normalized UTC value |
| `recipient_id` | Recipient identifier | Retain for diagnostics and consistency checks |
| `errors[]` | Failure details | Preserve the entire list and numeric codes |
| `biz_opaque_callback_data` | Optional application correlation value supplied on send | Correlate to internal context; it does not make retries idempotent |
| `conversation` | Optional/version-dependent conversation information | Do not require it in every callback |
| `pricing` | Optional pricing metadata | Record when present; avoid inferring an entire bill from a status name |
| Group/participant properties | Feature-specific group delivery scope | Keep participant outcomes distinct |

The current [status reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/status) documents version-dependent conversation/pricing fields. Older conversation-based-pricing examples should not become universal schema requirements. In particular, optional fields can appear on one status notification and be absent from another for the same message.

### 4.4 Errors outside DLRs

The [messages reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages#errors) also describes `value.errors[]` for system/app/account errors and `messages[].errors[]` for incoming-message errors. Those are not automatically failed outgoing DLRs. Route them according to their own location and resource context.

## 5. Failure reports and retry decisions

### 5.1 Three different failure stages

| Stage | Example | Evidence available |
| --- | --- | --- |
| Before a provider request | Missing template variable | Local validation failed; no send was attempted |
| During the send API call | Explicit rejection or ambiguous timeout | HTTP response/error or uncertain transport result |
| After provider acceptance | A later `failed` status | Asynchronous delivery-failure report for the provider ID |

OpenPing currently uses local `FAILED` for several definitive failure sources. A row marked `FAILED` is therefore not necessarily evidence that Meta sent a `failed` webhook.

### 5.2 Useful provider error examples

The [official error-code reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/support/error-codes) is the authority for interpretation. Codes can apply to different API/error paths; not every code in that reference is guaranteed to appear in a DLR.

| Code | Documented issue | Response to investigate |
| --- | --- | --- |
| `130429` | Throughput limit reached | Reduce send rate and follow controlled retry policy |
| `131056` | Too many messages to the same recipient in a short period | Apply per-recipient pacing |
| `131048` | Sending restricted due to prior quality/spam signals | Review quality and sending behavior; avoid repeated immediate attempts |
| `131026` | Message undeliverable for multiple possible recipient/client reasons | Investigate the actual details; it does not identify one universal cause |
| `131047` | Outside the customer-service reply window | Use the appropriate approved template flow |
| `131049` | Marketing ecosystem/per-user delivery restriction | Do not repeatedly resend immediately; consult the documented delay/limits |
| `131050` | Recipient stopped marketing messages from the business | Enforce the marketing preference; do not retry marketing delivery blindly |
| `131053` | Media used in the outgoing message could not be uploaded | Inspect actual media/type/provider details |
| `132000` | Template parameter count mismatch | Fix the request/template mapping |
| `132001` | Template missing, wrong language, or not approved | Reconcile template identity and approval |
| `132015` | Template paused | Resolve template state before retrying |

Preserve error context and resource scope. For example, `131052` concerns downloading media sent by a user; it should not be mislabeled as a generic outgoing DLR failure. Likewise, do not guess that every undeliverable result means the user blocked the business.

### 5.3 Current OpenPing send classification

Sources: [`_send_one`, `_is_transient`, `_is_unknown_outcome`](../../api/modules/broadcasts/sender.py).

| Observed send result | Current recipient status | Automatic behavior |
| --- | --- | --- |
| Local payload construction fails | `FAILED` | No provider request for that recipient |
| Explicit throttle recognized by code/status | `PENDING` | Stop/back off the broadcast, then retry pending work |
| Network uncertainty, missing error code, or selected HTTP timeouts/5xx | `IN_FLIGHT` | Keep outcome uncertain; ordinary resume skips it |
| Other definite provider rejection | `FAILED` | Ordinary resume leaves it alone |
| Success response with provider message ID | `SENT` | Await delivery evidence |
| Success response without provider message ID | `IN_FLIGHT` | Outcome remains uncertain |

The code's transient set includes HTTP 429 and error codes `4`, `80007`, `130429`, `131056`, and `133016`. This is OpenPing's current retry policy, not a universal Meta guarantee that every such condition is appropriate for every message retry. The current official description of `133016` is registration/deregistration throttling; review that entry before expanding messaging retry behavior around it.

`_send_one` reads the returned provider ID but does not preserve response `message_status`. An ID accompanied by `held_for_quality_assessment` still becomes local `SENT`. That is another reason not to equate local `SENT` with a received provider `sent` report.

### 5.4 Resume is not “resend everything”

[`retry_broadcast`](../../api/modules/broadcasts/controller.py#L593) normally requeues only pending recipients. It leaves accepted, delivered, read, failed, and uncertain recipients alone.

An explicit `include_unknown=true` can release `IN_FLIGHT` recipients for another attempt. The UI asks the operator to confirm because the original message may already have been accepted or delivered. A resend can create duplicates and may incur additional provider charges under the applicable pricing rules.

Webhook redelivery only repeats the event notification. It must not automatically create a new send attempt.

## 6. Ordering, duplicates, and early receipts

### 6.1 Delivery evidence is not arrival order

Examples a receiver must tolerate:

```text
READ → SENT
FAILED → READ → FAILED
DELIVERED → duplicate DELIVERED
READ before the sender commits its wamid
```

A late `sent` must not undo a read. A previously observed failure should not erase later credible delivery evidence for the same attempt. This is an application projection policy layered over preserved provider events.

Meta explicitly documents duplicate callbacks and the omitted-delivered case. Network delays, retries, and concurrent requests are also reasons to avoid depending on HTTP arrival order.

### 6.2 OpenPing's current reducer

[`broadcasts/delivery.py`](../../api/modules/broadcasts/delivery.py) assigns:

```text
SENT = 1
FAILED = 2
DELIVERED = 3
READ = 4
```

Receipt upserts advance only to a stronger priority for the same WABA. Recipient application also uses a conditional priority comparison.

Consequences:

- READ survives late SENT/FAILED.
- Confirmed delivery/read can supersede earlier failure and clear failure details.
- Repeated equal-priority updates do not advance the receipt.
- A second FAILED with different error details does not become a complete new history entry.

This reducer is not a generic ordering for `played`, calls, imported history, or every future provider status. Keep new semantics explicit.

### 6.3 Early callback reconciliation

The listener stores a `DeliveryReceipt` even when it cannot yet match a broadcast recipient. The sender's [`_persist_outcomes`](../../api/modules/broadcasts/sender.py#L193) uses the same receipt row before writing its final outcome.

Example:

```text
1. Provider accepts message and assigns wamid.X.
2. READ callback arrives before the send response is committed.
3. Webhook commits a READ receipt for wamid.X.
4. Sender records its accepted send using wamid.X.
5. Shared reconciliation preserves READ on the recipient.
```

This handles early callbacks **when the sender eventually knows the provider ID**. If a send response is lost and no `wamid` is recorded, storing an unmatched receipt alone does not identify which uncertain recipient/attempt it belongs to. OpenPing currently does not send a separate opaque attempt-correlation value to solve that association.

### 6.4 Deduplication keys

Recommended event-history identity includes account/app scope, message/attempt identity, status, provider event time, and relevant participant context. Do not use `wamid` alone to deduplicate the entire stream: one message legitimately has multiple statuses.

Keep exact-body transport deduplication separate from semantic event deduplication. The same event can appear inside a different batch. Side effects such as alerts, automations, and analytics publication need idempotency as well as state updates.

## 7. Missing reports, TTL, and uncertainty

### 7.1 Different clocks serve different purposes

| Clock | What it controls |
| --- | --- |
| Message TTL | How long WhatsApp attempts to deliver the outgoing message |
| Webhook retry window | How long Meta retries delivering an event callback to our endpoint |
| OpenPing request timeout | How long a send HTTP operation waits before its outcome may become uncertain |
| Worker lease | When abandoned campaign work can be reclaimed |
| Application confirmation SLA | When we flag a recipient as overdue for investigation |

These are not interchangeable. Expiring an internal worker lease does not establish that the recipient never received a message.

### 7.2 Message validity / TTL

Meta's [template TTL guide](https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/time-to-live) describes defaults and configurable ranges by category and sending product. At research time, its table lists:

| Category | Documented default | Important qualification |
| --- | --- | --- |
| Authentication | 10 minutes | Older templates created before the documented October 2024 cutoff can retain a 30-day default |
| Utility | 30 days | Custom TTL is supported through the applicable Cloud API template configuration |
| Marketing | 30 days | Custom TTL compatibility is tied to Marketing Messages API |

Consult the current guide for supported ranges and actual template configuration. Do not assume every message has a universal 30-day or seven-day validity period.

Meta documents dropping messages that exceed their effective TTL and recommends allowing a small buffer for delayed callbacks when inferring expiry. For reporting, distinguish that **expiry inference** from an explicit provider `failed` event. If our callback pipeline was broken, lack of stored delivery evidence is also an observation gap.

An internal state such as `EXPIRED_UNCONFIRMED` would be an application design, not a new Meta status value. Preserve late stronger evidence and record the basis for the inference.

### 7.3 Callback retries

The [WhatsApp overview](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/overview) and [endpoint guide](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/create-webhook-endpoint) document retries for failed webhook delivery for up to seven days, with decreasing frequency, and possible duplicates. They also state that historical webhook notifications cannot be fetched through an API.

That retry window concerns **our HTTP callback endpoint**, not message delivery to the user. A listener returning 200 after ignoring a callback can suppress further provider retry for that delivery. OpenPing now returns 503 after commit integrity failures so unpersisted work can be retried. See the actual branches in the [listener walkthrough](openping-webhook-listener.md#11-error-and-response-matrix).

### 7.4 Practical overdue policy

Recommended behavior:

1. Keep accepted-but-unconfirmed and ambiguous-send outcomes distinct.
2. Check ingress, signatures, subscription routing, receipt persistence, and queue/processing lag.
3. Use the actual product/template TTL when evaluating expiry.
4. Label a missing observation as uncertain or inferred, rather than inventing a DLR.
5. Reprocess retained local events and reconcile associations.
6. Require an explicit resend decision when acceptance is uncertain.

OpenPing does not implement a general provider-ID status lookup or a full receipt-expiry workflow. Do not design recovery around an assumed universal `GET /wamid` endpoint. The documented historical webhook limitation makes our own durable event retention important.

## 8. Outgoing read reports versus marking incoming messages read

These are opposite directions:

| Operation | Direction | Meaning |
| --- | --- | --- |
| Receive `statuses[].status="read"` | Customer read/displayed a message we sent | Record outgoing read evidence |
| Send a mark-as-read request | Our business acknowledges a message the customer sent | Update the customer's view of our incoming-message acknowledgment |

Meta's [mark-as-read guide](https://developers.facebook.com/documentation/business-messaging/whatsapp/messages/mark-message-as-read) uses the **incoming** provider message ID:

```http
POST /GRAPH_VERSION/PHONE_NUMBER_ID/messages
Authorization: Bearer BUSINESS_ACCESS_TOKEN
Content-Type: application/json

{
  "messaging_product": "whatsapp",
  "status": "read",
  "message_id": "wamid.INCOMING_CUSTOMER_MESSAGE"
}
```

The guide documents a 30-day period for marking incoming messages read and that marking a message can mark earlier messages in that conversation read as well.

Calling this API with an incoming message ID does not cause the customer to read our outgoing campaign message. It must not be used to manufacture a campaign `READ` state. The reviewed OpenPing listener does not implement a general mark-as-read/chat-inbox workflow.

## 9. OpenPing storage and reconciliation

### 9.1 Current records

| Record | Current role |
| --- | --- |
| `Broadcast` | Campaign processing state, template snapshot, WABA, recipient total, schedule |
| `BroadcastRecipient` | Current recipient status, provider ID, error information, local update time |
| `DeliveryReceipt` | Latest receipt projection keyed by provider message ID, including WABA, status, error, local update time |

Sources: [`model.py`](../../api/modules/broadcasts/model.py), [`sender.py`](../../api/modules/broadcasts/sender.py), [`delivery.py`](../../api/modules/broadcasts/delivery.py).

`DeliveryReceipt.SENT` can be seeded by the sender after acceptance. Its presence is not proof that Meta emitted a `sent` callback. The model does not record the source of that projection update.

### 9.2 Listener transformation

[`_handle_status`](../../api/modules/webhooks/controller.py#L212):

1. Requires list-shaped statuses and a non-empty WABA context.
2. Keeps dictionary entries with an ID and sorts by provider ID.
3. Lowercases provider status and maps the four supported values.
4. For FAILED, keeps the first error code and chooses details/title/message as explanation.
5. Calls `record_status` and applies the effective receipt to matching recipients.

WABA-scoped recipient application prevents a callback from another WABA from updating that broadcast's recipient. The broader listener does not yet implement complete app/WABA/phone authorization for every event type; see the listener guide.

### 9.3 Data currently lost or not modeled

- Original callback bytes and immutable status-event history.
- Provider event timestamps and distinct sent/delivered/read observation times.
- Full error arrays, optional pricing/conversation metadata, and opaque callback correlation.
- Receiving sender phone ID on the receipt record.
- Separate application attempt rows with all historical provider IDs.
- Explicit provenance distinguishing local acceptance from provider-sent evidence.

Recipient `updated_at` is a local mutation time. Receipt `updated_at` is a local projection-write time, and equal-priority events may leave it unchanged. Neither is a reliable substitute for Meta's delivery/read event timestamp or the time of every callback received.

### 9.4 Existing reliability controls and limits

Existing: conditional receipt upserts, WABA-scoped recipient updates, consistent provider-ID lock ordering, early-callback reconciliation, and derived current-state counts.

Limits: no full replay inbox, no general event ledger, no complete attempt history, and some failures/unknown values can be acknowledged without retaining the original callback. The listener's narrow commit-integrity catch is documented separately; not every received HTTP request becomes a durable DLR event.

## 10. Campaign reporting and metrics

### 10.1 Current recipient states are exclusive buckets

OpenPing's buckets include:

```text
PENDING, IN_FLIGHT, SENT, DELIVERED, READ, FAILED, SKIPPED
```

A recipient normally occupies one current bucket. Therefore the `DELIVERED` bucket excludes rows already advanced to `READ`. Use `DELIVERED + READ` for an inclusive delivery count.

`IN_FLIGHT` is displayed as **UNKNOWN** by the [frontend delivery helpers](../../frontend/src/routes/dashboard/broadcasts/-delivery.tsx). During active sending it can also mean a claimed request is still executing; once processing stops it can represent an uncertain send outcome. Do not label every active in-flight request a confirmed failure.

### 10.2 Exact `delivery_outcome` precedence

Source: [`delivery_outcome`](../../api/modules/broadcasts/controller.py#L141).

| First matching condition | Returned outcome |
| --- | --- |
| Any PENDING | `PENDING` |
| Any IN_FLIGHT | `UNKNOWN` |
| Any FAILED and any SENT/DELIVERED/READ | `PARTIAL_FAILURE` |
| Any FAILED and no SENT/DELIVERED/READ | `FAILED` |
| Any remaining SENT | `AWAITING_DELIVERY` |
| Any DELIVERED or READ | `DELIVERED` |
| Otherwise, any SKIPPED | `SKIPPED` |
| No counts | `PENDING` |

This is a compact summary, not a full report:

- PENDING/UNKNOWN can take precedence over failures that are also present.
- All READ recipients still return aggregate `DELIVERED`; inspect the counts for reads.
- DELIVERED plus SKIPPED can return `DELIVERED`, even though skipped recipients were not delivered.
- SENT plus READ returns `AWAITING_DELIVERY` while some recipients still lack delivery evidence.

The API returns counts alongside this outcome. The frontend also labels completed worker status **SEND FINISHED**, preserving the distinction between processing and delivery.

### 10.3 Example reporting snapshot

Suppose a fixed campaign audience currently has:

| Bucket | Recipients |
| --- | ---: |
| PENDING | 100 |
| IN_FLIGHT | 50 |
| SENT | 200 |
| DELIVERED | 300 |
| READ | 250 |
| FAILED | 80 |
| SKIPPED | 20 |
| **Total** | **1,000** |

Then:

- Inclusive delivery-confirmed recipients: **550**.
- Read-confirmed recipients: **250**.
- Current accepted/success-evidence buckets (`SENT + DELIVERED + READ`): **750**.
- OpenPing's aggregate outcome: **PENDING**, because that condition comes first.

Do not interpret 750 as the historical count of every provider-accepted attempt. A recipient can have been accepted and later moved into FAILED, and the current schema does not preserve every attempt.

### 10.4 Rates need an explicit denominator

Recommended recipient-level metrics for a fixed cohort:

```text
Delivery-confirmation rate = recipients with delivery/read evidence / selected eligible cohort
Read-confirmation rate     = recipients with read evidence / selected eligible cohort
Read among delivered      = recipients with read evidence / recipients with delivery/read evidence
```

Specify whether the cohort includes skipped/cancelled recipients, the observation cutoff, and how retries are attributed. Avoid dividing recipient counts by attempt counts, or presenting a provisional rate as a final campaign result. Handle zero denominators explicitly.

Separate delivery failure, local validation failure, explicit API rejection, pending confirmation, and ambiguous acceptance if product reporting needs those distinctions. The existing FAILED bucket alone cannot recover all of that history.

### 10.5 Latency measurements

With preserved provider timestamps, proposed metrics include provider-sent to delivered, provider-sent to read, callback event to receipt, and receipt to processing.

Keep clock domains explicit: a provider timestamp and our server clock can differ. A callback can arrive before the local send response is saved. Do not calculate meaningful delivery latency solely by subtracting current `updated_at` values.

When only READ exists, report inferred delivery evidence without pretending we observed the exact delivery time.

## 11. Recommended data and processing design

### 11.1 Keep evidence separately from the projection

Recommended records:

| Record | Information to preserve |
| --- | --- |
| Send attempt | Internal attempt ID, recipient/campaign, app/WABA/phone, request time, provider response/error, provider ID if known, acceptance certainty |
| Raw callback inbox | Authenticated bytes or protected payload reference, digest, receive time, processing outcome |
| Status event | Provider ID, exact status, provider time, account/sender/participant context, full errors and optional metadata |
| Current projection | Current recipient/attempt outcome and derived evidence flags |
| Outbox event | Durable downstream work tied to committed operational changes |

The projection answers “what do we currently know?” The history answers “what did Meta report, when did it happen, and how did we process it?”

### 11.2 Acceptance workflow

1. Authenticate the original callback body.
2. Durably accept the callback with enough context to replay it.
3. Acknowledge HTTP 200 after acceptance.
4. Parse every status event and validate account/resource context.
5. Persist events idempotently and associate them with the right attempt.
6. Retain unmatched reports for later reconciliation.
7. Update current-state projections conditionally.
8. Publish analytics/alerts through reliable downstream delivery.

This is a recommended design, not a description of an existing webhook queue. PostgreSQL can supply an inbox/outbox; selecting another queue/database is a separate workload decision.

### 11.3 Scaling receipt volume

Seven million outgoing recipients can generate many millions of status observations plus duplicates. Neither “three callbacks per recipient” nor “one HTTP request per status” is a fixed workload guarantee: events can be skipped, batched, delayed, or retried.

Measure ingress rate/size, receipt write latency, lock contention, unmatched-event age, processing lag, reporting cost, and retention storage. Operational database updates and analytical event history have different access patterns. No load test in this study establishes 7-million-recipient capacity.

## 12. Testing and operational diagnosis

### 12.1 Checks performed for this guide

**23 isolated checks passed** against source-extracted OpenPing functions with synthetic objects and mocked provider/database dependencies:

- Eleven reporting combinations checked the exact `delivery_outcome` precedence, including skipped/read/unknown/mixed-failure cases.
- Eight sender checks covered acceptance, quality-held acceptance, missing provider ID, network uncertainty, HTTP 503, throttling, definite rejection, and a local payload failure that made no provider call.
- Four DLR parser checks confirmed provider-ID sorting, READ normalization/played exclusion, first-error extraction, and omission of provider timestamps from stored receipt arguments.

These checks made no database connections, Meta requests, or real sends. They verify local transformation/control flow, not SQL upsert correctness, transaction locking, provider delivery, or production readiness.

Existing [`test_broadcast_edge_cases.py`](../../api/test_broadcast_edge_cases.py) and [`test_broadcasts_api.py`](../../api/test_broadcasts_api.py) contain database-backed callback/concurrency fixtures. They were reviewed but not rerun here. The [earlier validation record](../broadcast/testing-2026-10-18.md) contains historical integration/live evidence.

### 12.2 DLR test matrix to retain

| Scenario | Required property |
| --- | --- |
| Valid sent/delivered/read/failed payloads | Correct attempt association and current projection |
| Duplicate status in same or different batch | No duplicate business side effects |
| READ without DELIVERED | Delivery inferred; no missing-intermediate error |
| READ followed by SENT/FAILED | Stronger evidence survives |
| Failed then read | Failure does not erase confirmed delivery; history still retained |
| Callback before send response commit | Unmatched receipt reconciles correctly |
| Response lost without provider ID | Explicit uncertainty; no phone-only guessed matching |
| Wrong WABA/phone/app context | No cross-account mutation |
| Multiple errors and optional metadata | Full evidence preserved in the proposed event store |
| Unknown/played statuses | Explicit handling without corrupting ordinary DLR state |
| Missing callback or expired TTL | Uncertainty/inference distinguished from provider failure |
| Crash after durable acceptance | Processing can recover without duplicate side effects |
| Several attempts for one recipient | Old callbacks do not overwrite the wrong attempt |
| Group receipts | Participant outcomes remain distinct where supported |
| Large callback batches and seven-day replays | Bounded resources and durable deduplication |

### 12.3 Diagnosis by symptom

| Symptom | Investigate |
| --- | --- |
| API accepted, no delivery report | Actual message validity, provider holding/delivery, subscriptions, callback routing, signature errors, receipt storage |
| Callback reached API but UI stayed SENT | Provider ID and WABA match, transaction outcome, early receipt reconciliation, frontend refresh |
| Report shows READ without delivered timestamp | Valid omitted-intermediate case; distinguish inferred delivery |
| Campaign says SEND FINISHED but recipients remain UNKNOWN/SENT | Worker finished; delivery evidence is a separate dimension |
| Failures repeat after resuming | Resume policy and failure class; do not automatically retry every failure |
| Unknown sends get duplicated | Resend was attempted despite uncertain acceptance, or attempt idempotency is incomplete |
| Receipt timestamps seem implausible | Provider/local time confusion, delayed processing, missing event history |
| Bulk receipts disappear through a local tunnel | Relay/body-size limits, upstream timeout, ingress errors, batch handling |

The [listener guide](openping-webhook-listener.md#13-development-relay) records the development relay's 1 MiB body limit and 20-second upstream socket timeout. Those can affect local DLR ingestion even though Meta's overview permits larger callback payloads.

## 13. Sources and verification limits

### Official sources reviewed

| Source | Contribution |
| --- | --- |
| [Status messages webhook reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/status) | Meanings, payload schema, read-implies-delivered, optional fields |
| [Messages webhook reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages) | Incoming/outgoing distinction and error locations |
| [Messages API reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/reference/whatsapp-business-phone-number/message-api) | Send response and acceptance/holding vocabulary |
| [WhatsApp error codes](https://developers.facebook.com/documentation/business-messaging/whatsapp/support/error-codes) | Failure interpretation and provider-specific guidance |
| [Mark messages as read](https://developers.facebook.com/documentation/business-messaging/whatsapp/messages/mark-message-as-read) | Separate operation for acknowledging incoming messages |
| [Configure template TTL](https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/time-to-live) | Message validity, category/product differences, expiry inference |
| [Webhook overview](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/overview) | Field subscriptions, retries, batching/payload context |
| [Create a webhook endpoint](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/create-webhook-endpoint) | Authenticity, acknowledgment, retries, historical-notification limitations |

Direct official-page retrieval succeeded where the browsing interface returned rate-limit responses. Some published examples/notices are version-sensitive; confirm current product configuration when implementing, especially TTL and pricing. The WhatsApp Help Center's full read-receipt article was not readable, so no detailed client/privacy guarantee is based on it.

### OpenPing code reviewed

- [`broadcasts/sender.py`](../../api/modules/broadcasts/sender.py): send results, uncertainty, retry classification, reconciliation.
- [`webhooks/controller.py`](../../api/modules/webhooks/controller.py): callback parsing and DLR transformation.
- [`broadcasts/delivery.py`](../../api/modules/broadcasts/delivery.py): current-state receipt/recipient updates.
- [`broadcasts/model.py`](../../api/modules/broadcasts/model.py): stored fields and current limitations.
- [`broadcasts/controller.py`](../../api/modules/broadcasts/controller.py): count queries, delivery summary, resume behavior.
- [`whatsapp/client.py`](../../api/modules/whatsapp/client.py): outgoing provider payload and returned IDs.
- [`frontend delivery helpers`](../../frontend/src/routes/dashboard/broadcasts/-delivery.tsx): recipient/worker labels and current-state visualization.

This is documentation and isolated behavioral verification. It did not modify application code, subscriptions, provider credentials, or live message state. It does not establish complete provider delivery, production capacity, or a guarantee against all duplicate sends.

Document validation checked local links/section anchors, source-definition anchors, JSON/HTTP-body examples, reporting arithmetic, the source priority mapping, the official status vocabulary, and the recorded 23-check probe results.
