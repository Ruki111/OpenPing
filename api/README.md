# OpenPing API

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

Meta calls `POST /webhooks/whatsapp` when a template changes. Four fields
are handled:

| Field | Updates |
|---|---|
| `message_template_status_update` | `status`, `rejected_reason` |
| `message_template_quality_update` | `quality_score` |
| `template_category_update` | `category` |
| `message_template_components_update` | `components`, by refetching the template |

The status webhook reports an `event`, which is close to but not the same as
the `status` field: `REINSTATED` means `APPROVED`, and `FLAGGED` is a quality
warning that changes no status at all. Writing the event straight into the
column left rows in states nothing else recognised.

The endpoint is public — it authenticates with the `X-Hub-Signature-256`
HMAC rather than the session cookie, so `META_APP_SECRET` must be set for
anything other than local development. It always answers `200`: a non-2xx
makes Meta retry and eventually disable the subscription.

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
META_ACCESS_TOKEN=          # System User token — see below
META_WABA_ID=
META_PHONE_NUMBER_ID=
META_APP_SECRET=            # signs webhook payloads
META_WEBHOOK_VERIFY_TOKEN=  # any string; echoed during the handshake
```

Use a **System User** token from Business Manager. Tokens from the Graph API
Explorer are short-lived (~1 hour); a `fb_exchange_token` grant extends that
to ~60 days, but only a System User token does not expire.

### Tests

```
PYTHONPATH=. .venv/bin/python test_meta_payload.py      # no dependencies
PYTHONPATH=. .venv/bin/python test_contacts_parser.py   # no dependencies
docker compose up -d db
PYTHONPATH=. .venv/bin/python test_templates_api.py     # skips without a database
```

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
