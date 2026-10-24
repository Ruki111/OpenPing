# How broadcasts work

A broadcast sends one approved standard WhatsApp template to an upload's
contacts. Start with the diagrams; the tables below cover the rules needed
to operate or change the flow.

## System overview

```mermaid
flowchart TB
    subgraph L1["1. UPLOAD A FILE: the API reads it as it arrives, never saving it to disk"]
        direction LR
        U1(["👤 Browser<br/>sends the CSV / Excel"]) -->|"the file"| A1["<b>API</b><br/>reads rows"]
        A1 -->|"rows,<br/>5,000 at a time"| Q1[/"<b>RabbitMQ</b><br/>queue import"/]
        Q1 -->|"one batch<br/>at a time"| IW[["<b>Import worker</b>"]]
        IW -->|"new numbers<br/>become contacts"| P1[("<b>PostgreSQL</b>")]
        IW -->|"every number +<br/>its row's columns"| R1[("<b>Redis</b><br/>the upload's list")]
    end

    subgraph L2["2. SEND A BROADCAST: one send job, the worker does the rest"]
        direction LR
        U2(["👤 User<br/>presses Send"]) --> A2["<b>API</b>"]
        A2 -->|"send job:<br/>broadcast id"| Q2[/"<b>RabbitMQ</b><br/>queue send.&lt;number&gt;"/]
        Q2 -->|"one broadcast per<br/>number at a time"| BW[["<b>Broadcast worker</b><br/>500 at a time"]]
        R2[("<b>Redis</b><br/>the upload's list")] -->|"next 500 +<br/>their columns"| BW
        P2[("<b>PostgreSQL</b>")] <-->|"numbers, opt-outs,<br/>progress"| BW
        BW -->|"messages, paced to<br/>the number's limit"| M2{{"<b>Meta</b><br/>WhatsApp"}}
        BW -->|"result per<br/>contact"| C2[("<b>ClickHouse</b>")]
    end

    subgraph L3["3. META REPORTS BACK, AND THE DASHBOARD"]
        direction LR
        M3{{"<b>Meta</b><br/>WhatsApp"}} -->|"delivered · read<br/>· failed"| A3["<b>API</b>"]
        A3 -->|"webhook"| Q3[["<b>RabbitMQ</b><br/>webhook.ingress"]]
        Q3 -->|"up to 500<br/>at a time"| W3["<b>Webhook worker</b>"]
        W3 -->|"one insert<br/>per batch"| C3[("<b>ClickHouse</b>")]
        C3 -->|"counts"| A4["<b>API</b>"]
        A4 -->|"READ · DELIVERED<br/>· FAILED"| U3(["👤 Dashboard"])
    end

    L1 ~~~ L2 ~~~ L3
```

| Store | Owns |
| --- | --- |
| PostgreSQL | Contacts, templates, broadcast decisions, progress, and leases |
| Redis | Each upload's audience and per-contact file values |
| RabbitMQ | Import batches, broadcast jobs, and confirmed webhook intake |
| ClickHouse | Message events, webhook archives, and delivery reports |

The overview illustrates the original 500-contact chunks. Current consumers
use smaller campaign slices to share the sender with the [inbox](inbox.md).

## Import an audience

```mermaid
sequenceDiagram
    participant B as Browser
    participant A as API
    participant Q as RabbitMQ
    participant W as Import worker
    participant P as PostgreSQL
    participant R as Redis
    B->>A: POST /contacts/uploads/headers (the file's start)
    A-->>B: Header row, to map columns
    B->>A: POST /contacts/uploads?file_name&mapping (the file as the body)
    A->>P: Create IMPORTING upload
    loop Numbered batches of up to 5,000 rows, read as the file arrives
        A->>Q: Publish batch with confirmation
        Q-->>W: Deliver batch
        W->>P: Insert new contacts; preserve existing ones
        W->>R: Add audience IDs and first-row field values
        W->>P: Record batch progress idempotently
        W->>Q: Acknowledge saved batch
    end
    A->>P: Record the file's total rows
    A-->>B: Upload (the page polls it until DONE)
    Note over W,P: DONE only when all queued rows are saved
```

