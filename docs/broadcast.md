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

    subgraph L2["2. SEND A BROADCAST: one Temporal workflow per broadcast"]
        direction LR
        U2(["👤 User<br/>presses Send"]) --> A2["<b>API</b>"]
        A2 -->|"start workflow<br/>broadcast-&lt;id&gt;"| Q2[/"<b>Temporal</b>"/]
        Q2 -->|"one chunk per number<br/>at a time"| BW[["<b>Worker</b><br/>(flow-worker)"]]
        R2[("<b>Redis</b><br/>the upload's list")] -->|"next chunk +<br/>their columns"| BW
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
| PostgreSQL | Contacts, templates, broadcast status (for the UI) and per-contact progress |
| Temporal | Each broadcast's lifecycle: schedule, sending, backoffs, pause/resume/cancel, reminders |
| Redis | Each upload's audience and per-contact file values |
| RabbitMQ | Import batches, inbox-reply jobs, and confirmed webhook intake |
| ClickHouse | Message events, webhook archives, and delivery reports |

A chunk is about one second of sending (at most `BROADCAST_CHUNK_SIZE`), so waiting
[inbox](inbox.md) replies go out between chunks.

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
    G --> H["Start workflow broadcast-&lt;id&gt;"]
    H --> I{"run_after<br/>in the future?"}
    I -- Yes --> J["Durable timer until run_after<br/>(pause or cancel wakes it)"]
    J --> K
    I -- No --> K["Validate again, check the daily limit, send"]
```

`contact.<field>` resolves from the upload row first, then the contact. Other
values are literals shared by everyone. Missing recipient values fail that
recipient alone. Picked contacts become an upload using the same send path.

Preview sends nothing; test-send sends a real message to one contact.
Creating a campaign does not send from the HTTP request. If Temporal is down
when it is created, its saved `QUEUED` row is started by the worker's sweep
within a minute of Temporal coming back.

### Optional reminder

A broadcast may name a second approved template (`reminder_template_id`,
`reminder_variables`), validated at create like the first. When the broadcast
completes, the same transaction queues a reminder broadcast to the same upload
with `reminder_of` set and `run_after` 24 hours later. At send time the reminder
skips (`SKIPPED`) anyone whose first message wasn't SENT/DELIVERED/READ, or who
messaged the number after it was sent (`inbox_conversations.last_inbound_at`).
A broadcast that completes again (re-sending unknowns) keeps its one reminder,
pushed back 24 hours if it hasn't started. If ClickHouse is down when replies
are checked, the chunk goes back as retries, nothing is sent, and the step is
retried.
Paused, failed or cancelled broadcasts queue none until they complete.

## Run the broadcast

Each broadcast is one workflow, `broadcast-<id>`
([workflow](../api/app/temporal/workflows/broadcast_workflow.py)). It is the
only writer of `broadcasts.status`, which the UI reads.

```mermaid
flowchart TD
    A["QUEUED: timer until run_after"] --> B["Validate: template approved,<br/>connection, WABA, number, audience"]
    B -- problem --> F["FAILED"]
    B --> C{"Daily limit"}
    C -- "over the full limit" --> P["PAUSED"]
    C -- "no room today" --> W1["WAITING 1 h, then check again"] --> B
    C -- ok --> S["SENDING: send_chunk"]
    S -- "more" --> S
    S -- "number busy" --> Z["wait 1 s, doubling to 30 s"] --> S
    S -- "Meta rate limit" --> W2["WAITING 2 min"] --> B
    S -- "account or template refused" --> P
    S -- "done" --> D["COMPLETED; queue the reminder<br/>and start its workflow"]
    P -- "Resume" --> B
