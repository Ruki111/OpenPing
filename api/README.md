# Shared inbox

The shared WhatsApp inbox is at `/dashboard/inbox`. Receiving is enabled by
normal worker startup; replies/media use staged rollout flags. See the
[detailed inbox architecture, storage, data flows and remaining work](../docs/inbox.md)
and the [short rollout guide](../docs/Messaging/inbox-implementation.md).
Webhook HTTP intake now confirms durable RabbitMQ publication; processing and
receipt storage happen asynchronously in workers.
The inbox receives live invalidations through authenticated `WS /inbox/live`.
PostgreSQL notifications cross API-worker boundaries; reconnect uses the
existing revision feed to recover missed updates. Outgoing submissions keep
the idempotent HTTP endpoint. See [live updates](../docs/inbox.md#173-live-updates-and-revision-recovery)
for proxy, Origin, heartbeat, and fallback details.


# OpenPing API

## WhatsApp broadcasts

### There is no broadcast endpoint

Meta's own OpenAPI spec (`facebook/openapi`, `business-messaging-api_v23.0.yaml`)
exposes exactly two send paths, and both take a single `to`:

```
POST /{phone-number-id}/messages             every message type
POST /{phone-number-id}/marketing_messages   marketing templates only (MM Lite)
```

So a broadcast is our own fan-out — one Graph call per recipient — not a
different request. The "broadcast list" in the WhatsApp Business *app* is a
separate consumer product and maps to nothing on the Cloud API; do not read
its UI as an API contract.

### Why a broadcast is always a template

A 24-hour customer service window opens when a user messages or calls the
business. Inside it, free-form messages are allowed. Outside it — which is
where every marketing send lives — Meta accepts nothing but a pre-approved
template. `POST /broadcasts` therefore takes a `template_id`, refuses anything
that is not `APPROVED`, and has no free-text mode.

### Flow

```
POST /broadcasts  ──► rows written  ──► background fan-out ──► one Graph call
                                                                per recipient
                            │                                        │
                            │                                        ▼
                            │                             recipient = SENT
                            │                             (Meta accepted it)
                            ▼                                        │
                   GET /broadcasts/{id}   ◄── webhook `messages` ────┘
                                              delivered / read / failed
```

`SENT` means Meta accepted the message, not that a handset received it. Only
the delivery webhook moves a recipient past that, which is why the two are
separate columns and not one number.

Delivery callbacks are recorded in `delivery_receipts` before updating a
recipient. A fast callback can arrive while another send in the same chunk
is still running, before the worker has saved the wamid. The worker and
webhook reconcile through the same locked receipt row, so that callback is
retained and cannot be overwritten by the later acceptance response.
Duplicate, batched, and concurrent callbacks preserve the strongest evidence:
`SENT` < `FAILED` < `DELIVERED` < `READ`. Confirmed delivery clears stale
failure details, and a late failure cannot undo a delivery. Receipts are
scoped to the WABA and store status metadata, without message bodies or
credentials. Define an audit retention period when deploying at high volume.

A provider response without a wamid is `UNKNOWN` (`IN_FLIGHT` in the database),
not a confirmed send. Automatic resume skips it. The test-send API also
reports this uncertainty instead of returning a success toast.

### Endpoints

| Route | What it does |
|---|---|
| `GET /broadcasts/templates` | Approved templates plus the variables each needs at send time |
| `POST /broadcasts` | Records the recipients, then fans out in the background |
| `POST /broadcasts/preview` | The exact `components` one recipient would get. Sends nothing |
| `POST /broadcasts/media` | Upload an attachment and return a send-time media ID. Sends nothing |
| `GET /broadcasts` | List with per-status counts |
| `GET /broadcasts/{id}` | One broadcast and its recipients |
| `POST /broadcasts/{id}/retry` | Re-queues `PENDING` recipients; `?include_unknown=true` also releases `IN_FLIGHT` |

`GET /broadcasts/templates` exists so the compose form does not re-implement
placeholder parsing in TypeScript. The rules already live in
`modules/templates/schemas.py`; a second copy would drift the first time Meta
changed one.

### Variables

`variables` maps each placeholder to either a literal or a contact field:

```json
{
  "header":  {"media": "https://cdn.example/banner.jpg"},
  "body":    {"1": "contact.name", "2": "50%"},
  "buttons": {"0": "SAVE50"}
}
```

A value starting with `contact.` is resolved per recipient; anything else is
sent to everyone. Whether the template uses numbered or named parameters is
not stored — it is read off the template's own placeholders, because that is
the only thing `parameter_name` depends on:

```json
{"type": "text", "text": "Ada"}                              // {{1}}
{"type": "text", "parameter_name": "first_name", "text": "Ada"}  // {{first_name}}
```

Values are whitespace-collapsed before sending. Meta rejects a parameter
containing a newline, a tab, or more than four consecutive spaces, and a name
pasted out of a spreadsheet carries all three.

A media header always needs an asset at send time. Upload the file through
`POST /broadcasts/media` (multipart `file`), then put its `media_id` in
`variables.header.media_id`. The same upload is shared by the campaign's
recipients, and WhatsApp sends it without downloading an external URL.
The frontend broadcast form offers this upload directly.

`variables.header.media` still accepts a public HTTPS URL, but WhatsApp must
be able to fetch it. A signed template-review sample URL can load in a browser
and still return 403 to WhatsApp; error `131053` reports that failure. Upload
the file instead. A template-review upload handle is not a send-time media ID.
Uploaded media expires at Meta, so scheduled campaigns need an asset that
remains valid until their send time.

### What can be broadcast

Only `STANDARD` templates. Every other type needs send-time parameters the
form does not collect: a carousel needs per-card media and body values, a
limited-time offer an expiration timestamp, and the catalog and product types
a catalog id and product retailer ids. They are listed with the reason
attached rather than hidden, because a silently missing approved template is
how "why can't I send this?" starts.

### Failure is per recipient

One refused number does not stop the broadcast. Each recipient records its own
Graph error code, and the ones worth recognising are Meta's, not ours:

| Code | Meaning |
|---|---|
| `131049` | Per-user marketing frequency cap. Meta chose not to deliver; a user receives only a couple of marketing messages a day across *all* businesses |
| `131047` | Outside the customer service window and no template applies |
| `131026` | Not a WhatsApp user, or cannot receive the message |
| `131053` | Attachment download/upload failed; upload the file rather than reusing a blocked sample URL |
| `130429` / `4` / `80007` | Throughput limit. **Transient** — the recipient returns to `PENDING` and the fan-out stops |

Contacts are deduplicated by number, not by row: the same person imported
twice is one message. Two is a double charge and, to the recipient, spam.

### Throughput

Meta's default is 80 messages/second, and a WABA's messaging limit caps unique
recipients per rolling 24 hours by tier (1K / 10K / 100K / unlimited).
`BROADCAST_CONCURRENCY` (default 10) bounds how many Graph calls are in flight;
the tier limit is Meta's to enforce, and hard-coding a number here would be
wrong for most accounts most of the time.

The API process runs RabbitMQ consumers, one per sending number
(`modules/broadcasts/consumer.py`), so a number sends one broadcast at a time.
A graceful restart hands a running broadcast back at once; a crash resumes it
after its 60-second lease. Recipients already claimed stay `IN_FLIGHT` if their
outcome was not recorded, so they require a human check before any resend.
See [docs/Messaging/queue-decision.md](../docs/Messaging/queue-decision.md).

### Not sending twice

Only `PENDING` recipients are ever selected, so a resume cannot re-send to
anyone already `SENT`, `DELIVERED`, `READ` or `FAILED`. `FAILED` rows are left
alone deliberately: a frequency cap or an invalid number does not become
deliverable by asking again, and retrying one burns money on a guaranteed
rejection.

Two fan-outs must also never share a broadcast. The actual guard is a
conditional claim of a due `QUEUED` broadcast (or an expired `SENDING` lease)
at the top of `run_broadcast`; losing that race is a normal outcome
and the second task simply returns. `test_broadcasts_api.py` runs two fan-outs
concurrently and asserts the message count does not double.

A chunk is **claimed before it is sent**, as one committed
`UPDATE ... SET status='IN_FLIGHT' WHERE status='PENDING' ... FOR UPDATE SKIP
LOCKED`. That is what closes the crash window: a process that dies mid-chunk
leaves those rows `IN_FLIGHT`, not `PENDING`, so Resume cannot re-send someone
Meta may already have accepted and billed for. `SKIP LOCKED` also means two
workers can share one broadcast without overlapping, which is what the fan-out
needs when it moves out of the web process.

`IN_FLIGHT` is the one state that needs a human. The row was handed to
WhatsApp and the answer was never written down; without a wamid there is no
way to ask Meta what happened. The UI shows it as **UNKNOWN**, Resume skips
it, and re-sending is a separate, confirmed action —
`POST /broadcasts/{id}/retry?include_unknown=true` — because it has a real
chance of duplicating. Never the default.

So: **Resume is at-most-once by default.** It cannot send to anyone already `SENT`,
`DELIVERED`, `READ`, `FAILED` or `IN_FLIGHT`. Only the explicit
`include_unknown` path can duplicate, and only for rows that say so.

### Rate limits are not failures

A `429` or explicit rate-limit code `4` / `80007` / `130429` / `131056` /
`133016` puts the recipient **back to `PENDING`**. A timeout, unreachable
Graph API, or `5xx` has an unknown outcome and stays `IN_FLIGHT`; Meta may
have accepted the message before the response was lost, so automatic retry
could duplicate it.

The fan-out then **stops** rather than continuing: every throttled row is back
in the queue, so carrying on would re-claim the same rows and spin against the
limit. The broadcast returns to `QUEUED` for an automatic retry after the
backoff. Anything not on that list — `131049`
frequency capping, `131026` not-a-WhatsApp-user — is a real rejection and stays
`FAILED`, because asking again just buys another guaranteed refusal.

Phone numbers are a plain `country_code + number` concatenation. An earlier
version dropped the country code when the national number happened to start
with the same digits, to repair a sheet that had doubled it up — but Italian
mobiles start `39x` under `+39` and Kazakh ones `7xx` under `+7`, so it
silently rewrote correct numbers into different, real ones. A doubled country
code fails loudly at Meta as one visible per-recipient error; a rewritten one
messages a stranger and bills for it.

### MM Lite

`META_USE_MM_LITE=true` routes `MARKETING` templates through
`/{phone-number-id}/marketing_messages` instead of `/messages`. The payload is
identical bar two fields; OpenPing sends `product_policy: CLOUD_API_FALLBACK`,
which tells Meta to fall back to the ordinary Cloud API when the WABA is not
MM-eligible, so an un-onboarded account degrades rather than 403-ing on every
send. It is off by default because eligibility requires a verified Business
Manager, a Cloud-API-registered number, and at least one approved marketing
template.


## WhatsApp message templates

A template must be approved by Meta before it can be sent. OpenPing submits
each new template to the WhatsApp Cloud API, stores it as `PENDING`, and then
tracks the review outcome through two independent paths.

### Template types

Meta has no `type` field on a template — the shape is implied by which
components are present. OpenPing names it anyway, stores it as
`components.type`, and derives it again when syncing, so one builder can
render eight different forms and the list can say what a row actually is.

| `template_type` | Category | What it is |
|---|---|---|
| `STANDARD` | Marketing / Utility | Header, body, footer, up to 10 buttons |
| `AUTHENTICATION` | Authentication | OTP. Meta writes the copy; you pick `COPY_CODE`, `ONE_TAP` or `ZERO_TAP` |
| `CAROUSEL` | Marketing | 2–10 image, video or product cards under one body |
| `LIMITED_TIME_OFFER` | Marketing | Body ≤600 chars with a countdown; no footer |
| `CATALOG` | Marketing | Fixed "View catalog" button |
| `MPM` | Marketing | Text header + fixed "View items" button; products chosen at send |
| `SPM` | Marketing | Product header + fixed "View" button; body ≤160 chars |
| `CALL_PERMISSION_REQUEST` | Marketing / Utility | Asks to call; no other interactive component |

A coupon-code template is a `STANDARD` one with a `COPY_CODE` button — Meta
does not treat it as a separate shape.

The category and the type are checked against each other: `AUTHENTICATION` is
the one that used to slip through, because the category was offered while the
payload built was an ordinary text body, which Meta rejects every time.

### Status lifecycle

```
POST /templates/  ──►  Meta review  ──►  APPROVED
                                    └──►  REJECTED (rejected_reason set)
```

`status` starts at `PENDING` and moves to `APPROVED`, `REJECTED`, `PAUSED`,
`DISABLED`, `IN_APPEAL`, `PENDING_DELETION` or `DELETED`. `DRAFT` is the one
state Meta does not know about: it means the Cloud API credentials were
missing, so the template was saved locally but never submitted.

### Path 1 — webhooks (push, primary)

Meta calls `POST /webhooks/whatsapp` when a template changes, and again for
every message delivery status. Five fields are handled:

| Field | Updates |
|---|---|
| `message_template_status_update` | `status`, `rejected_reason` |
| `message_template_quality_update` | `quality_score` |
| `template_category_update` | `category` |
| `message_template_components_update` | `components`, by refetching the template |
| `messages` | Broadcast recipient delivery status, joined on the wamid |

The status webhook reports an `event`, which is close to but not the same as
the `status` field: `REINSTATED` means `APPROVED`, and `FLAGGED` is a quality
warning that changes no status at all. Writing the event straight into the
column left rows in states nothing else recognised.

The endpoint is public — it authenticates with the `X-Hub-Signature-256`
HMAC rather than the session cookie, so `META_APP_SECRET` must be set for
anything other than local development. Successful event handling returns `200`.
Invalid signatures are rejected, and database commit integrity failures roll
back and return `503` so Meta can retry. Verification requires a non-empty
challenge. See the [listener walkthrough](../docs/Messaging/openping-webhook-listener.md)
for the complete response matrix.

Delivery needs all three of these, and silently delivers nothing if any is
missing:

1. **Callback URL verified.** In the Meta App Dashboard, under WhatsApp →
   Configuration, set the callback URL to `https://<host>/webhooks/whatsapp`
   and the verify token to your `META_WEBHOOK_VERIFY_TOKEN`. Meta sends a
   `GET` handshake, which `verify_subscription` answers.
2. **Webhook fields subscribed.** Tick `message_template_status_update` (and
   the quality/category fields if you want them) on the same page.
3. **WABA subscribed to the app.** `POST /{waba-id}/subscribed_apps`. Check
   with `GET /{waba-id}/subscribed_apps`.

For local testing, point the callback URL at an ngrok tunnel.

To expose only the webhook during local development, start these in separate
terminals from the repository root:

```
python api/scripts/dev_webhook_relay.py
ngrok http http://127.0.0.1:18080 --inspect=false
```

Set `PUBLIC_API_URL` to the tunnel's HTTPS origin and recreate the API
container. Register `<origin>/webhooks/whatsapp` for the app's
`whatsapp_business_account` object with the `messages` field, using
`META_WEBHOOK_VERIFY_TOKEN`; subscribe the WABA to the app as described above.
The relay returns 404 for other paths, and the API verifies POST signatures.
Keep the relay and tunnel running while testing delivery. A stopped tunnel
cannot receive statuses; production needs a stable public callback URL.
An accepted send without a delivery webhook stays `SENT` /
`AWAITING_DELIVERY` and does not prove that the recipient received it.

### Path 2 — sync (pull, reconciliation + import)

`POST /templates/sync` walks the WABA's template list and, for each one:

- **already known here** — folds status, rejection reason, quality score,
  category and components onto the row
- **not known here** — imports it, with `owner_id` NULL

Import is the only way templates created in WhatsApp Manager ever reach us,
and component reconciliation is the only way an edit made there is noticed.
It is also the answer to "is it approved yet?" without waiting, and the
repair path for webhook events missed while the service was down.

Both paths converge on `apply_meta_state`, so the result is the same
whichever observes a change first, and replaying an event is a no-op.

A row whose `meta_template_id` has vanished upstream is marked `DELETED` —
but only when the pagination walk completed cleanly and returned a non-empty
list. A truncated walk must never be read as "everything was deleted".

### Editing

`PUT /templates/{id}` resubmits a template. Meta replaces the whole
`components` array rather than patching it, so the request body is the entire
template — the same shape as creation — not a diff.

- Only `APPROVED`, `REJECTED`, `PAUSED` and local `DRAFT` templates can be
  edited. Anything else is a `409`, because Meta refuses it anyway.
- A template carrying components we cannot rebuild — anything parked under
  `components.unsupported`, such as a Flow or voice-call button — is a `409`
  too. The payload is rebuilt from the shapes the builder understands, and
  Meta replaces the array wholesale, so saving would delete those buttons from
  the live template.
- `name` and `language` are immutable. Changing either is a `400` that says to
  save it under a new name, rather than a silent no-op.
- An edit puts the template back into `PENDING`. The previously approved
  version keeps sending until the edit clears review.
- Meta allows 10 edits per rolling 30 days, or 1 per 24 hours, on an approved
  template. That cap is not enforced here — it was not confirmed against a
  live rejection — so the UI states it and lets Meta be the one to refuse.
- Editing a `DRAFT` that never reached Meta submits it, since that is the
  natural moment to finally send it.

### Deletion

`DELETE /templates/{id}` calls Meta first and only then marks the local row.

The local record is **never** cleared on an unconfirmed delete. If Meta
refuses (`400`) or cannot be reached (`502`), the row stays and the error is
surfaced for a retry — dropping it would hide a template that is still live
and billable upstream, in the only UI that can see it, with no way back.
Graph error `100` is its catch-all invalid-parameter code and covers both "no
such template" and a request Meta simply disliked, so it is confirmed with a
`GET` before the row is written off.

A template that never reached Meta — a `DRAFT` saved before credentials
existed — is deleted outright. There is nothing to withdraw and no name held
upstream, so there is nothing for a tombstone to explain.

Everything else is a **tombstone**, not a removal: `status` becomes `DELETED`
and the row stays. Meta reserves a deleted approved template's name for 30 days, and
that row is what lets a later rejection be explained ("… note that `x` was
deleted within the last 30 days") instead of passing through a generic Graph
error. The explanation is *added* to Meta's own reason, never substituted for
it. Sync corrects the row to `PENDING_DELETION` if Meta is still draining
in-flight messages.

`GET /templates` hides tombstones; `GET /templates?status=DELETED` finds them.

Whether a row is Meta's business is decided by its `meta_template_id`, not by
whether credentials happen to be configured. A template Meta knows about
cannot be deleted or edited while the token is missing — that returns `503`
rather than quietly diverging from upstream.

### Identity

The authentication middleware resolves the user and their role once per
request and puts the ORM objects on `request.state`; `modules/middlewares/context.py`
is how everything downstream reads them.

Identity used to travel as `x-user-*` request headers. ASGI headers are
latin-1, so a name like 李明 raised `UnicodeEncodeError` inside the middleware
and returned `500` for every authenticated request that account ever made.

`POST /auth/admin-signup` is **bootstrap only** — it 403s once any account
exists. It has to be public, since there is nobody to authenticate as before
the first account, and it mints a role holding every permission. Templates
belong to the WhatsApp Business Account rather than to a user, so a second
admin created by a stranger could read, edit and delete the organisation's
live templates through the server's own Meta token.

Passwords are capped at 72 **bytes** (not characters — 25 CJK characters
already exceed it) because bcrypt refuses to hash past that rather than
truncating.

### Scoping

Templates are scoped by **WABA**, not per user. A template is an asset of the
WhatsApp Business Account: its name is unique within that account and anyone
sending on it can use it, so a per-user view would hide templates that are
demonstrably shared and produce duplicate-name errors nobody could diagnose.

`owner_id` is kept as creator metadata — useful for showing who submitted
something — and is NULL for imported templates. It is never used for access
control. `_active_waba_id()` in `modules/templates/controller.py` is the seam:
it returns the global `META_WABA_ID` today and becomes a per-tenant lookup if
credentials ever move into the database.

### Validation

`modules/templates/schemas.py` rejects the placeholder layouts Meta bounces,
turning an opaque Graph API error into a `422` the builder can point at:

- a variable at the start or end of the header or body — Meta counts
  trailing punctuation as the end, so `...on {{3}}.` still counts as trailing
- positional variables not numbered sequentially from `{{1}}`
- named variables that are not lowercase letters, numbers and underscores
- named and positional variables mixed, in either direction — `parameter_format`
  picks one style and the whole template has to keep to it
- two variables side by side
- an example count that does not match the variable count
- variables in a footer, or more than one in a header

URL buttons are the exception: their single variable must sit at the end.

Per-type rules are enforced in the same place — a footer on a limited-time
offer, a carousel under `UTILITY`, cards whose components do not match each
other, one-tap without a registered Android app, zero-tap without the terms
accepted. `TYPE_RULES` in `frontend/src/stores/template-builder.ts` mirrors
them so the builder never offers a field the API would refuse.

### Configuration

```
META_GRAPH_VERSION=v21.0
META_USE_MM_LITE=false      # route MARKETING templates via /marketing_messages
BROADCAST_CONCURRENCY=10    # Graph calls in flight during a fan-out
```

Production uses the connection entered through frontend onboarding
(`GET/PUT/DELETE /whatsapp/connection`). The API validates the number's WABA,
subscribes the app, and saves the credentials in `whatsapp_connections`.
Access tokens and app secrets are never returned by these routes.

For local tests, set `META_ACCESS_TOKEN`, `META_WABA_ID`,
`META_PHONE_NUMBER_ID`, `META_APP_SECRET`, and `META_WEBHOOK_VERIFY_TOKEN`
in `api/.env`. `META_CREDENTIALS_SOURCE=auto` (default) selects those values
in development when any sending credential is supplied; in production it
selects the database connection. Explicit `environment` and `database` modes
are also supported. Partial environment credentials never fall back to a
stale database token, and reading the connection API does not switch sources.
Environment mode blocks connection edits through onboarding; select database
mode and restart to test frontend onboarding locally.

Environment credentials are validated at startup, including whether the
sender belongs to the configured WABA. `GET /whatsapp/connection` reports
`source`, `sending_ready`, and `configuration_error`. Invalid configuration
returns 503 from the send routes before a campaign is queued. Templates must
come from that same WABA: call `POST /templates/sync` before selecting one.
Worker status `COMPLETED` means processing finished; `delivery_outcome` and
recipient counts report actual message outcomes. `SENT` only means provider
acceptance; delivery requires a signed provider webhook.

Docker captures environment variables when a container is created. After
editing `api/.env`, run `docker compose up -d --force-recreate api`.

A phone number ID is only needed to *send*; `_require_sending_configured`
returns 503 rather than POSTing to `/None/messages`.

Use a **System User** token from Business Manager. Tokens from the Graph API
Explorer expire in about an hour; only a System User token does not expire.

### Email verification

In production, signup sends a magic link (`FRONTEND_URL/verify-email?token=…`)
and login is refused until it is used. The link is a one-hour, single-use JWT;
using it also signs the user in. In development nothing is sent and accounts are
verified at signup. `EMAIL_VERIFICATION_REQUIRED=true|false` overrides the
default, and the API refuses to boot with verification on but no `SMTP_HOST` /
`SMTP_FROM`. Accounts created before this was enabled are unverified and need
`UPDATE users SET email_verified = true` or a resend.

### Tests

Tests live under [`tests/`](tests/README.md), grouped by feature. Run them as
modules from `api/`, for example `uv run python -m tests.templates.test_meta_payload`.

Run database-backed suites against a separate test database while the API
is running. Its consumers otherwise compete with test workers for queued
rows, even when the test process stubs its own Graph client.
Run suites sequentially if they share one test database.

```
.venv/bin/python -m tests.templates.test_meta_payload      # no dependencies
.venv/bin/python -m tests.contacts.test_contacts_parser   # no dependencies
.venv/bin/python -m tests.whatsapp.test_whatsapp_connection # offline source and onboarding checks
docker compose up -d db
.venv/bin/python -m tests.templates.test_templates_api     # skips without a database
.venv/bin/python -m tests.broadcasts.test_broadcast_payload # no dependencies
.venv/bin/python -m tests.broadcasts.test_broadcast_media   # offline upload API + multipart contract
.venv/bin/python -m tests.webhooks.test_webhook_logging   # keeps handshake tokens out of access logs
.venv/bin/python -m tests.broadcasts.test_broadcasts_api   # skips without a database
# Requires DATABASE_URL pointing to an isolated openping_tests database:
.venv/bin/python -m tests.broadcasts.test_broadcast_edge_cases
.venv/bin/python -m tests.webhooks.test_webhook_reliability --report /tmp/webhook-reliability.json
```

The edge-case suite includes early delivery/failure callbacks, reordered and
concurrent status updates, missing send IDs, malformed variables, WABA scoping,
and one 80-recipient campaign spanning chunks with accepted, failed,
rate-limited, unknown, and locally invalid recipients. All sends are mocked;
any unexpected provider API request fails the test locally.

`test_meta_payload.py` asserts that `to_stored_components` and
`from_meta_components` agree for every template type. They have to: sync
compares the second against the stored blob to decide whether a template
drifted, so a one-key disagreement would make every locally created template
report drift on every sync, forever.

`test_contacts_parser.py` asserts CSV, XLSX and XLS agree. They used to run
down separate pipelines kept identical by hand; they now share one, and a file
whose contents do not match its extension raises a `ValueError` the route
turns into a 400 instead of a library exception nobody catches.

`test_templates_api.py` drives the routes end to end against a real Postgres
with the Graph API stubbed: the delete gating above (refused, unreachable,
confirmed, already-gone and unconfigured), the edit guards, and that a
non-Latin-1 name survives the middleware. It creates its account directly with
a per-run random password and deletes its rows afterwards.

`test_broadcast_payload.py` asserts the send-time `components` array against
the shapes in Meta's OpenAPI spec — positional vs. named parameters, media and
document headers, URL and copy-code button indices, and the per-recipient
failures that must never reach the Graph API. It is the piece with no second
chance: a components array Meta rejects fails once per recipient, after the
money is committed.

`test_broadcasts_api.py` drives the routes end to end with the send edge
stubbed: that duplicates are charged for once, that a marketing template takes
the MM Lite edge, that one refused recipient does not fail the broadcast, and
that a delivery webhook lands on the right row and only ever moves it forward
— a late `sent` after a `delivered` must not walk it backwards.

It also covers the three cases where money is at stake, each verified by
breaking the guard and watching the test fail:

- two fan-outs racing over one broadcast send each recipient **once**
- a crash mid-chunk leaves rows `IN_FLIGHT`, and Resume **does not** re-send
  them; `?include_unknown=true` does
- a rate-limited recipient goes back to `PENDING`, the fan-out stops, and
  Resume finishes it