- Contacts are shared and unique by phone number. An import preserves existing
  contact records; that file's values stay with its Redis audience.
- The API parses the file: CSV a piece at a time (up to 500 MB), `.xlsx` held
  in memory (up to 20 MB) and read row by row; old `.xls` is refused. Nothing
  is written to disk. Blank rows are skipped.
- Duplicate batches do not count twice. Fully queued uploads survive worker
  downtime. A file that turns out unreadable partway, a queue failure, or the
  browser disconnecting fails the upload; an API restart mid-file fails it
  after an hour.
- Redis is the only audience copy: keep append-only persistence and
  `noeviction`. Cleanup expires unused audiences after seven days, or used
  audiences once all their broadcasts complete or cancel.
- A missing audience fails the broadcast; upload the file again. Paused and
  failed broadcasts retain their audiences so they can resume.

One shared contact can have different values in each upload:

```
contacts (PostgreSQL)          upload:<id>:fields (Redis)
9001  919876543210  Ada        upload:77  9001 → {name: Ada,    coupon: D20}
                               upload:78  9001 → {name: Ada L., coupon: NY50}   ← same contact, file 78's row
```

## Create and schedule

```mermaid
flowchart TD
    A["POST /broadcasts<br/>template + variables + upload or picked contacts"] --> B{"Existing Idempotency-Key<br/>for this user?"}
    B -- Yes --> C["Return the existing broadcast"]
    B -- No --> D["Validate sender, approved standard template,<br/>variables, audience, and schedule timezone"]
    D --> E{"Valid, and within the full daily<br/>limit or on_limit: skip?"}
    E -- No --> F["Return validation error; do not queue"]
    E -- Yes --> G["Commit QUEUED broadcast<br/>Snapshot WABA and sending number"]
    G --> H{"Send now?"}
    H -- Yes --> I["Publish to send.number queue"]
    H -- No --> J["Wait in PostgreSQL until run_after"]
    J --> K["Scheduler publishes due work"]
    K --> I
    I --> L["Worker claims before sending"]
```

`contact.<field>` resolves from the upload row first, then the contact. Other
values are literals shared by everyone. Missing recipient values fail that
recipient alone. Picked contacts become an upload using the same send path.

Preview sends nothing; test-send sends a real message to one contact.
Creating a campaign does not send from the HTTP request. If publication fails,
its saved `QUEUED` row lets the scheduler publish it later.

### Optional reminder

A broadcast may name a second approved template (`reminder_template_id`,
`reminder_variables`), validated at create like the first. When the broadcast
completes, the same transaction queues a reminder broadcast to the same upload
with `reminder_of` set and `run_after` 24 hours later. At send time the reminder
skips (`SKIPPED`) anyone whose first message wasn't SENT/DELIVERED/READ, or who
messaged the number after it was sent (`inbox_conversations.last_inbound_at`).
A broadcast that completes again (re-sending unknowns) keeps its one reminder,
pushed back 24 hours if it hasn't started. If ClickHouse is down when replies
are checked, the chunk waits as retries and nothing is sent.
Paused, failed or cancelled broadcasts queue none until they complete.

## Share the sending number

```mermaid
flowchart TD
    A["Broadcast job for a number"] --> B{"Acquire shared<br/>PostgreSQL sender turn?"}
    B -- Busy --> C["Leave due work for republishing"]
    B -- Acquired --> D["Service bounded interactive inbox work"]
    D --> E{"Claim due broadcast<br/>with a valid lease?"}
    E -- No --> F["Release sender turn"]
    E -- Yes --> G["Recover interrupted work;<br/>check stores, sender, and daily allowance"]
    G --> H["Take retries first, then untaken contacts<br/>Commit in_flight before network calls"]
    H --> I["Send a bounded campaign slice<br/>using the shared per-number rate budget"]
    I --> J["Record results in ClickHouse<br/>Clear recorded in_flight contacts"]
    J --> K{"More work and<br/>no blocking error?"}
    K -- Yes --> L["Requeue campaign; keep its place"]
    K -- No --> M["Complete, pause, or back off"]
    L --> F
    M --> F
```