```

`send_chunk` ([sender](../api/app/workers/broadcast_sender.py)) takes the number's
shared PostgreSQL sender turn, sends waiting inbox replies, recovers anything a
previous attempt left in flight, takes the next contacts with a
compare-and-set (retries first), sends them, and records the results. Different
numbers send in parallel. Broadcasts on one number never send at the same moment: the
one holding the turn takes it again straight after each chunk, so in practice the others
wait (checking after 1 s, doubling to every 30 s) until it finishes, then go one at a time.

| Limit | Behavior |
| --- | --- |
| Throughput | Pace at 90% of the detected limit; unknown levels use the standard fallback |
| Daily allowance exhausted (`on_limit: wait`, default) | `WAITING` and rechecked hourly; `PAUSED` if remaining work exceeds the full limit |
| Daily allowance exhausted (`on_limit: skip`) | Send to as many as fit now, then record the rest `SKIPPED` and complete |
| `BROADCAST_RATE_LIMIT` / `BROADCAST_CONCURRENCY` | Lower sending rate or cap in-flight calls; `0` selects automatically |
| `INBOX_BROADCAST_SLICE_SECONDS` | Seconds of sending per chunk; defaults to one second |
| `BROADCAST_CHUNK_SIZE` | Most contacts per chunk (default 500); also the most a crash can leave UNKNOWN |
| `IMPORT_CHUNK_SIZE` | Contact-import rows per queued batch (default 5000) |

The daily limit is checked whenever sending (re)starts. Daily usage includes
accepted broadcasts and inbox templates recorded by OpenPing. Overlapping
recipients can overcount; activity outside OpenPing is unseen. An unreadable
limit is logged and sending continues with fallback pacing.

Pacing is per number inside the worker process, so run one worker process. A
second one needs a shared limiter or a task queue per number.

### Statuses

`broadcasts.status` is written by the workflow, and by the pause, cancel and
resume endpoints just before they signal it.

| Status | Meaning | `run_after` |
| --- | --- | --- |
| `QUEUED` | Waiting for its start (a schedule, or a reminder's 24 hours) | When it starts |
| `SENDING` | Sending chunks | — |
| `WAITING` | Backing off: Meta rate limit (2 min) or no daily allowance left (1 h) | When it tries again |
| `PAUSED` | Paused by an operator, over Meta's full daily limit, or Meta refused the account or template | — |
| `COMPLETED` | Every contact processed; delivery may still be arriving | — |
| `FAILED` | Couldn't send (template, connection, audience), or an outage outlasted the retries | — |
| `CANCELLED` | Final | — |

### Where the state lives

| Store | Holds |
| --- | --- |
| Temporal (its own PostgreSQL, `temporal-postgres`) | The workflow: its timers, where it is in the loop, pause/cancel flags, step retries |
| `broadcasts.status`, `run_after`, `completed_at` | What the UI shows |
| `broadcasts.taken_through` | The last contact ID taken from the upload; an upload is sent in contact ID (UUID) order, `""` before the first |
| `broadcasts.in_flight` | The chunk being sent; whatever a crash leaves here becomes UNKNOWN, never resent |
| `broadcasts.retry` | Contacts to send again first: rate-limited, refused for an account reason, or cut off by shutdown |

`taken_through`, `in_flight` and `retry` change only by compare-and-set, so a
retried step can never take the same contact twice. Temporal runs a step at
least once; these columns are what make that safe. The old `lease_generation`,
`published_at` and `sender_hold` columns are dropped on startup.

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
    G -- "Explicit rate-limit rejection" --> I["Retry recipient;<br/>WAITING, then resume"]
    G -- "Account or template rejection" --> J["Retry recipient;<br/>PAUSE until corrected"]
    G -- "Timeout, 5xx, or missing message ID" --> K["UNKNOWN<br/>Never retry automatically"]
    G -- "Permanent recipient rejection" --> L["FAILED; continue with others"]
    H --> M["Await delivery/read webhook"]
    K -. "Later receipt may resolve it" .-> M
```

Opt-outs are checked again for each chunk, about a second before its sends,
so a STOP after scheduling still counts. Permanent failures remain failed; a timeout may already have reached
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

```mermaid
flowchart TD
    A["send_chunk takes contacts<br/>taken_through moves, in_flight = the chunk"] --> B["Sends to Meta<br/>results recorded every 100"]
    B --> C{"Worker dies<br/>mid-chunk?"}
    C -- no --> D["Results to ClickHouse<br/>in_flight cleared"] --> A
    C -- yes --> E["Heartbeats stop; after 30 s<br/>Temporal retries the step on another worker"]
    E --> F["Recover: each in_flight contact<br/>with no ClickHouse row yet → UNKNOWN<br/>nothing is resent"]
    F --> G["in_flight cleared<br/>carry on after taken_through"] --> A
    F -.-> H["If Meta did get it, its webhook<br/>(with callback data) turns<br/>UNKNOWN into SENT / DELIVERED"]
```

