# Upload-based sending

Status: **proposed, 20 October 2026. Not built.** Reviewed the same day; see [Review](#review) for what changed and why.

> **Changed since:** `upload_contacts` below is no longer a PostgreSQL table. Each upload's list, with its `fields`, lives in Redis until its broadcasts are done, then is deleted. See [docs/broadcast.md, Redis](../broadcast.md#redis).

A user uploads a file of numbers. Each number becomes a **contact**: one per phone number, shared by everyone. A **broadcast** sends a template to everyone in an **upload**. The sender walks the upload's contacts in order and remembers how far it got. **ClickHouse** records what happened to every message.

There is no send list: no table with a row per person per broadcast.

## Tables

### PostgreSQL: 4 tables

**`contacts`:** one row per phone number.

| Column | Notes |
| --- | --- |
| `id` | The contact ID |
| `phone` | `{country_code, number}` in digits, as before |
| `phone_digits` | Both joined, e.g. `919876543210`, computed by PostgreSQL. **Unique**: a number is never stored twice. |
| `name` | From the first file that had this number. Never changed by later files. |
| `created_by` | The user who added it first |
| `created_at` | |

**`uploads`:** one row per file.

| Column | Notes |
| --- | --- |
| `id` | The upload ID |
| `file_name`, `uploaded_by`, `created_at` | |
| `column_mapping` | Which file column is the name, phone and country code, as chosen at upload |
| `status`, `error` | `IMPORTING`, then `DONE` or `FAILED` with the reason |
| `rows_done` | Non-blank rows read so far: where an import resumes after a crash, and the row total once it's `DONE` |
| `invalid_rows`, `new_contacts`, `contacts` | For the summary. `contacts` counts each number once, even if the file repeats it. |
| `updated_at` | Moved by every chunk. An `IMPORTING` upload that hasn't moved for 5 minutes lost its job and is queued again. |

**`upload_contacts`:** which contacts are in which file, and what that file said about them.

| Column | Notes |
| --- | --- |
| `upload_id`, `contact_id` | Primary key: a contact is linked to a file once. The key's order is the order the sender reads in. |
| `fields` | This file's row for the contact, every column except the phone: `{"name": "Ada", "coupon": "DIWALI20"}` |

**`broadcasts`:** one row per campaign. The existing table, with the send list replaced by two columns.

| Column | Notes |
| --- | --- |
| `id` | The broadcast ID |
| `upload_id` | Who to send to |
| `template_id`, `variables`, `phone_number_id`, `run_after` | What to send, from which number, when. `variables` maps template placeholders to file columns, e.g. `{{1}}` → `name`. |
| `status` | `QUEUED`, `SENDING`, `PAUSED`, `CANCELLED`, `COMPLETED` or `FAILED`, plus the existing lease |
| `error` | Existing: why the sender paused, failed or is waiting, e.g. "Meta refused the send: template paused" |
| `total` | How many contacts the upload has, counted at create |
| `taken_through` | The last contact ID the sender has **taken** from the upload. Moved before sending. |
| `in_flight` | The contact IDs taken whose results aren't **recorded** yet. Set when taken, cleared once their results are in ClickHouse. |
| `retry` | Contact IDs Meta refused **without sending** (a rate limit, or an account-wide error): sent first on the next run. |

`templates`, `users` and `opt_outs` already exist and don't change.

### ClickHouse: 1 table

**`message_events`:** one row per thing that happened to a message. It is append-only: rows are never edited.

| broadcast_id | contact_id | message_id | status | error | time |
| --- | --- | --- | --- | --- | --- |
| 501 | 9001 | wamid.A | SENT | | 10:00 |
| 501 | 9001 | wamid.A | DELIVERED | | 10:01 |
| 501 | 9001 | wamid.A | READ | | 10:05 |
| 501 | 9002 | | FAILED | invalid number | 10:00 |

Sorted by `(broadcast_id, contact_id, status, event_ts, message_id)`, so one broadcast's rows sit together and an exact repeat collapses. The message ID is in the key so statuses without callback data, which all share broadcast `0`, don't collapse into each other. A contact's status in a broadcast is its strongest row: `UNKNOWN` < `SENT` < `FAILED` < `DELIVERED` < `READ`. Repeated or late rows never move it backwards. Counts, reports and the dashboard all read this table.

Inserts use ClickHouse's `async_insert` with `wait_for_async_insert=1`: ClickHouse groups the many small webhook inserts into a few big writes, and each request still waits until its row is stored.

### Queue: RabbitMQ

**Unchanged from today** ([queue-decision.md](queue-decision.md)): one queue per sending number with a single active consumer, a job is just a broadcast ID, and the scheduler publishes broadcasts when they're due. Imports get one more queue, `import`, where a job is an upload ID.

## Example

```
contacts                         uploads
9001  919876543210  Ada          77  diwali.csv
9002  919000000001  Grace        78  newyear.csv
9003  919111111111  Alan

upload_contacts                          broadcasts
77  9001  {name: Ada,   coupon: D20}     501  diwali_offer → upload 77   taken_through 9001  in_flight []
77  9002  {name: Grace, coupon: D25}     502  newyear      → upload 78   taken_through 0     in_flight []
78  9001  {name: Ada L.}   ← same contact, this file's own name
78  9003  {name: Alan}
```

Ada is one contact, in two files and two broadcasts. Broadcast 502 greets her as "Ada L.", because that's what file 78 says; the contact still says "Ada".

## 1. Upload

1. The user uploads a CSV (`POST /uploads`). If its headers have no phone or name column it's refused straight away. Otherwise it is saved to `UPLOAD_DIR`, gets an upload ID, say `77`, and an `import` job is queued. The user gets an answer straight away and the page polls `GET /uploads/77` for progress.
2. One worker reads the file from `rows_done` onward, 5,000 rows at a time. For each chunk, in one transaction:
   1. **Clean the numbers** (`normalize_phone`): digits only, with a country code. Rows without a usable number are counted as invalid. The rules:
      - A number written with `+` or `00` has its own code and is kept as written, whatever the country code column says.
      - A number with a country code column: the two joined.
      - Neither: `DEFAULT_COUNTRY_CODE` (default `91`) is added to a 10-digit number, after dropping a leading `0`. A longer number is taken to include its code already and is kept as written.
      - Fewer than 10 digits, or more than 15 in total: invalid.
   2. **Create the missing contacts**, sorted by phone: `INSERT … ON CONFLICT (phone) DO NOTHING RETURNING id`. New numbers get a contact; existing ones are left exactly as they are. The returned rows are the new-contact count.
   3. **Link every number in the chunk, new or existing,** with the row's other columns as `fields`: `INSERT INTO upload_contacts … ON CONFLICT DO NOTHING`. A number twice in one file keeps its first row.
   4. Add to `rows_done` and the counts, **only if `rows_done` still has the value this worker read**. Otherwise another worker has this upload: roll back and stop.
3. If the worker crashes, the job is redelivered (or requeued once the upload goes stale) and carries on from `rows_done`. Two workers on one upload can't both import a chunk.
4. At the end of the file the upload is `DONE` and the file is deleted, and the user sees, for example: **5,000,000 rows: 2,000,000 new contacts, 3,000,000 already saved, 12 without a usable number.** No valid rows at all is `FAILED`.

Measured on the dev machine: 100,000 rows in about 12 seconds, new or existing, so **6M rows take about 12 minutes**. If that's too slow, loading each chunk with `COPY` is the next step.

A broadcast can only use a `DONE` upload, and an upload with broadcasts can't be deleted.

Use CSV for big lists: one Excel sheet holds at most 1,048,576 rows.

Picking contacts on the New broadcast page still works: the selection is saved as an upload, with each contact's own name as `fields`, so there is one way to send.

## 2. Send

1. **Create:** the user creates broadcast `501`: template `diwali_offer`, upload `77`, `{{1}}` → `name`. That's one row; nothing is copied. It is queued like today.
2. **Run:** the worker that gets the job takes the broadcast's lease (as today). If `in_flight` isn't empty, an earlier worker crashed: it [recovers](#crashes) first. Then it loops over chunks of 50:
   1. Read the next contacts: the `retry` list if there is one, otherwise the next 50 of upload 77 after `taken_through`, with their `fields`.
   2. **Take them:** `UPDATE broadcasts SET taken_through = <last>, in_flight = <their ids> WHERE id = 501 AND taken_through = <old> AND in_flight = '[]' AND status = 'SENDING'` (for retries: `retry` moves into `in_flight` the same way), and commit, before sending. If no row changes, the broadcast was paused or cancelled, or another worker owns it: stop.
   3. Leave out anyone who opted out.
   4. Send to Meta, several at a time. Template values come from the contact's `fields` in this upload, falling back to the contact's own `name`. Each send carries `biz_opaque_callback_data: "501:9001"` (broadcast and contact).
   5. Write each result to ClickHouse: `ACCEPTED` with the message ID, `FAILED` with the reason, `UNKNOWN`, or `SKIPPED` for an opt-out.
   6. **Mark them recorded:** `UPDATE broadcasts SET in_flight = '[]', retry = retry || <refused without sending> WHERE id = 501 AND in_flight = <their ids>`.
3. **Finish:** when `retry` is empty and no contacts are left after `taken_through`, the broadcast is `COMPLETED`.

### Errors from Meta

- **Throughput limit** (`130429` and the rest of today's temporary codes): those contacts go to `retry`, and the broadcast waits 2 minutes holding its number, as today. They haven't gone out, so this can't duplicate.
- **Account-wide errors** (token expired, permission denied, account locked, payment problem, template missing, paused or disabled): every remaining send would fail the same way, so those contacts go to `retry` and the broadcast is `PAUSED` with the reason, instead of writing millions of failures. Resume sends them first.
- **No answer** (timeout, 5xx): the message may have gone, so it is written as `UNKNOWN` and not resent. If it did go, Meta's webhook moves it to `SENT` or later.
- **Anything else:** `FAILED` for that contact.

### Crashes

The rule: **a contact is sent at most once, automatically. Nobody is dropped without showing up on the dashboard.**

- **No duplicates.** A contact is taken by moving `taken_through` past it (or out of `retry`) into `in_flight`, and that only happens if both still have the values the worker read. Two workers, or a stalled worker that wakes up after its lease was taken over, can't both take the same contact: the second update changes nothing and that worker stops. Nothing is ever resent automatically.
- **No silent skips.** If a worker dies, `in_flight` holds the contacts it may or may not have sent. The next worker, before sending anything:
  1. Looks those contacts up in ClickHouse.
  2. Writes `UNKNOWN` for each one with no row yet. It doesn't delete or change anything.
  3. Clears `in_flight` and carries on.
- **A graceful shutdown** (a deploy) does better: results that came back are recorded, contacts not yet sent go to `retry`, and only sends cut off mid-request are `UNKNOWN`.
- **Unknowns settle by themselves.** Any of them that reached Meta get a `sent` webhook within seconds, carrying `501:9001`, which beats `UNKNOWN`. A contact still `UNKNOWN` after that almost certainly never reached Meta.
- **Resend unknown** (Resume with `include_unknown`, as on the broadcast page today) adds contacts whose status is still `UNKNOWN` to `retry`, after a confirmation saying it may duplicate a few messages. It is the only resend, and a person decides it.
- **How many:** at most one chunk (50) per crash, and in practice only the sends still waiting for Meta's answer (10 at a time today).
- **A job delivered twice** finds the lease taken and does nothing, as today.
- **ClickHouse down:** nothing is sent until it's back, and a chunk's results are retried for 5 minutes before the broadcast stops (today's rules). `in_flight` stays set, so Resume recovers that chunk as above, and Meta's webhooks still record what was sent.

### Pause, Cancel, Resume

Unchanged from today: they change `status`. The take step only works while the broadcast is `SENDING`, so it stops within one chunk. Resume queues the broadcast again and it carries on from `taken_through`.

## 3. Meta's statuses

Meta's webhook says, for example, "wamid.A was delivered", with callback data `501:9001`:

1. Add a row: `501, 9001, wamid.A, DELIVERED`.

That's all. No lookup, and the order doesn't matter: in the live test, `delivered` arrived before `sent`, and one `delivered` arrived twice. The strongest-status rule handles both.

A status without callback data (a message OpenPing didn't send from a broadcast) is stored with broadcast `0`. So is one whose callback data names a broadcast of a different WABA: the one check is a primary-key lookup of the broadcasts in the webhook, in PostgreSQL. If ClickHouse is down the webhook answers 503 and Meta retries it, as today.

### Checked against Meta, 20 October 2026

- **Docs:** Meta's [status webhook reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/status) says the field is "only included if the business set a `biz_opaque_callback_data` value when sending the message". It isn't limited to particular statuses. The [changelog](https://developers.facebook.com/docs/whatsapp/business-platform/changelog) puts the maximum at 512 characters; `"501:9001"` needs about 20.
- **Live test**, from the connected number to the test number 91 7735322819, on `/messages`:

  | Template | Callback data | `sent` | `delivered` | `read` |
  | --- | --- | --- | --- | --- |
  | `hello_world` (utility, no variables) | `501:9001` | returned | returned | returned |
  | `discount_code_offer` (marketing, body variables, copy-code button) | `502:9001` | returned | returned | returned |

- **Not tested:**
  - `failed` webhooks: the only way to cause one is sending to a number that isn't the test number. The docs don't exclude it. If one ever arrives without the field, it's stored under broadcast `0`, and that contact keeps its `SENT` status.
  - The Marketing Messages (MM Lite) route: it's switched off here (`META_USE_MM_LITE`). Repeat this test before switching it on.
  - Messages with buttons that need a reply: one unanswered [community report](https://developers.secure.facebook.com/community/threads/322565474225217) says the field was missing for those.

## 4. Dashboard

Everything comes from `message_events`, by broadcast ID:

- **Counts:** each contact's strongest status, counted, for example `READ 3,000,000 · DELIVERED 2,500,000 · FAILED 200,000 · UNKNOWN 12`. Contacts with no row are `total` minus everyone with a row, shown as **pending**. The API still calls `UNKNOWN` `IN_FLIGHT`, as the frontend always has.
- **Recipient list and CSV export:** a page of the upload's contacts in send order (PostgreSQL), each with its status from `message_events`. Phone from `contacts`, name from the upload's `fields`.

Counting reads every row of the broadcast. No extra table is built for speed: at 6M contacts it takes half a second (step 7 below), so none is needed.

## Decisions

1. **One file per broadcast.** Users who need several lists combine them into one upload.
2. **Default country code `+91`**, set by `DEFAULT_COUNTRY_CODE`. It is only added to numbers without a code (rules in [Upload](#1-upload)).
3. **Built on the `clickhouse-only` branch**, reusing its ClickHouse work.

## Build steps

1. Contacts: unique phone, shared by all users; merge existing duplicates. **Done:** `test_contacts_shared.py`.
2. Uploads: file upload, import job with `fields`, summary. **Done:** `test_uploads.py`.
3. Sending: broadcasts by upload with `taken_through` / `in_flight` / `retry`, crash recovery, callback data, values from `fields`, results to ClickHouse, pause on account-wide errors. **Done.**
4. Webhooks: write the row from the callback data; `async_insert`. **Done.**
5. Dashboard, export and Resend unknown, from `message_events`. **Done.**
6. Remove the old send list (`broadcast_recipients`) and the tables it needed (`recipient_state`, `message_statuses`), and the 30-day close-out that pruned it. **Done.** Steps 3–6 landed together: the old send list couldn't be removed piece by piece without breaking the webhook and dashboard in between.
7. Tests:
   - A crash at every step of a chunk: no contact is sent twice, and every contact ends with a row. **Done:** `test_broadcast_consumer.py` (a worker killed with SIGKILL mid-chunk, and a graceful shutdown), `test_broadcasts_api.py`, `test_campaign_report.py`.
   - A stalled worker that wakes up after its lease was taken over can't send. **Done:** the compare-and-set on `taken_through` / `in_flight`; two concurrent runs of one broadcast in `test_broadcasts_api.py`.
   - 60 lakh contacts with Meta stubbed. **Done, 20 October 2026**, on the dev machine, isolated test databases:

     | What | Time |
     | --- | --- |
     | 6M contacts + upload links, written in PostgreSQL | 140 s (one SQL statement; the importer measured about 12 minutes) |
     | 14M `message_events` rows (sent, delivered, read, failed, unknown, repeats) | 5 s |
     | Dashboard counts, unmerged / merged | 0.5 s / 0.5 s |
     | Recipient page 1 / page at 3M / export page of 1,000 | 0.016 s / 0.38 s / 0.03 s |
     | Contacts still UNKNOWN (for Resend unknown) | 0.33 s |
     | Sender, Meta answering instantly | 575 sends/s |
     | Sender, Meta taking 200 ms per send, 10 at a time | 49 sends/s: **6M take about 34 hours** |

     Two fixes came out of it. The recipient page fetches the page's ids first, then those rows, instead of offsetting a join. And an import runs `ANALYZE` when it finishes: without statistics, page 1 took 0.6 s instead of 16 ms right after a big import.

     Sending speed is Meta's, not ours. Meta's default throughput is 80 messages a second per number, so 6M take at least 21 hours. `BROADCAST_CONCURRENCY=10` only reaches about 50 a second; 16 would reach Meta's 80. And Meta's daily messaging limit (unique people per 24 hours, by account tier) has to allow 6M at all.
   - Live on the test number. **Done, 20 October 2026:** a one-row upload with 91 7735322819 was imported by the API's import job, broadcast 399 (`hello_world`) was sent by the API's broadcast job (`COMPLETED`, nothing left in flight), and Meta's `delivered` webhook came back with its callback data and landed on contact 88: the dashboard read `DELIVERED 1` with the message ID. (An earlier try stopped before sending because the stored WhatsApp token had expired; nothing was sent.)

## Review

Problems found in the first version of this plan, and what replaced them.

| # | Problem | Fix |
| --- | --- | --- |
| 1 | Webhooks had to find their row by `message_id`. ClickHouse has no fast single-row lookup, and there could be millions of webhooks. | Each send carries `biz_opaque_callback_data` with broadcast and contact; Meta sends it back. Checked in the docs and live (above). |
| 2 | A webhook that beat the `SENT` row was "filled in later": that is editing rows, which ClickHouse is bad at and this table never does. | Gone with 1: every webhook row is complete when written. |
| 3 | A new queue per broadcast meant workers subscribing and unsubscribing at run time, and it threw away the per-number queues, lease, scheduler and backoff we already built and tested. | Keep today's queue. The send list's job (what's left) becomes two columns. |
| 4 | Before each batch, the sender asked ClickHouse who already had a result. ClickHouse decided whether someone got a second message. | Contacts are taken in PostgreSQL, with a compare-and-set update, before sending. A contact is taken once. |
| 5 | A crash meant up to 500 people marked unknown and never sent, even if the batch crashed before sending anything. | `in_flight` shows exactly which contacts were hit. Its contacts are `UNKNOWN` until Meta's webhooks settle them; what's left can be resent by a person. |
| 6 | One cursor moved before sending would silently drop a crashed chunk; moved after, it would resend it. And a stalled worker's heartbeat keeps its lease alive after another worker takes over. | `taken_through` and `in_flight`, moved by compare-and-set: whichever worker is behind can't take or record anything. Built with `retry` too, so contacts Meta refused without sending aren't lost when they're already taken. |
| 7 | Upload chunks imported in parallel insert overlapping numbers in different orders, which deadlocks in PostgreSQL, and nothing said how "all chunks done" was known. | One import job per upload, chunks in order with `rows_done`; numbers sorted per chunk. 6M rows take about 12 minutes. |
| 8 | Existing contacts keep their first name, so `{{name}}` greeted people with whatever the first uploader typed. | Each file's row is kept in `upload_contacts.fields`, and the template reads from it. The contact itself still never changes. |
| 9 | A token that expired or a paused template would have written 6M failures. | Account-wide errors pause the broadcast with the reason. |
| 10 | Millions of one-row webhook inserts make too many small parts in ClickHouse. | `async_insert`. |
| 11 | Unanswered: a broadcast on an upload still importing, deleting an upload in use, and the existing pick-contacts page. | Only `DONE` uploads; uploads in use can't be deleted; a selection is saved as an upload. |
| 12 | Counting from the raw table is assumed fast enough at 6M. | Measured in build step 7. No extra table until a test proves it's needed. |