Different numbers can send in parallel. A number shares exclusion and pacing
between inbox and broadcast traffic. A lease and conditional progress updates
prevent competing workers from taking the same recipients.

| Limit | Behavior |
| --- | --- |
| Throughput | Pace at 90% of the detected limit; unknown levels use the standard fallback |
| Daily allowance exhausted (`on_limit: wait`, default) | Keep queued and recheck; pause if remaining work exceeds the full limit |
| Daily allowance exhausted (`on_limit: skip`) | Send to as many as fit now, then record the rest `SKIPPED` and complete |
| `BROADCAST_RATE_LIMIT` / `BROADCAST_CONCURRENCY` | Lower sending rate or cap in-flight calls; `0` selects automatically |
| `INBOX_BROADCAST_SLICE_SECONDS` | Bounds normal campaign slices; defaults to one second |
| `BROADCAST_CHUNK_SIZE` | Contacts taken per chunk (default 500); also the most a crash can leave UNKNOWN |
| `BROADCAST_SCHEDULER_BATCH` | Due broadcasts published per scheduler tick (default 500) |
| `IMPORT_CHUNK_SIZE` | Contact-import rows per queued batch (default 5000) |

Daily usage includes accepted broadcasts and inbox templates recorded by
OpenPing. Overlapping recipients can overcount; activity outside OpenPing is
unseen. An unreadable limit is logged and sending continues with fallback
pacing.

## Decide each send's outcome

```mermaid
flowchart TD
    A["Taken recipient"] --> B{"Opted out?"}
    B -- Yes --> C["SKIPPED; no provider call"]
    B -- No --> D{"Usable phone and<br/>resolved variables?"}
    D -- No --> E["FAILED locally"]
    D -- Yes --> F["Paced Meta request<br/>with broadcast:contact callback data"]
    F --> G{"Provider outcome"}
    G -- "Accepted with message ID" --> H["ACCEPTED event<br/>Shown as SENT"]
    G -- "Explicit rate-limit rejection" --> I["Retry recipient;<br/>requeue campaign with backoff"]
    G -- "Account or template rejection" --> J["Retry recipient;<br/>PAUSE until corrected"]
    G -- "Timeout, 5xx, or missing message ID" --> K["UNKNOWN<br/>Never retry automatically"]
    G -- "Permanent recipient rejection" --> L["FAILED; continue with others"]
    H --> M["Await delivery/read webhook"]
    K -. "Later receipt may resolve it" .-> M
```

Opt-outs are checked again at dispatch, so a STOP after scheduling still
counts. Permanent failures remain failed; a timeout may already have reached
Meta and must not become an automatic duplicate send.

## Receive delivery updates

```mermaid
sequenceDiagram
    participant M as Meta
    participant A as Webhook API
    participant Q as RabbitMQ
    participant W as Webhook worker
    participant C as ClickHouse
    participant P as PostgreSQL
    participant D as Dashboard
    M->>A: POST /webhooks/whatsapp (signed raw body)
    A->>A: Verify signature and intake limits
    A->>Q: Publish raw webhook
    Q-->>A: Durable publisher confirmation
    A-->>M: 200 acknowledged
    Q-->>W: Deliver webhooks in batches
    W->>W: Match WABA, callback IDs, and provider routes
    W->>C: Append idempotent message events
    W->>P: Commit; a webhook to retry is queued again (max 10 tries)
    W->>Q: Settle processed deliveries
    D->>A: Poll broadcast counts and recipients
    A->>C: Read each contact's strongest event
    A-->>D: Delivery counts and outcome
```