| Situation | Response |
| --- | --- |
| Hard crash | Temporal retries the step after 30 s without heartbeats; unrecorded taken contacts become UNKNOWN |
| Graceful shutdown (SIGTERM) | Keep known results, retry unstarted sends, mark interrupted requests UNKNOWN; the next worker continues at once |
| ClickHouse or Redis unavailable | The step fails and Temporal retries it with backoff; after about 10 minutes the broadcast is `FAILED` and Resume continues it |
| Recording fails after sending | Retain in_flight; the retry recovers uncertain outcomes |
| A lost audience | `FAILED`; upload the file again |
| Started twice | One workflow per broadcast; compare-and-set progress prevents a second send |

| Operator action | Effect |
| --- | --- |
| Pause | The row is set, then the workflow is signalled; it stops after the current chunk (about a second) |
| Cancel | Final; pending recipients are not sent |
| Resume | Wakes the workflow, or starts a new run; continues retries and untaken contacts, skipping uncertain outcomes |
| Resend unknown | Explicitly allow uncertain recipients to retry; may duplicate messages and charges |

Pause and cancel are also read from the row at every chunk, so they hold even
if the signal is lost. These actions need the retained audience. Once it
expires, upload the file again to create another broadcast.

## Run it locally

| Piece | Where |
| --- | --- |
| Temporal server | `temporal` service, `localhost:7233`; started by `docker compose up` |
| Temporal UI | http://localhost:8233: each `broadcast-<id>` with its steps, timers and retries |
| Worker | `flow-worker` service (`python -m app.temporal.workers.flow_worker`): broadcasts and flows |

- The worker has no hot reload: `docker compose restart flow-worker` after
  changing workflow, activity or sender code.
- Open broadcasts (scheduled, paused, waiting) replay their history on new
  workflow code. Guard any change to the order of steps with
  `workflow.patched("<change>")`; the workflow test replays every history in
  `tests/broadcasts/workflow_histories/` and saves one per new scenario. Never
  re-record a history to make it pass.
- Every minute (and on start) it starts a workflow for every `QUEUED`,
  `SENDING` or `WAITING` broadcast that has none (a no-op for the rest), so one
  created or resumed while Temporal was down still runs. `PAUSED` ones wait for
  Resume.
- `docker compose stop flow-worker` hands the chunk in progress back; the next
  worker continues it.
- Delivery receipts need Meta to reach the API. Locally, tunnel port 8000
  (`ngrok http --url=<your-domain> 8000`) and set
  `https://<your-domain>/webhooks/whatsapp` as the app's webhook URL in Meta.

| Check | Command (from `api/`) |
| --- | --- |
| Workflow decisions, no services | `.venv/bin/python -m tests.broadcasts.test_broadcast_workflow` |
| End to end: Temporal dev server, Postgres, Redis, ClickHouse, stubbed Meta | `DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests .venv/bin/python -m tests.broadcasts.test_broadcast_worker` |

Both download a Temporal server binary on first run. The other broadcast
suites run the same steps as the workflow without Temporal (`run_once` in
`tests/broadcasts/test_broadcasts_api.py`).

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
| Imports and audience cleanup | [uploads](../api/modules/uploads/), [file reader](../api/app/utils/upload_reader.py) |
| Create, actions, and reports | [broadcast controller](../api/app/controllers/broadcasts.py), [routes](../api/app/routers/broadcasts.py) |
| Payloads and dispatch | [payload builder](../api/modules/broadcasts/payload.py), [sender](../api/app/workers/broadcast_sender.py) |
| Lifecycle | [workflow](../api/app/temporal/workflows/broadcast_workflow.py), [activities](../api/app/temporal/activities/broadcast.py), [worker](../api/app/temporal/workers/flow_worker.py), [start/signal](../api/app/temporal/broadcasts.py) |
| Inbox-reply jobs | [consumer](../api/app/workers/broadcast_consumer.py) |
| Limits and shared sender | [pacing](../api/modules/broadcasts/pacing.py), [allowance](../api/modules/broadcasts/allowance.py), [coordinator](../api/modules/inbox/coordinator.py) |
| Receipt processing and reports | [webhook worker](../api/app/workers/webhook_worker.py), [analytics](../api/modules/analytics/) |

See [inbox architecture](inbox.md) for sender integration and
[environment settings](../api/.env.example) for configuration. Run integration
suites against isolated test databases, never production data.
