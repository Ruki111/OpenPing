# How broadcasts work

Status: **how the system works today**, 20 October 2026. Not a plan: everything here is built, tested, and was checked live against Meta on the test number. The design history and the reasons behind each choice are in [Messaging/upload-based-sending.md](Messaging/upload-based-sending.md).

A broadcast sends one approved WhatsApp template to everyone in one uploaded file of numbers. This document follows a broadcast from the file to the dashboard: what is stored where, which process does what, and what the user sees.

The [shared inbox companion](inbox.md) documents the newer shared sender budget, campaign slices, asynchronous webhook intake and inbox integration. Consult it for those paths; the broadcast walkthrough below predates that integration in places.

## Contents

1. [The picture](#1-the-picture)
2. [Where data lives](#2-where-data-lives)
3. [Contacts](#3-contacts)
4. [Uploads](#4-uploads)
5. [Templates and variables](#5-templates-and-variables)
6. [Creating a broadcast](#6-creating-a-broadcast)
7. [Workers](#7-workers)
8. [The send loop](#8-the-send-loop)
9. [Errors from Meta](#9-errors-from-meta)
10. [Crashes, restarts and outages](#10-crashes-restarts-and-outages)
11. [Pause, Cancel, Resume, Resend unknown](#11-pause-cancel-resume-resend-unknown)
12. [Webhooks](#12-webhooks)
13. [Statuses and counting](#13-statuses-and-counting)
14. [The API](#14-the-api)
15. [The frontend](#15-the-frontend)
16. [Settings](#16-settings)
17. [Speed and limits](#17-speed-and-limits)
18. [Tests](#18-tests)
19. [Where the code is](#19-where-the-code-is)

## 1. The picture

### The whole system

```mermaid
flowchart TD
    U(["👤 User<br/>frontend · localhost:3000"])
    API["<b>API process (FastAPI)</b><br/>POST /uploads · POST /broadcasts<br/>GET /broadcasts/{id} · POST /webhooks/whatsapp"]
    MQ[/"<b>RabbitMQ</b><br/>queue import · queue send.&lt;number&gt;"/]
    IW[["<b>Import worker</b> — worker.py, its own process<br/>one batch of 5,000 rows at a time"]]
    BW[["<b>Broadcast worker</b><br/>500 contacts per chunk<br/>paced to the number's Meta limit"]]
    PG[("<b>PostgreSQL</b> — what we decided<br/>contacts · uploads<br/>broadcasts · opt_outs")]
    RD[("<b>Redis</b> — who is in each upload<br/>until its broadcasts are done")]
    CH[("<b>ClickHouse</b> — what happened<br/>message_events")]
    META{{"<b>Meta</b><br/>WhatsApp Cloud API"}}

    U -->|"1. send a file's rows (read in the browser)<br/>2. create a broadcast<br/>6. watch the dashboard"| API
    API -->|"each batch of rows,<br/>one job per broadcast run"| MQ
    MQ -->|batch of rows| IW
    MQ -->|send job| BW
    IW -->|new contacts| PG
    IW -->|"who is in the file,<br/>with its columns"| RD
    BW <-->|"progress, contacts,<br/>opt-outs"| PG
    BW <-->|"the next 500,<br/>their fields"| RD
    BW -->|"3. send template<br/>+ callback 'broadcast:contact'"| META
    BW -->|"4. result per contact"| CH
    META -->|"5. status webhooks<br/>sent · delivered · read · failed"| API
    API -->|"webhook rows,<br/>dashboard counts"| CH
    API -->|"broadcast rows,<br/>dashboard pages"| PG
```

### One message, start to finish

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant API as API (FastAPI)
    participant PG as PostgreSQL
    participant MQ as RabbitMQ
    participant W as Broadcast worker
    participant Meta as Meta
    participant CH as ClickHouse

    User->>API: POST /broadcasts (upload 77, template, variables)
    API->>PG: broadcasts row: QUEUED, total, taken_through = 0
    API->>MQ: job {broadcast_id: 501} on send.<number>
    API-->>User: "Sending to 5,000,000 contacts"
    MQ->>W: job 501
    W->>PG: claim: QUEUED → SENDING (lease + heartbeat)
    W->>Meta: this number's throughput? (STANDARD = 80/s)
    Note over W: send at 72/s, 18 at a time
    loop every 500 contacts until none are left
        W->>PG: take next 500: move taken_through, set in_flight (compare-and-set)
        W->>PG: read their fields, check opt_outs
        W->>Meta: send template, callback "501:9001" (paced)
        Meta-->>W: accepted, wamid.A
        W->>CH: results every 100, as they come back
        W->>PG: clear in_flight, rate-limited go to retry (compare-and-set)
    end
    W->>PG: COMPLETED
    Meta->>API: webhook: wamid.A delivered, callback "501:9001"
    API->>CH: row 501 · 9001 · DELIVERED
    Meta->>API: webhook: wamid.A read, callback "501:9001"
    API->>CH: row 501 · 9001 · READ
    User->>API: GET /broadcasts/501
    API->>PG: page of upload 77's contacts
    API->>CH: strongest status per contact, and counts
    API-->>User: READ 1 · DELIVERED 0 · … and the recipient list
```

### What a crash does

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

Three stores, one queue:

- **PostgreSQL** holds what we decided: contacts, files, broadcasts and their progress.
- **ClickHouse** holds what happened: one row per thing that happened to a message. It is only ever appended to.
- **RabbitMQ** holds the work: each batch of an upload's rows until it's saved, and one job per broadcast run.

No file is stored: the browser reads it and sends its rows.

There is no send list: no table with a row per person per broadcast.

## 2. Where data lives

### PostgreSQL

| Table | One row per | What it's for |
| --- | --- | --- |
| `contacts` | phone number | The person. Shared by every user. |
| `uploads` | uploaded file | The file, its import progress and its summary. |
| `broadcasts` | campaign | What to send, to which file, and how far it got. |
| `opt_outs` | number that replied STOP | Never broadcast to these. |
| `templates` | WhatsApp template | Synced from Meta; only `APPROVED` ones can be sent. |
| `users`, `roles`, `whatsapp_connections`, `aws_credentials` | | Accounts, permissions, the connected WhatsApp number. |

**`contacts`**

| Column | Notes |
| --- | --- |
| `id` | |
| `name` | From the first file (or form) that had this number. Never changed by later files. |
| `phone` | JSON `{country_code, number}`, digits only, e.g. `{"country_code": "91", "number": "9876543210"}`. |
| `phone_digits` | Both joined, e.g. `919876543210`. Computed by PostgreSQL from `phone`. **Unique**: the database refuses a number twice. |
| `instagram_username`, `facebook_user_id` | Optional. |
| `created_by` | The user who added the number first. Nothing filters on it: every user sees every contact. |

**`uploads`**

| Column | Notes |
| --- | --- |
| `id`, `file_name`, `uploaded_by`, `created_at` | |
| `column_mapping` | Which file column is the name, phone and country code, as chosen in the upload form. Empty means "guess from the headers". |
| `columns` | The keys every row's `fields` can have: the file's other columns plus `name`. What template variables can be filled from. |
| `status`, `error` | `IMPORTING`, then `DONE` or `FAILED` with the reason. `DONE` becomes `EXPIRED` once its list is deleted from Redis ([Redis](#redis)): it can't be sent to again. |
| `headers` | The file's header row, as the browser read it: what each row's cells are. |
| `rows_done`, `batches_done` | Rows saved so far, and the numbers of the batches they came in: a batch already listed counts nothing. |
| `rows_total` | How many rows the browser sent in all, once it has sent them. The upload is `DONE` when `rows_done` reaches it. |
| `invalid_rows`, `new_contacts`, `contacts` | The summary: rows without a usable number, numbers that became new contacts, and distinct contacts in the file. |
| `updated_at` | Moved by every batch. An `IMPORTING` upload that hasn't moved for an hour was left by its browser and becomes `FAILED`. |

**`broadcasts`**

| Column | Notes |
| --- | --- |
| `id`, `owner_id`, `name`, `created_at` | Broadcasts are per user: you only see your own. |
| `upload_id` | Who to send to. |
| `template_id`, `template_name`, `language`, `category` | The template, with its name and category copied at create. |
| `variables` | How to fill the template: `{"body": {"1": "contact.name", "2": "50%"}, "buttons": {"0": "SAVE50"}}`. See [section 5](#5-templates-and-variables). |
| `waba_id`, `phone_number_id` | The WhatsApp account and number it sends from, fixed at create. |
| `status` | `QUEUED`, `SENDING`, `PAUSED`, `CANCELLED`, `COMPLETED` or `FAILED`. |
| `run_after` | When it may run: now, a schedule, or the end of a rate-limit wait. |
| `error` | Why it stopped, failed or is waiting, in words for the user. |
| `total` | Contacts in the upload, counted at create. |
| `taken_through` | **Progress.** The last contact ID taken from the upload. Everyone after it is untouched. |
| `in_flight` | Contact IDs taken whose results aren't in ClickHouse yet. Empty except during a chunk. |
| `retry` | Contact IDs Meta refused **without sending** (rate limit, account problem). Sent first on the next run. |
| `sender_hold` | Set while waiting out a rate limit: the number stays this broadcast's. |
| `published_at`, `updated_at` | Queue bookkeeping, and the lease heartbeat. |
| `request_key` | The create request's Idempotency-Key, unique per user: a double click returns the same broadcast. |
| `completed_at` | |

**`opt_outs`**: `waba_id` and `phone` (digits), unique together, and `source` (`keyword` for a STOP reply, `manual` for the toggle in the contacts list).

### ClickHouse

One table, **`message_events`**: one row per thing that happened to a message. Rows are never edited or deleted (except by the 13-month retention).

| Column | Notes |
| --- | --- |
| `broadcast_id`, `contact_id` | Who. `0, 0` for a status of a message we didn't send from a broadcast. |
| `message_id` | Meta's message ID (`wamid…`), if there is one. |
| `status` | From the sender: `ACCEPTED`, `FAILED`, `UNKNOWN`, `SKIPPED`. From Meta: `SENT`, `DELIVERED`, `READ`, `PLAYED`, `FAILED`. |
| `status_rank` | Strength: `ACCEPTED`/`SENT` 1, `FAILED` 2, `DELIVERED` 3, `READ`/`PLAYED` 4, anything else 0. |
| `source` | `api` (the sender) or `webhook` (Meta). |
| `phone_number_id` | The sending number. |
| `event_ts`, `received_ts` | When it happened (Meta's time for webhooks), and when we stored it. |
| `error_code`, `error` | Meta's error code and text, or ours. |
| `pricing_category` | From Meta's webhook, when present. |

Example, one broadcast and two contacts:

| broadcast_id | contact_id | message_id | status | source | error |
| --- | --- | --- | --- | --- | --- |
| 501 | 9001 | wamid.A | ACCEPTED | api | |
| 501 | 9001 | wamid.A | DELIVERED | webhook | |
| 501 | 9001 | wamid.A | READ | webhook | |
| 501 | 9002 | | FAILED | api | Receiver is not a WhatsApp user |

- **Engine:** `ReplacingMergeTree`, sorted by `(broadcast_id, contact_id, status, event_ts, message_id)`. An exact repeat (Meta sends some webhooks twice) collapses into one row. The message ID is in the key so different messages under broadcast `0` stay apart.
- **Partitions and retention:** by month of `received_ts`, kept 13 months. Retention uses our receive time, so a strange Meta timestamp can't expire a row the moment it's written.
- **Inserts:** `async_insert = 1, wait_for_async_insert = 1`. ClickHouse batches the many small webhook inserts into a few big writes, and each request still waits until its row is stored.

The table is created on API startup (`init_clickhouse`). If ClickHouse is down at startup, the API still starts; whatever writes to ClickHouse tries to create the table again first.

### Redis

**Who is in each upload, and what the file said about them.** It's only needed until the upload's broadcasts are done, so it's kept out of PostgreSQL. Two keys per upload (`api/modules/uploads/audience.py`):

| Key | Type | What's in it |
| --- | --- | --- |
| `<db>:upload:<id>:contacts` | sorted set, score = contact ID | Every contact in the file, once. Read in ID order: "the next 500 after `taken_through`". |
| `<db>:upload:<id>:fields` | hash, contact ID → JSON | That file's row for the contact, every column except the phone: `{"name": "Ada", "coupon": "DIWALI20"}`. The first row wins. |

`<db>` is the PostgreSQL database name, so the tests (`openping_tests`) and the app never share keys.

- **This is the only copy.** Redis runs with `--maxmemory-policy noeviction` (a full Redis refuses writes rather than silently dropping a list) and `--appendonly yes --appendfsync everysec` (on disk within a second). See `docker-compose.yml`.
- **Deleted as soon as its campaigns are done.** Every minute the import worker looks for `DONE` uploads whose broadcasts are all `COMPLETED` or `CANCELLED` (`PAUSED` and `FAILED` can still Resume, so they keep it). It deletes their keys and marks them `EXPIRED`. An upload no broadcast has used yet keeps its list for 7 days after its import (`KEEP_UNUSED`). Creating a broadcast locks the upload row, so it can't race this.
- **So a finished broadcast can't be resumed**, and its UNKNOWNs can't be resent: both need the list. Upload the file again and create a new broadcast.
- **After that:** the broadcast's recipients page and CSV come from ClickHouse, which has a row for everyone that was taken, with the contact's own name. Sending to the upload again, or resuming the broadcast, says "upload the file again".
- **Lost anyway** (Redis wiped while the upload is still `DONE`): the broadcast is `FAILED` with "contact list is missing", never `COMPLETED` with nobody sent.
- **Redis down:** a starting broadcast waits and retries, like ClickHouse; creating a broadcast answers 503; an import stops and is picked up again as stuck.

Measured with 1M contacts, each with a two-column row:

| | |
| --- | --- |
| Memory | **167 MB** (77 MB the contact set, 84 MB the fields) |
| Writing them | 11 s (90,000 a second; the import itself is slower) |
| One 500-contact chunk | 3.3 ms |
| "How many left" | 0.3 ms |
| Recipients page at 900,000 | 0.4 ms |

Size Redis's memory for the uploads waiting to send at once: about 170 MB per million.

### RabbitMQ

| Queue | One message per | Consumed by |
| --- | --- | --- |
| `send.<phone_number_id>` | broadcast run (`{"broadcast_id": 501}`) | The broadcast worker. Quorum queue, single active consumer: one broadcast sends per number at a time, across every process. |
| `send.dead` | unreadable send job | Nobody: kept for a person to look at. |
| `import` | batch of an upload's rows (`{"upload_id": 77, "batch": 3, "rows": [...]}`) | The import worker, one at a time per process. Durable. The batch is the only copy of its rows until it's saved, so a batch the worker fails on goes back on the queue. |

A job carries only an ID. PostgreSQL decides what actually happens, so a job delivered twice does nothing the second time.

## 3. Contacts

**One contact per phone number, shared by every user.** If two files have the same number, there's one contact, in both files.

**An existing contact is never changed.** Adding or importing a number that exists leaves the stored contact exactly as it is. A file's own values for that person are kept with the upload's list in Redis instead ([section 4](#4-uploads)).

### Phone numbers

Every number is cleaned the same way (`normalize_phone`, `api/modules/contacts/parser.py`), from an optional country code and a number:

| Input | Stored as | Why |
| --- | --- | --- |
| `98765 43210`, no country code | `91` + `9876543210` | 10 digits, no code: `DEFAULT_COUNTRY_CODE` is added. |
| `09876543210`, no country code | `91` + `9876543210` | A leading `0` is dropped first. |
| `+44 7911 123456` | `447911123456` | `+` means it has its own code; any country code column is ignored. |
| `0044 7911 123456` | `447911123456` | `00` means the same as `+`. |
| `919876543210`, no country code | `919876543210` | More than 10 digits: taken to include a code already. 91 is not added again. |
| `415 555 2671` with country code `+1` | `1` + `4155552671` | A country code column is used as given, never rewritten. |
| `12345` | refused | Fewer than 10 digits and no code. |
| more than 15 digits | refused | Longer than any real number (E.164). |

The 10-digit rule fits India, the US and the UK. A default country with other number lengths would need its own setting.

### Duplicates already stored

Numbers stored twice from before the unique rule are merged on API startup: the oldest contact is kept unchanged and the others are deleted. With the unique index in place this finds nothing.

### Opt-outs

A number opts out by replying `STOP`, `STOP PROMOTIONS`, `UNSUBSCRIBE` or `OPT OUT` (the whole message, any case), or by the toggle in the contacts list. It opts back in with `START` or `SUBSCRIBE`, or the toggle. Opt-outs are per WhatsApp account and per number, so they cover every file the number is in.

### Endpoints

| Endpoint | What it does |
| --- | --- |
| `GET /contacts?q=&limit=&offset=&sort=&order=` | Every contact, searchable by name, number, Instagram or Facebook ID, each with `opted_out`. |
| `POST /contacts` | Add one. An existing number returns the stored contact with "Contact already exists"; an unusable one is a 400. |
| `PUT` / `DELETE /contacts/{id}/opt-out` | Opt a number out of, or back into, broadcasts. |

## 4. Uploads

An upload is a file of numbers that becomes contacts. A broadcast sends to everyone in one upload.

### Step by step

The file never reaches the server. The browser reads it (`frontend/src/lib/sheet.ts`: Papa Parse for CSV, SheetJS for Excel) and sends its rows as JSON; the server checks every row itself.

1. **Start** (`POST /uploads` with `file_name`, `headers` and the optional column mapping).
   - CSV, XLSX and XLS can be picked. A CSV is streamed, a piece at a time. SheetJS reads an Excel workbook whole, so a very big Excel file needs a lot of browser memory, and one sheet holds at most 1,048,576 rows: big lists should be CSV.
   - The header row is checked straight away. A file with no phone or name column is refused with a 400 before any row is sent.
   - Required columns: a name and a phone number. A country code column is optional.
   - Otherwise an `uploads` row is created (`IMPORTING`) and returned.
2. **Rows** (`POST /uploads/{id}/rows` with the `batch` number, 0 for the first 5,000 rows, and up to 5,000 `rows`, each a list of cell strings). The API checks the upload is the user's and still `IMPORTING`, puts the batch on the `import` queue and answers at once (16 ms in the 1M-row test). It writes nothing. If RabbitMQ doesn't take it, it's a 503 and the browser sends it again (a lost connection or a 5xx is retried up to 3 times).
3. **End** (`POST /uploads/{id}/finish` with `rows_total`, every row sent). The API writes `rows_total` itself rather than queueing it, so "every row was sent" is recorded even while no worker runs. The browser then says "Importing … in the background. You can leave this page" and shows progress while it's open.
4. **Save** (the import worker, `python worker.py`, [section 7](#7-workers)). For each batch:
   1. **Skip it** if its number is already in `batches_done`, or the upload isn't `IMPORTING`.
   2. **Clean each row:** a usable number (the rules above) and a name, or the row counts as invalid. Blank rows count as rows, not as invalid ones.
   3. **Create the new contacts**, sorted by number so two batches can't deadlock on numbers they share: `INSERT … ON CONFLICT (phone_digits) DO NOTHING`. Existing numbers are left alone. The rows inserted are the new-contact count.
   4. **Add every number in the batch to the upload's list in Redis**, new or existing, with its row as `fields`. This comes after the contacts are committed, so Redis never holds the ID of a contact that was rolled back. A number twice in one file keeps its first row (strictly: the row from the batch saved first, which is the earlier one unless the queue reordered them).
   5. **Add the batch's number to `batches_done` and add its counts**, in one statement that only runs if the number isn't there yet. Two workers on one batch can't both count it. Both writes before it are safe to repeat.
5. **Done.** Once `rows_done` reaches `rows_total`. Whichever commits last, the worker's last batch or the API's `rows_total`, sees both and makes the change:
   - The upload is `DONE`. If it had no usable rows at all, it's `FAILED` with "No valid contacts found in file".
   - `ANALYZE` runs on `contacts`, so PostgreSQL plans the contact lookups well straight away.
   - A `FAILED` upload's list is deleted from Redis.
   - The user sees, for example, **"5,000,000 rows, 2,000,000 new contacts, 2,999,988 already saved, 12 without a usable number."** The New broadcast page lists an upload still importing, greyed out with its progress.

### `fields`: each file's own values

```
contacts (PostgreSQL)          upload:<id>:fields (Redis)
9001  919876543210  Ada        upload:77  9001 → {name: Ada,    coupon: D20}
                               upload:78  9001 → {name: Ada L., coupon: NY50}   ← same contact, file 78's row
```

A broadcast to upload 78 greets her as "Ada L." with coupon NY50; one to upload 77 says "Ada" and D20. The contact itself still says "Ada". Keys are the file's headers, lower-cased with spaces as `_` (`Coupon Code` → `coupon_code`), plus `name`.

### Closed tabs, retries and crashes

- **A batch is sent or delivered twice** (the browser retried after a lost answer, or a worker died before acknowledging it): its number is already in `batches_done`, so it counts nothing.
- **A worker fails on a batch** (the database or Redis down): the batch goes back on the queue after 5 seconds and is tried again. It isn't dropped: it's the only copy of those rows. A batch that fails every time (a bug) is retried forever and holds up the imports behind it in that worker; the log says which upload.
- **No worker runs for hours:** nothing is lost and nothing fails. The batches wait in RabbitMQ (durable queue, persistent messages, publisher confirms; checked across a RabbitMQ restart), and the upload stays `IMPORTING` until a worker takes them. An upload is never failed for the worker being slow or down.
- **The tab is closed before every row is sent:** the upload never gets `rows_total`. Every minute the import worker marks any upload still without one an hour after it started `FAILED` ("The upload stopped before the end of the file; upload it again"), deletes its list, and skips its batches still queued: they're only part of a file. The contacts it created stay; uploading the file again finds them already saved. Closing the tab *after* the rows are sent is fine.
- **RabbitMQ's data itself is lost** (its volume deleted) with batches in it: the upload stays `IMPORTING` for good. Upload the file again.
- The new-contact count can come out slightly low after a redelivery (a replayed batch finds its new contacts already there); it's only a summary.

### Picked contacts

Contacts picked by hand on the New broadcast page are saved as an upload of their own ("Selected contacts", already `DONE`), with each contact's name as their row in Redis. There is one way to send.

### Endpoints

| Endpoint | What it does |
| --- | --- |
| `POST /uploads` | Upload a file (`file`, optional `mapping`). Answers at once with the upload. |
| `GET /uploads?limit=&offset=` | Every upload, newest first. Shared by all users, like contacts. |
| `GET /uploads/{id}` | One upload, for polling its progress. |

## 5. Templates and variables

Only templates Meta has `APPROVED` can be sent, and only the standard shape (header, body, footer, buttons). `GET /broadcasts/templates` lists them with what the form has to collect: header text tokens, a media header, a location header, body tokens and button values.

Each variable is either:

- **The same text for everyone:** any value, e.g. `"50%"`.
- **Filled per person:** `"contact.<field>"`. For each contact the sender looks in that upload's `fields` first, then the contact itself:
  - `contact.name`: the file's name for this person, else the contact's name.
  - `contact.coupon`, or any other file column: the file's value. Allowed only if the upload has that column; otherwise creating the broadcast is a 422 naming it.
  - `contact.phone`: the contact's number.
  - `contact.instagram_username`, `contact.facebook_user_id`: from the contact.

If a value is empty for one person, that person is `FAILED` with which variable was missing, and nobody else is affected. Values are cleaned of newlines, tabs and long runs of spaces, which Meta refuses.

**Media headers:** a file uploaded through `POST /broadcasts/media` becomes a Meta media ID that every recipient gets: JPEG/PNG up to 5 MB, MP4/3GP up to 16 MB, PDF up to 100 MB. Or a public URL.

**Preview and test:**

- `POST /broadcasts/preview` shows the exact message one contact would get, and sends nothing.
- `POST /broadcasts/test` sends the real message to one contact. It records no broadcast and nothing in ClickHouse, and refuses opted-out contacts.

## 6. Creating a broadcast

`POST /broadcasts` with a name, template, variables, optional `scheduled_at`, and **either** `upload_id` **or** `contact_ids`.

1. **Idempotency:** with an `Idempotency-Key` header, a repeat of the same request returns the broadcast the first one made. The frontend sends one per visit to the page, so a double click or a retry after a lost response can't send twice.
2. **Checks**, before anything is saved:
   - WhatsApp sending is configured;
   - the template is `APPROVED` and a supported shape;
   - every variable has a value, and every `contact.<column>` exists in the upload;
   - the upload is `DONE` (409 while it's still importing, or if it failed);
   - `scheduled_at` is in the future and has a timezone.
3. **Picked contacts** are saved as an upload first ([section 4](#picked-contacts)).
4. **Opted-out contacts are counted, not removed.** The sender skips them when it reaches them, so a STOP that arrives after this moment counts too. If everyone in the upload has opted out, it's a 400.
5. **Meta's daily messaging limit:** more people than it allows in 24 hours is refused with a 409; more than is left of it today is created and waits ([section 8](#how-many-people-it-may-reach-today)).
6. **The row:** status `QUEUED`, `run_after` now or the schedule, `total` = contacts in the upload, the sending number and WABA fixed now.
7. **Queued:** a send-now broadcast is published to `send.<number>` straight away; a scheduled one is published by the scheduler when it's due. The response says, for example, "Sending 'diwali_offer' to 5,000,000 contacts (312 will be skipped: opted out)".

Nothing is copied: a 6M broadcast is one new row.

## 7. Workers

The import worker is its own process, `python worker.py` (the `worker` service in both compose files), so saving uploads doesn't load the API. Run as many as you like; each takes one batch at a time.

| Task | Loop | What it does |
| --- | --- | --- |
| **Import consumer + upload cleanup** (`uploads/importer.py`) | every 60 s | Consumes `import`, one batch at a time per process. Each tick, fails uploads whose browser never sent every row within an hour, and deletes the lists no broadcast needs ([Redis](#redis)). |

Every API process (`uvicorn main:app`) runs the rest next to the web server. They stay there because they read the WhatsApp connection the API keeps in memory, which a separate process wouldn't see change:

| Task | Loop | What it does |
| --- | --- | --- |
| **Broadcast consumer + scheduler** (`broadcasts/consumer.py`) | every 15 s | Consumes `send.<number>` for the connected number and any number an unfinished broadcast uses. Each tick, publishes broadcasts that are due and not already queued: a schedule that arrived, a rate-limit wait that ended, a Resume, a lease that expired. Anything published but not run within 15 minutes is published again. |
| **ClickHouse table setup** | at startup | Creates `message_events` if missing. |

Running more API processes adds workers. Different numbers send in parallel; one number never sends two broadcasts at once.

### Who may send a broadcast

A broadcast job only sends after **claiming** the broadcast, in one PostgreSQL update:

- the broadcast is `QUEUED` and due, or `SENDING` with a lease nobody has renewed for 60 seconds (its worker died);
- **and** no other broadcast on the same number is `SENDING` under a live lease, or waiting out a rate limit (`sender_hold`).

An advisory lock per number makes "is the number free?" and "then it's mine" one step. The claim sets `SENDING`. A heartbeat renews the lease every 15 seconds while it sends.

A job that loses the claim does nothing. If the broadcast is still due (its number was busy), it's marked so the next scheduler tick publishes it again.

### Before the first message

Each run checks, and fails the broadcast with a reason instead of sending, if:

- it has no upload (only possible for very old rows);
- the template is gone or no longer `APPROVED`;
- WhatsApp isn't configured, or the connected WABA changed since it was created;
- it sends from a number other than the connected one and Meta says that number isn't in the WABA.

If ClickHouse is unreachable, it waits 1 minute (`QUEUED`, holding its number) and tries again, because nothing is sent that can't be recorded.

## 8. The send loop

Once claimed, the worker loops until there's nobody left:

1. **Reload the broadcast.** If it's no longer `SENDING` (paused or cancelled), stop.
2. **Recover**, if `in_flight` isn't empty: an earlier worker died mid-chunk ([section 10](#10-crashes-restarts-and-outages)).
3. **Take the next contacts, before sending them.**
   - If `retry` has contacts, they go first: `retry` moves into `in_flight`.
   - Otherwise the next 500 of the upload after `taken_through`, in contact ID order: `taken_through` moves to the last of them, and they go into `in_flight`.

   Either way it is one update that only matches if `taken_through`, `retry` and `in_flight` still hold what this worker read and the broadcast is still `SENDING`. If it doesn't match (paused, cancelled, or another worker moved first), the worker stops. **This is what makes a contact sent at most once automatically.**
4. **If nobody is left** (no `retry`, nothing after `taken_through`), the broadcast is `COMPLETED`.
5. **Check opt-outs** for these contacts, now: opted-out contacts get a `SKIPPED` row; a contact without a usable number gets `FAILED`.
6. **Send to Meta**, at the run's pace ([below](#how-fast-it-sends)).
   - One Graph call per contact, with values filled from `fields`. Each waits for the rate limiter first.
   - Each carries `biz_opaque_callback_data: "<broadcast id>:<contact id>"`, which Meta sends back on every status webhook for that message.
   - Marketing templates go to the Marketing Messages edge if `META_USE_MM_LITE` is on.
7. **Record results as they come back**, 100 at a time, and the rest at the end of the chunk (retried for up to 5 minutes):
   - `ACCEPTED` with the message ID;
   - `FAILED` with Meta's code and text;
   - `UNKNOWN` (outcome unknown);
   - `SKIPPED`.

   Recording during the chunk means a crash leaves `UNKNOWN` only the results not yet recorded, not the whole chunk. A batch that fails to record is kept and tried again with the next one.
8. **Clear `in_flight`**, and add anyone Meta refused without sending to `retry`. Again one update that only matches if `in_flight` still holds these contacts.
9. **Then:**
   - if one refusal was account-wide, the broadcast is `PAUSED` with the reason;
   - else if anyone was rate-limited, it waits 2 minutes (`QUEUED`, holding its number) and continues from `retry`;
   - otherwise, the next chunk.

A 6M broadcast is 12,000 chunks of 500. Pause and Cancel take effect within one chunk: about 7 seconds at 72 a second, half a second at 900.

### Meta's limits, checked before every run

Before sending anything, each run **asks Meta about the sending number** in one call, kept for 10 minutes:

```
GET /{phone-number-id}?fields=throughput,is_on_biz_app,whatsapp_business_manager_messaging_limit
```

The connected number answered, on 20 October 2026:

```json
{"throughput": {"level": "STANDARD"}, "is_on_biz_app": false, "whatsapp_business_manager_messaging_limit": "TIER_2K"}
```

### How fast it sends

`api/modules/broadcasts/pacing.py` turns the answer into a speed, using only what Meta documents ([throughput](https://developers.facebook.com/documentation/business-messaging/whatsapp/throughput)):

| Meta says | Meta's limit | Sends at (90%, leaving room for incoming messages) | At once |
| --- | --- | --- | --- |
| `throughput.level` = `STANDARD` | 80 a second (documented default) | 72 a second | 18 |
| `is_on_biz_app` = true (also used in the WhatsApp Business app) | 20 a second (documented, fixed) | 18 a second | 5 |
| any other level | not documented: treated as STANDARD, never faster, and logged | 72 a second | 18 |
| no answer | taken as 20 a second, the lowest documented | 18 a second | 5 |

Meta does upgrade busy numbers to 1,000 a second, but doesn't document what `level` such a number reports. Until that's seen on a real number, an upgraded number is still paced at 72 a second. Supporting it means adding the level name to `pacing.py` once known.

- **Rate limiter:** every send waits its turn, evenly spaced at that rate, so the run stays under Meta's limit instead of finding it with `130429` errors.
- **At once** = rate × 0.25 s, the time a send takes to answer: enough sends in flight to keep the rate up.
- **Settings:**
  - `BROADCAST_RATE_LIMIT` sets a lower rate (it never goes above Meta's);
  - `BROADCAST_CONCURRENCY` caps sends in flight. Both are 0 by default, meaning "follow Meta".
- **After a rate limit,** Meta is asked again on the next run, in case the number's level changed.

### How many people it may reach today

Meta caps how many **different people** a business portfolio may message, outside a customer service window, in a moving 24 hours ([messaging limits](https://developers.facebook.com/documentation/business-messaging/whatsapp/messaging-limits)): 250 for a new portfolio, then 2,000, 10,000, 100,000 and Unlimited. All numbers in the portfolio share it.

`api/modules/broadcasts/allowance.py` reads it from the same answer:

- **The value** is `TIER_<number>` with an optional `K`: `TIER_250` in Meta's docs, `TIER_2K` from the connected number. `TIER_UNLIMITED` means no limit.
- **Used** = different people OpenPing's broadcasts were accepted for in the last 24 hours, from `message_events`.
- **Needed** = everyone the broadcast still has to send to.

What the count gets wrong, both ways:

- **Too strict:** someone in this broadcast who was already messaged today is counted in both Used and Needed, though Meta counts them once.
- **Too loose:** messages sent outside OpenPing from the same portfolio aren't in `message_events`, so the real number left may be lower. The New broadcast page says so.

Each person is counted once (`uniqExact(contact_id)`), however many broadcasts or duplicate rows they have. The 24 hours roll: a send from 25 hours ago no longer counts.

A waiting broadcast is safe to recheck. The check runs before any contact is taken, so a wait sends nothing and leaves `taken_through`, `retry` and `in_flight` as they were. A chunk left in flight by an earlier crash is recovered on the run that finally sends. Starting a run clears the waiting note.

It doesn't hold the number while it waits, so a smaller broadcast that fits can go first and use what's left.

| Situation | When creating | When a run starts (also scheduled and resumed broadcasts) |
| --- | --- | --- |
| Needed is more than the daily limit itself (can never fit in 24 hours) | **Refused**, 409: "This broadcast needs 6,000,000 people, but Meta allows this WhatsApp account 2,000 different people per 24 hours. Split it into smaller uploads, or wait until Meta raises the limit." | **PAUSED** with the same reason. Nothing is sent. |
| Fits the limit, but not what's left of it today | Created, with a warning in the response | **Waits**: `QUEUED`, checking again every hour ("Waiting for Meta's daily limit. … Checking again at 14:00 UTC."), then sends once there's room. |
| Fits | Created | Sends. |
| Unlimited | Created | Sends. |
| Meta's limit couldn't be read | Created, with "Meta's daily messaging limit couldn't be checked." | Sends anyway, and logs it. |

`GET /broadcasts/allowance` returns the limit, used and available, for the New broadcast page.

## 9. Errors from Meta

| Meta says | What happens to the contact | What happens to the broadcast |
| --- | --- | --- |
| Accepted, with a message ID | `ACCEPTED` (shown as SENT) | Continues. |
| Accepted, no message ID | `UNKNOWN` | Continues. |
| Rate limit: HTTP 429, or codes 4, 80007, 130429, 131056, 131057 (number being upgraded), 133016 | Not sent: goes to `retry` | Waits 2 minutes holding its number, then sends `retry` first. Repeats while Meta keeps refusing. |
| Account-wide: codes 10, 190, 368, 131031, 131042, 132001, 132015, 132016 (permissions, expired token, policy block, account locked, payment, template missing, paused or disabled) | Not sent: goes to `retry` | `PAUSED` with "Meta refused the send: …. Fix it, then press Resume." |
| No answer: timeout, HTTP 408 or 5xx, or no error code | `UNKNOWN` (Meta may have it) | Continues. Never resent automatically. |
| Anything else (invalid number, not on WhatsApp, frequency cap…) | `FAILED` with code and text | Continues. |
| A bug in our code for one send | `UNKNOWN` | Continues. |

The recipient list shows Meta's text, or a plainer explanation for common codes: 131026 not on WhatsApp, 131047 outside the 24-hour window, 131049 Meta's marketing cap per person, 131050 the person stopped marketing messages, 132015 template paused, and others.

## 10. Crashes, restarts and outages

The rule: **a contact is sent at most once automatically, and nobody is dropped without showing on the dashboard.**

| What happens | What the system does |
| --- | --- |
| **Worker killed mid-chunk** (SIGKILL, power, OOM) | Its job wasn't acknowledged, but its lease is still live, so a redelivery does nothing. After 60 seconds the lease expires and the next scheduler tick hands the broadcast to another worker. That worker first **recovers** `in_flight`: each contact with no row in ClickHouse gets an `UNKNOWN` row (nothing is deleted or changed), `in_flight` is cleared, and sending carries on from `taken_through`. Results are recorded every 100 while a chunk sends, so only the unrecorded ones are `UNKNOWN`: at most about 100 plus the sends still waiting for Meta's answer, never the whole chunk of 500. |
| **Unknowns that did reach Meta** | Their `sent`/`delivered` webhook carries `broadcast:contact` and outranks `UNKNOWN`, so they settle by themselves within seconds. |
| **Graceful shutdown** (deploy, SIGTERM) | The running chunk is handed back: results that came back are recorded, contacts not yet sent go to `retry`, only sends cut off mid-request are `UNKNOWN`. The broadcast is `QUEUED` and due now, and the job is redelivered to the next worker at once. |
| **A stalled worker wakes up after being replaced** | Its next take or record doesn't match the row any more, so it stops. It can't send to anyone the new worker took. |
| **Job delivered twice, or two workers race** | Only one claims the broadcast; the other does nothing. |
| **ClickHouse down before a run** | Nothing is sent; the broadcast waits 1 minute holding its number, and retries. |
| **ClickHouse down after Meta accepted a chunk** | Results are retried for 5 minutes. Then the broadcast is `FAILED` ("ClickHouse is unavailable… Press Resume once it is back"), with `in_flight` still set. Resume recovers that chunk as above, and Meta's webhooks (which Meta retries while we answer 503) record what was sent. |
| **PostgreSQL down** | The run fails before or between chunks; nothing unrecorded was sent. The scheduler republishes it. |
| **RabbitMQ down at create** | The broadcast is saved anyway; the scheduler publishes it once the broker is back. |

## 11. Pause, Cancel, Resume, Resend unknown

| Action | Allowed from | Effect |
| --- | --- | --- |
| **Pause** (`POST /broadcasts/{id}/pause`) | `QUEUED`, `SENDING` | Status becomes `PAUSED`. A sending worker stops within one chunk: its next take doesn't match. |
| **Cancel** (`POST /broadcasts/{id}/cancel`) | `QUEUED`, `SENDING`, `PAUSED` | Status becomes `CANCELLED`, final. Nobody not yet taken is ever messaged. |
| **Resume** (`POST /broadcasts/{id}/retry`) | anything but `SENDING` and `CANCELLED` | Back to `QUEUED`, due now, error cleared, published. It carries on from `retry` and `taken_through`. Nobody already taken is sent again. If nobody is left, it says "Every recipient has already been sent to". Also how a rate-limit wait is cut short. |
| **Resend unknown** (`POST /broadcasts/{id}/retry?include_unknown=true`) | same as Resume | Adds every contact whose status is still `UNKNOWN` to `retry`, then resumes. Meta may already have those messages, so it may send a few twice and be charged again. The page asks for confirmation. It's the only way anyone is sent twice, and a person decides it. |

When the run's end and a Pause or Cancel happen at the same time, the user's action wins: the sender's final write only applies while the broadcast is still `SENDING`.

## 12. Webhooks

Meta posts to `POST /webhooks/whatsapp` (verified with `GET` once, when the callback URL is saved).

1. **Signature:** the `X-Hub-Signature-256` HMAC of the exact body, with the app secret. A missing or wrong signature is a 401. Without an app secret, production refuses (503) and development accepts with a warning.
2. **`messages` field, statuses** (`sent`, `delivered`, `read`, `played`, `failed`). Each becomes one `message_events` row:
   - **Who:** from `biz_opaque_callback_data` (`"501:9001"` → broadcast 501, contact 9001). There is no lookup, and the order statuses arrive in doesn't matter. In the live test `delivered` arrived before `sent`, and one `delivered` arrived twice.
   - **Same account:** the broadcasts named in the webhook are looked up in PostgreSQL by ID. A status whose broadcast belongs to a different WABA is stored under broadcast `0`.
   - **No callback data** (a message not sent from a broadcast): stored under broadcast `0`, with its message ID.
   - Meta's error code and text and pricing category are kept.
3. **`messages` field, customer replies:** STOP / START opt-outs ([section 3](#opt-outs)).
4. **Template fields:** status (approved, rejected, paused…), quality, category and component changes update the `templates` row.
5. **Storing:** PostgreSQL changes (opt-outs, templates) are committed first, then the statuses go to ClickHouse. If either fails, the answer is a 503 and Meta retries the whole delivery. Repeats change nothing.

Checked live on 20 October 2026: Meta returns the callback data on `sent`, `delivered` and `read`, for a utility template and for a marketing template with variables and a copy-code button. Not yet seen live: `failed` (needs a send to a number other than the test number) and the Marketing Messages edge (switched off).

## 13. Statuses and counting

### A contact's status in a broadcast

It is the **strongest** of that contact's rows in `message_events`:

| Shown as | Comes from | Strength |
| --- | --- | --- |
| `READ` | Meta `read` or `played` | 16 |
| `DELIVERED` | Meta `delivered` | 12 |
| `FAILED` | sender `FAILED`, or Meta `failed` | 8 |
| `SENT` | sender `ACCEPTED`, or Meta `sent` | 4 |
| `SKIPPED` | sender `SKIPPED` (opted out) | 2 |
| `IN_FLIGHT` (labelled **UNKNOWN** in the UI) | sender `UNKNOWN` | 1 |
| `PENDING` | no row yet | 0 |

So a late `sent` can't move a `READ` contact back, a `delivered` beats a reordered `failed`, and a repeated webhook changes nothing. The API calls UNKNOWN `IN_FLIGHT`, as the frontend always has; the page shows it as UNKNOWN.

### Counts

`counts` for a broadcast = each contact's strongest status, counted, in one ClickHouse query over `message_events`. Contacts with no row yet are `total` minus everyone counted, shown as `PENDING`. For example `READ 2,939,400 · DELIVERED 2,100,000 · SENT 840,000 · FAILED 120,000 · UNKNOWN 600`.

### Delivery outcome

A one-word summary, separate from the run's status:

| Outcome | When |
| --- | --- |
| `PENDING` | someone is still `PENDING` |
| `UNKNOWN` | someone is `UNKNOWN` |
| `PARTIAL_FAILURE` / `FAILED` | some failed, with or without anyone accepted |
| `AWAITING_DELIVERY` | everyone accepted, some not yet delivered |
| `DELIVERED` | everyone delivered or read |
| `SKIPPED` | everyone skipped |

A `COMPLETED` broadcast means the sender is finished. Deliveries and reads keep arriving by webhook afterwards.

## 14. The API

All broadcast endpoints need a login. Creating, testing and media need the `create_broadcast` permission; uploading needs `create_contact`. A user only sees their own broadcasts.

| Endpoint | Returns |
| --- | --- |
| `GET /broadcasts/templates` | Sendable templates and the variables each needs. |
| `GET /broadcasts/allowance` | Meta's daily messaging limit for the connected number: `known`, `unlimited`, `limit`, `used` (last 24 hours), `available`. |
| `POST /broadcasts` | Create ([section 6](#6-creating-a-broadcast)). |
| `POST /broadcasts/preview`, `/test`, `/media` | [Section 5](#5-templates-and-variables). |
| `GET /broadcasts?limit=&offset=` | Your broadcasts, newest first, each with `counts` and `delivery_outcome`. If ClickHouse is down, they're listed with empty counts. |
| `GET /broadcasts/{id}?limit=&offset=` | The broadcast, its `counts`, `delivery_outcome`, and a page of `recipients` in send order. Each recipient has contact ID, name (the file's), phone, status, message ID, error code, error and a plain `error_label`, and `updated_at`. Contacts are paged from PostgreSQL and their statuses read from ClickHouse for just that page. 503 if ClickHouse is down. |
| `GET /broadcasts/{id}/report` | Counts, outcome, `total`, `delivered_total` (delivered + read) and `read_total`. |
| `GET /broadcasts/{id}/export.csv` | Every recipient: phone, name, status, reason, message ID, error code, error, updated at. Built in pages of 1,000. |
| `POST /broadcasts/{id}/pause`, `/cancel`, `/retry` | [Section 11](#11-pause-cancel-resume-resend-unknown). |
| `GET /health/analytics` | Whether ClickHouse answers (always 200; alert on `"unreachable"`). |

## 15. The frontend

The frontend (TanStack Start, `frontend/`, http://localhost:3000 in development) talks only to the API above.

**Contacts page** (`/dashboard/contacts`)

1. Pick a CSV or Excel file. The browser reads its header row and matches it to Name, Phone number, Phone country code (optional), Instagram and Facebook by common header names. The user can change any match.
2. **Upload contacts** starts the upload, then reads the file and sends its rows 5,000 at a time ("Sending people.csv… 120,000 rows. Keep this page open until it's sent."). No file is sent. Then: "Importing people.csv in the background: 400,000 of 1,000,000 rows saved. You can leave this page."
3. At the end it shows the summary ("6 rows, 3 new contacts, 1 already saved, 1 without a usable number"), or the failure reason.
4. The table below lists every contact with search, sorting, paging and the opt-out toggle. A number without a separate country code shows as `+919876543210`.

**New broadcast page** (`/dashboard/broadcasts/new`)

1. **Name** (for your records) and **template**. Only approved templates are listed; unsupported ones show the reason. The template's body text is shown.
2. **Values:** for each variable, "Same text for everyone" or a field, filled per person. The fields are name, phone, Instagram, Facebook, plus the chosen file's own columns. Media headers take an uploaded file or a public URL; location headers take coordinates.
3. **Recipients:**
   - **Everyone in an uploaded file:** a list of imported files with their contact counts.
   - **Pick contacts:** a searchable list of the first 200, with checkboxes and an "opted out" badge.

   Below the list it shows Meta's daily limit ("Meta allows 2,000 different people per 24 hours. 1 messaged in the last 24 hours, 1,999 left."). More recipients than the limit **disables Send** with a red explanation; more than what's left today shows an amber note that the broadcast will wait for room.
4. **Check and send:**
   - **Test send** to one contact.
   - **Send at** (optional, local time).
   - For marketing templates, a consent checkbox the user must tick.
5. **Send to N** / **Schedule for N**. It sends an `Idempotency-Key` that is the same for the whole visit, then opens the broadcast's page.

**Broadcasts list** (`/dashboard/broadcasts`)

- Every broadcast, with status, a delivery bar and counts. It refreshes every 4 seconds.
- `QUEUED` shows as **SCHEDULED** (in the future), or **WAITING** (a rate-limit wait).
- `COMPLETED` shows as **SEND FINISHED**: deliveries can still arrive.

**Broadcast page** (`/dashboard/broadcasts/{id}`)

- **Summary and counts:** template, category, language, recipient count, the schedule if any, the delivery bar and counts, and the error or waiting reason.
- **Recipients:** the first 500, with status, reason and message ID.
- **Refreshing:** every 4 seconds. It stops once the broadcast is finished and nobody is pending, unknown or merely sent, or after about 10 minutes (reload to resume).
- **Buttons:**
  - **Pause** and **Cancel**, with confirmation for Cancel;
  - **Resume**;
  - **Resend unknown**, with a confirmation that it may duplicate messages;
  - **Export CSV**.

## 16. Settings

In `api/.env` (see `api/.env.example`):

| Setting | Default | What it does |
| --- | --- | --- |
| `DATABASE_URL` | local `openping` | PostgreSQL. |
| `RABBITMQ_URL` | local | RabbitMQ. |
| `CLICKHOUSE_URL` | local | ClickHouse (database `openping`). |
| `BROADCAST_RATE_LIMIT` | `0` | Messages per second per number. 0 = 90% of Meta's throughput for the number, read before each run. A value only ever lowers it. |
| `BROADCAST_CONCURRENCY` | `0` | Cap on sends in flight at once. 0 = rate × 0.25 s. |
| `DEFAULT_COUNTRY_CODE` | `91` | Added to imported 10-digit numbers without a code. |
| `META_USE_MM_LITE` | `false` | Send marketing templates through Meta's Marketing Messages edge. |
| `META_*` | | The WhatsApp app and number. Normally saved by connecting WhatsApp in the app, which stores them in `whatsapp_connections`. |

Fixed in code: 500 contacts per chunk, results recorded every 100, 60-second lease, 15-second heartbeat and scheduler tick, 2-minute rate-limit wait, 1-minute wait while ClickHouse is down, 5-minute ClickHouse retry, 5,000 rows per upload batch, 5-second wait before a failed batch is retried, 1 hour for the browser to send every row before an upload counts as abandoned, 13-month ClickHouse retention.

## 17. Speed and limits

Measured on the dev machine, 20 October 2026, with 6,000,000 contacts in one upload and 14 million `message_events` rows (Meta stubbed):

| What | Time |
| --- | --- |
| Uploading a 1,000,000-row CSV (34 MB) in Chromium, one import worker, 20 October 2026 | rows all sent in **5.5 s** (each batch answered in 16 ms); saved by the worker in **110 s** (~9,000 rows/s) |
| Dashboard counts | 0.5 s |
| Recipient page 1 / a page 3M deep / an export page of 1,000 | 0.016 s / 0.38 s / 0.03 s |
| Finding the UNKNOWN contacts (Resend unknown) | 0.33 s |
| The sender, if Meta answered instantly (chunks of 50, 10 at a time) | 575 sends/s |

**Sending speed is set by Meta, not by us.** Each run reads the number's limit and paces to it ([section 8](#how-fast-it-sends)):

| Number | Sends at | 6M take |
| --- | --- | --- |
| Normal (`STANDARD`, 80/s) | 72/s | **about 23 hours** |
| Upgraded by Meta (1,000/s) | 72/s until Meta's level name for it is known; 900/s after | about 23 hours; **about 2 hours** after |

Meta upgrades a number automatically once the business has the Unlimited messaging limit, the number has messaged 100,000+ unique people in 24 hours, and its quality is Medium or better ([Meta: throughput](https://developers.facebook.com/documentation/business-messaging/whatsapp/throughput)).

**The daily messaging limit decides whether a big list can go out at all.** Meta caps how many different people a business portfolio can message per 24 hours: 250 for a new portfolio, then 2,000, 10,000, 100,000 and Unlimited. It rises one step when you use half your limit in 7 days with good quality ([Meta: messaging limits](https://developers.facebook.com/documentation/business-messaging/whatsapp/messaging-limits)). 6M people in a day needs Unlimited; the connected number is at 2,000 today. A broadcast bigger than the limit is refused ([section 8](#how-many-people-it-may-reach-today)).

Other limits:

- One file per broadcast; combine lists into one upload.
- One Excel sheet holds at most 1,048,576 rows; use CSV for more.
- A contact's own name is never updated by a later file (by design); the file's name is used in that file's broadcasts.
- Phone length rules assume 10-digit national numbers for the default country.

## 18. Tests

Run from `api/` with the docker-compose services up and `DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests`:

| Test | Covers |
| --- | --- |
| `test_contacts_parser.py` | Turning the browser's rows into contacts: header matching, mappings, `fields`, blank and unusable rows. |
| `test_contacts_shared.py` | Phone rules, one contact per number, merging old duplicates, every user sees the same contacts. |
| `test_uploads.py` | Rows in numbered batches, summary, `fields`, batches out of order or sent twice, one batch saved twice at once, not `DONE` until every row is saved, the 5,000-row limit, RabbitMQ refusing a batch, no valid rows, an abandoned upload, the worker down for two hours (nothing failed or lost), the real queue and worker after an outage with a failed batch retried. |
| `test_broadcasts_api.py` | The whole flow: create, send, values from a file, webhooks, failures, rate limit and Resume, unknowns and Resend unknown, a faked crash, pause, schedule, cancel, test send, export, opt-outs. |
| `test_broadcast_edge_cases.py` | Reordered and repeated webhooks, early webhooks, unknown outcomes, bad signatures, another WABA, invalid variables, a 80-contact broadcast with every kind of outcome across two chunks. |
| `test_broadcast_consumer.py` | RabbitMQ: one broadcast per number at a time, numbers in parallel, duplicate jobs, the scheduler and rate-limit hold, a worker killed with SIGKILL mid-send, a graceful shutdown, dead letters, broker down. |
| `test_campaign_report.py` | The report and dashboard counts, repeats, ClickHouse down before and during a send. |
| `test_webhook_reliability.py` | Webhook signatures, duplicates, concurrency, ClickHouse down, lost acknowledgements, late callbacks. |
| `test_duplicate_sends.py` | Idempotency-Key on create, the unique contact-per-upload rule. |
| `test_clickhouse_schema.py` | The table, its key and retention, strongest status, retiring the old tables. |
| `test_broadcast_payload.py`, `test_meta_payload.py`, `test_broadcast_media.py` | Building Meta's message from a template and variables. |

## 19. Where the code is

| Part | File |
| --- | --- |
| Contacts: model, phone rules, file reading, endpoints | `api/modules/contacts/` (`model.py`, `parser.py`, `controller.py`) |
| Uploads: model, row import and cleanup, endpoints | `api/modules/uploads/` (`model.py`, `importer.py`, `controller.py`); the file reader is `frontend/src/lib/sheet.ts` |
| Broadcasts: model, endpoints | `api/modules/broadcasts/model.py`, `controller.py`, `schemas.py`, `route.py` |
| Filling templates | `api/modules/broadcasts/payload.py` |
| The send loop | `api/modules/broadcasts/sender.py` |
| Queues and scheduler | `api/modules/broadcasts/queue.py`, `consumer.py` |
| ClickHouse table and reads | `api/modules/analytics/clickhouse.py`, `reports.py`, `model.py` |
| Webhooks | `api/modules/webhooks/controller.py` |
| Sending to Meta | `api/modules/whatsapp/client.py` |
| Database setup and migrations | `api/modules/db/session.py` |
| Background tasks started | `api/main.py` |
| Frontend pages | `frontend/src/routes/dashboard/contacts/`, `frontend/src/routes/dashboard/broadcasts/` |
| Design history | `docs/Messaging/upload-based-sending.md`, `queue-decision.md`, `clickhouse-decision.md` |
