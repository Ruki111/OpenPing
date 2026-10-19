# Upload-based sending

Status: **proposed, 20 October 2026. Not built.** Reviewed the same day; see [Review](#review) for what changed and why.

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
| `stop_reason` | New: why the sender paused or failed it, e.g. "template paused by Meta" |
| `total` | How many contacts the upload has, counted at create |
| `taken_through` | The last contact ID the sender has **taken**. Moved before sending. |
| `sent_through` | The last contact ID whose results are **recorded**. Moved after the results are in ClickHouse. |

`templates`, `users` and `opt_outs` already exist and don't change.

### ClickHouse: 1 table

**`message_events`:** one row per thing that happened to a message. It is append-only: rows are never edited.

| broadcast_id | contact_id | message_id | status | error | time |
| --- | --- | --- | --- | --- | --- |
| 501 | 9001 | wamid.A | SENT | | 10:00 |
| 501 | 9001 | wamid.A | DELIVERED | | 10:01 |
| 501 | 9001 | wamid.A | READ | | 10:05 |
| 501 | 9002 | | FAILED | invalid number | 10:00 |

Sorted by `(broadcast_id, contact_id)`, so one broadcast's rows sit together. A contact's status in a broadcast is its strongest row: `UNKNOWN` < `SENT` < `FAILED` < `DELIVERED` < `READ`. Repeated or late rows never move it backwards. Counts, reports and the dashboard all read this table.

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
77  9001  {name: Ada,   coupon: D20}     501  diwali_offer → upload 77   taken 9001  sent 9001
77  9002  {name: Grace, coupon: D25}     502  newyear      → upload 78   taken 0     sent 0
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
2. **Run:** the worker that gets the job takes the broadcast's lease (as today). If `taken_through` is ahead of `sent_through`, an earlier worker crashed: it [recovers](#crashes) first. Then it loops over chunks of 50:
   1. Read the next 50 contacts of upload 77 after `taken_through`, with their `fields`.
   2. **Take them:** `UPDATE broadcasts SET taken_through = <last> WHERE id = 501 AND taken_through = <old> AND status = 'SENDING'`, and commit, before sending. If no row changes, the broadcast was paused or cancelled, or another worker owns it: stop.
   3. Leave out anyone who opted out.
   4. Send to Meta, several at a time. Template values come from the contact's `fields` in this upload, falling back to the contact's own `name`. Each send carries `biz_opaque_callback_data: "501:9001"` (broadcast and contact).
   5. Write each result to ClickHouse: `SENT` with the message ID, or `FAILED` with the reason.
   6. **Mark them recorded:** `UPDATE broadcasts SET sent_through = <last> WHERE id = 501 AND sent_through = <old>`.
3. **Finish:** when no contacts are left after `taken_through`, the broadcast is `COMPLETED`.

### Errors from Meta

- **Throughput limit** (`130429` and the rest of today's temporary codes): wait and resend those contacts, as today. They haven't gone out, so this can't duplicate.
- **Account-wide errors** (token expired, template paused or deleted, payment problem, messaging limit reached): every remaining send would fail the same way, so the broadcast is `PAUSED` with the reason, instead of writing millions of failures.
- **No answer** (timeout, 5xx): the message may have gone, so it is written as `UNKNOWN` and not resent. If it did go, Meta's webhook moves it to `SENT` or later.
- **Anything else:** `FAILED` for that contact.

### Crashes

The rule: **a contact is sent at most once, automatically. Nobody is dropped without showing up on the dashboard.**

- **No duplicates.** A contact is taken by moving `taken_through` past it, and that only happens if `taken_through` still has the value the worker read. Two workers, or a stalled worker that wakes up after its lease was taken over, can't both take the same contact: the second update changes nothing and that worker stops. Nothing is ever resent automatically.
- **No silent skips.** If a worker dies, `taken_through` is ahead of `sent_through`, and the contacts between them are the ones it may or may not have sent. The next worker, before sending anything:
  1. Looks those contacts up in ClickHouse.
  2. Writes `UNKNOWN` for each one with no row yet. It doesn't delete or change anything.
  3. Moves `sent_through` up to `taken_through` and carries on.
- **Unknowns settle by themselves.** Any of them that reached Meta get a `sent` webhook within seconds, carrying `501:9001`, which beats `UNKNOWN`. A contact still `UNKNOWN` after that almost certainly never reached Meta.
- **Resend unknown** on the broadcast page sends again to contacts whose status is still `UNKNOWN`, after a confirmation saying it may duplicate a few messages. It is the only resend, and a person decides it.
- **How many:** at most one chunk (50) per crash, and in practice only the sends still waiting for Meta's answer (10 at a time today).
- **A job delivered twice** finds the lease taken and does nothing, as today.
- **ClickHouse down:** nothing is sent until it's back, and a chunk's results are retried for 5 minutes before the broadcast stops (today's rules). `sent_through` stays behind, so Resume recovers that chunk as above.

### Pause, Cancel, Resume

Unchanged from today: they change `status`. The take step only works while the broadcast is `SENDING`, so it stops within one chunk. Resume queues the broadcast again and it carries on from `taken_through`.

## 3. Meta's statuses

Meta's webhook says, for example, "wamid.A was delivered", with callback data `501:9001`:

1. Add a row: `501, 9001, wamid.A, DELIVERED`.

That's all. No lookup, and the order doesn't matter: in the live test, `delivered` arrived before `sent`, and one `delivered` arrived twice. The strongest-status rule handles both.

A status without callback data (a message OpenPing didn't send from a broadcast) is stored with broadcast `0`. If ClickHouse is down the webhook answers 503 and Meta retries it, as today.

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

- **Counts:** each contact's strongest status, counted, for example `READ 3,000,000 · DELIVERED 2,500,000 · FAILED 200,000 · UNKNOWN 12`. Contacts with no row are `total` minus everyone with a row, shown as **pending**.
- **Recipient list and CSV export:** the same rows, with phone from `contacts` and name from the upload's `fields`.

Counting reads every row of the broadcast. No extra table is built for speed: build step 7 times it at 6M contacts, and only a measured problem changes that.

## Decisions

1. **One file per broadcast.** Users who need several lists combine them into one upload.
2. **Default country code `+91`**, set by `DEFAULT_COUNTRY_CODE`. It is only added to numbers without a code (rules in [Upload](#1-upload)).
3. **Built on the `clickhouse-only` branch**, reusing its ClickHouse work.

## Build steps

1. Contacts: unique phone, shared by all users; merge existing duplicates. **Done:** `test_contacts_shared.py`.
2. Uploads: file upload, import job with `fields`, summary. **Done:** `test_uploads.py`.
3. Sending: broadcasts by upload with `taken_through` / `sent_through`, crash recovery, callback data, values from `fields`, results to ClickHouse, pause on account-wide errors.
4. Webhooks: write the row from the callback data; `async_insert`.
5. Dashboard, export and Resend unknown, from `message_events`.
6. Remove the old send list (`broadcast_recipients`) and the tables it needed (`recipient_state`, `message_statuses`).
7. Tests:
   - A crash at every step of a chunk: no contact is sent twice, and every contact ends with a row.
   - A stalled worker that wakes up after its lease was taken over can't send.
   - 60 lakh contacts with Meta stubbed, timing the dashboard.
   - Live on the test number.

## Review

Problems found in the first version of this plan, and what replaced them.

| # | Problem | Fix |
| --- | --- | --- |
| 1 | Webhooks had to find their row by `message_id`. ClickHouse has no fast single-row lookup, and there could be millions of webhooks. | Each send carries `biz_opaque_callback_data` with broadcast and contact; Meta sends it back. Checked in the docs and live (above). |
| 2 | A webhook that beat the `SENT` row was "filled in later": that is editing rows, which ClickHouse is bad at and this table never does. | Gone with 1: every webhook row is complete when written. |
| 3 | A new queue per broadcast meant workers subscribing and unsubscribing at run time, and it threw away the per-number queues, lease, scheduler and backoff we already built and tested. | Keep today's queue. The send list's job (what's left) becomes two columns. |
| 4 | Before each batch, the sender asked ClickHouse who already had a result. ClickHouse decided whether someone got a second message. | Contacts are taken in PostgreSQL, with a compare-and-set update, before sending. A contact is taken once. |
| 5 | A crash meant up to 500 people marked unknown and never sent, even if the batch crashed before sending anything. | `taken_through` / `sent_through` show exactly which chunk was hit. Its contacts are `UNKNOWN` until Meta's webhooks settle them; what's left can be resent by a person. |
| 6 | One `sent_through` moved before sending would silently drop a crashed chunk; moved after, it would resend it. And a stalled worker's heartbeat keeps its lease alive after another worker takes over. | Two columns, both moved by compare-and-set: whichever worker is behind can't take or record anything. |
| 7 | Upload chunks imported in parallel insert overlapping numbers in different orders, which deadlocks in PostgreSQL, and nothing said how "all chunks done" was known. | One import job per upload, chunks in order with `rows_done`; numbers sorted per chunk. 6M rows take about 12 minutes. |
| 8 | Existing contacts keep their first name, so `{{name}}` greeted people with whatever the first uploader typed. | Each file's row is kept in `upload_contacts.fields`, and the template reads from it. The contact itself still never changes. |
| 9 | A token that expired or a paused template would have written 6M failures. | Account-wide errors pause the broadcast with the reason. |
| 10 | Millions of one-row webhook inserts make too many small parts in ClickHouse. | `async_insert`. |
| 11 | Unanswered: a broadcast on an upload still importing, deleting an upload in use, and the existing pick-contacts page. | Only `DONE` uploads; uploads in use can't be deleted; a selection is saved as an upload. |
| 12 | Counting from the raw table is assumed fast enough at 6M. | Measured in build step 7. No extra table until a test proves it's needed. |