HTTP acceptance confirms queue persistence, before domain processing. Worker
failures retry asynchronously; malformed elements are logged and skipped, and
a webhook still failing after ten tries is dropped with an error log. Repeated and out-of-order statuses cannot regress confirmed
delivery. A callback must match the broadcast's WABA to update its report.

## Recover after interruption

The original crash diagram uses 500-contact chunks; the same recovery rule
applies to smaller slices.

```mermaid
flowchart TD
    A["Worker takes 500 contacts<br/>taken_through moves, in_flight = the 500"] --> B["Sends to Meta<br/>results recorded every 100"]
    B --> C{"Worker dies<br/>mid-chunk?"}
    C -- no --> D["Results to ClickHouse<br/>in_flight cleared"] --> A
    C -- yes --> E["Lease expires after 60 s<br/>another worker claims the broadcast"]
    E --> F["Recover: each in_flight contact<br/>with no ClickHouse row yet → UNKNOWN<br/>nothing is resent"]
    F --> G["in_flight cleared<br/>carry on after taken_through"] --> A
    F -.-> H["If Meta did get it, its webhook<br/>(with callback data) turns<br/>UNKNOWN into SENT / DELIVERED"]
```

| Situation | Response |
| --- | --- |
| Hard crash | Expired lease permits takeover; unrecorded taken contacts become UNKNOWN |
| Graceful shutdown | Keep known results, retry unstarted sends, mark interrupted requests UNKNOWN |
| ClickHouse unavailable before sending | Wait without sending |
| Recording fails after sending | Retain in_flight; resume recovers uncertain outcomes |
| Redis unavailable | Wait and retry; a lost audience requires a new upload |
| Duplicate job | Claim/progress checks prevent a second send |

| Operator action | Effect |
| --- | --- |
| Pause | Stop further dispatch as the worker observes the change; requests already sent may finish |
| Cancel | Final; pending recipients are not sent |
| Resume | Continue retries and untaken contacts; skip uncertain outcomes |
| Resend unknown | Explicitly allow uncertain recipients to retry; may duplicate messages and charges |

These actions need the retained audience. Once it expires, upload the file
again to create another broadcast.

## Read the dashboard correctly

**COMPLETED means the sender finished processing, not that every phone received
its message.** Delivery and read events can arrive later.

Each contact contributes only its strongest event to the counts:

| Strongest first | Meaning |
| --- | --- |
| READ / PLAYED | Confirmed read or play |
| DELIVERED | Confirmed delivery |
| FAILED | Provider or local rejection |
| SENT / ACCEPTED | Provider accepted the request |
| SKIPPED | Opted out |
| UNKNOWN (`IN_FLIGHT` in API responses) | May have been sent; automatic retry is unsafe |
| PENDING | No recorded event yet |

## Find the implementation

| Concern | Source |
| --- | --- |
| Imports and audience cleanup | [uploads](../api/modules/uploads/), [file reader](../api/modules/uploads/reader_utility.py) |
| Create, actions, and reports | [broadcast controller](../api/modules/broadcasts/controller.py), [routes](../api/modules/broadcasts/route.py) |
| Payloads and dispatch | [payload builder](../api/modules/broadcasts/payload_utility.py), [sender](../api/modules/broadcasts/sender_service.py) |
| Queues and due work | [queue](../api/modules/broadcasts/queue_service.py), [consumer](../api/modules/broadcasts/consumer_service.py) |
| Limits and shared sender | [pacing](../api/modules/broadcasts/pacing_service.py), [allowance](../api/modules/broadcasts/allowance_service.py), [coordinator](../api/modules/inbox/coordinator_service.py) |
| Receipt processing and reports | [webhook worker](../api/modules/webhooks/worker_service.py), [analytics](../api/modules/analytics/) |

See [inbox architecture](inbox.md) for sender integration and
[environment settings](../api/.env.example) for configuration. Run integration
suites against isolated test databases, never production data.
